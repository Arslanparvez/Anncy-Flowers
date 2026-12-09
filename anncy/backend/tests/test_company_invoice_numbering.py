"""Company sequences span sales groups; already issued numbers stay immutable."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.fixtures import seed
from app.main import app
from app.routers import operations
from app.services import ledger as l
from app.services.invoice_prefixes import available
from app.services.reporting import KUWAIT

ACTOR = {"id": "company-numbering-test", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    seed(database)
    for module in (core, l):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(l, "atomic", atomic)
    l.execute("inventory.adjust", d.Adjustment(warehouse_id="main", product_id="joori-bouquet", delta_milli=100000,
        unit_cost_fils=1300, reason="Fictional stock for company numbering"), ACTOR, "numbering-opening", l.adjustment)
    return database


def request(channel="store", customer="green-leaf", method="cash", **overrides):
    return d.Sale(**{**dict(channel_id=channel, branch_id=channel+"-demo", customer_id=customer,
        payment_method=method, items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000)]), **overrides})


def issue(channel="store", customer="green-leaf", method="cash", key="numbering-sale", **overrides):
    return l.execute("invoice.create", request(channel, customer, method, **overrides), ACTOR, key, l.sale)


def test_direct_online_and_wholesale_share_the_selected_company_counter(db):
    results = [issue(channel, method=method, key=f"company-{n}") for n, (channel, method) in enumerate([
        ("store", "cash"), ("talabat", "bank_transfer"), ("trolley", "on_account"), ("whatsapp", "cheque")])]
    assert [row["number"] for row in results] == ["TGL#01", "TGL#02", "TGL#03", "TGL#04"]
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 4
    assert "invoice_counters/shared-pos" not in db.data
    assert [db.data["invoices/"+row["id"]]["group"] for row in results] == ["direct", "online", "wholesale", "direct"]
    # Payment terms affect receivables, never the invoice number family.
    assert db.data["customer_account_balances/green-leaf"]["balance_fils"] == 5500


def test_two_companies_keep_independent_counters_across_groups(db):
    db.collection("customers").document("rose-garden").set({
        "schema_version": 2, "active": True, "name_en": "Rose Garden (fictional)", "prefix": "RG"})
    db.collection("invoice_prefixes").document("RG").set({"customer_id": "rose-garden"})
    results = [
        issue("store", "green-leaf", key="first-green-leaf"),
        issue("talabat", "rose-garden", key="first-rose-garden"),
        issue("trolley", "green-leaf", key="second-green-leaf"),
        issue("whatsapp", "rose-garden", method="on_account", key="second-rose-garden"),
    ]
    assert [row["number"] for row in results] == ["TGL#01", "RG#01", "TGL#02", "RG#02"]
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 2
    assert db.data["invoice_counters/customer:rose-garden"]["last_value"] == 2


def test_walk_ins_share_pos_sequence_independently_from_named_companies(db):
    walkins = [issue(channel, customer=None, key=f"walk-in-{n}")
               for n, channel in enumerate(["store", "talabat", "whatsapp", "website"])]
    assert [row["number"] for row in walkins] == [f"POS-{n:05d}" for n in range(1, 5)]
    named = issue("store", key="named-after-walk-ins")
    assert named["number"] == "TGL#01"
    assert issue("keeta", customer=None, key="walk-in-after-named")["number"] == "POS-00005"
    assert db.data["invoice_counters/shared-pos"]["last_value"] == 5
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 1


def test_cash_sell_issues_paid_manual_invoices_with_an_independent_prefix(db, monkeypatch):
    monkeypatch.setattr(operations, "get_db", lambda: db)
    assert not available(l.Work(db, db.transaction(), "test-prefix", ACTOR), "CS", "another-company")
    company = issue("store", key="named-before-cash-sell")
    before = deepcopy(db.data)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            path = "/invoices/cash-sell"
            payload = {"description": "  Box of flowers  ", "amount_fils": 12735}
            headers = {"Idempotency-Key": "cash-sell-first"}
            assert client.post(path, json={**payload, "amount_fils": 0}, headers=headers).status_code == 422
            assert client.post(path, json={**payload, "description": "  "}, headers=headers).status_code == 422
            assert db.data == before
            issued = client.post(path, json=payload, headers=headers)
            assert issued.status_code == 201, issued.text
            saved = issued.json()
            assert saved["number"] == "CS#01" and saved["total_fils"] == 12735
            assert client.post(path, json=payload, headers=headers).json() == saved
            assert client.post(path, json={**payload, "amount_fils": 15800}, headers=headers).status_code == 409

            detail = client.get(f"/invoices/{saved['id']}").json()
            assert detail["cash_sell"] and detail["customer_name_en"] == "Cash Sell"
            assert "customer_contact_number" not in detail
            assert "customer_address" not in detail
            assert detail["payment_method"] == "cash" and detail["customer_id"] is None and detail["branch_id"] is None
            assert detail["lines"][0]["name_en"] == "Box of flowers"
            assert client.post(f"/invoices/{saved['id']}/cancel", json={"reason": "Voided checkout"},
                               headers={"Idempotency-Key": "cash-sell-cancel-first"}).status_code == 200
            second = client.post(path, json={**payload, "description": "Another sale"},
                                 headers={"Idempotency-Key": "cash-sell-second"}).json()
            assert second["number"] == "CS#02" and company["number"] == "TGL#01"
            today = datetime.now(KUWAIT).date().isoformat()
            journal = client.get("/invoices", params={"start": today, "end": today}).json()["items"]
            assert {row["number"] for row in journal if row.get("cash_sell")} == {"CS#01", "CS#02"}
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 1
    for collection in ("customer_account_balances", "inventory_balances", "inventory_moves"):
        assert {key: row for key, row in db.data.items() if key.startswith(collection + "/")} == {
            key: row for key, row in before.items() if key.startswith(collection + "/")}


def test_cash_sell_month_totals_use_kuwait_dates_and_ignore_void_invoices(db, monkeypatch):
    monkeypatch.setattr(operations, "get_db", lambda: db)
    actor = {**ACTOR, "role": "admin"}
    app.dependency_overrides[core.current_user] = lambda: actor
    try:
        with TestClient(app) as client:
            route = "/invoices/cash-sell"
            total_url = f"{route}/monthly-total"
            items = [{"description": "  Bouquet  ", "amount_fils": 7250},
                     {"description": "Gift wrap", "amount_fils": 175}]
            contact = {"customer_name": "  Samira  ", "customer_contact_number": "  +965 ٠١٢٣ ٤٥٦٧  ",
                       "customer_address": "  Building 12, Street 4\nالسالمية  "}
            rejected = client.post(route, json={"items": [*items, {"description": "Large order", "amount_fils": 1_000_000_000}]},
                                   headers={"Idempotency-Key": "cash-multiple-too-large"})
            assert rejected.status_code == 422
            rejected = client.post(route, json={"items": items, "customer_contact_number": "unavailable"},
                                   headers={"Idempotency-Key": "cash-invalid-contact"})
            assert rejected.status_code == 422
            key = {"Idempotency-Key": "cash-multiple-lines"}
            issued = client.post(route, json={"items": items, **contact}, headers=key)
            assert issued.status_code == 201, issued.text
            invoice = issued.json()
            detail = client.get(f'/invoices/{invoice["id"]}').json()
            assert invoice["number"] == "CS#01" and invoice["total_fils"] == 7425
            assert detail["customer_name_en"] == detail["customer_name_ar"] == "Samira"
            assert detail["customer_contact_number"] == "+965 ٠١٢٣ ٤٥٦٧" and detail["customer_id"] is None
            assert detail["customer_address"] == "Building 12, Street 4\nالسالمية"
            assert [line["name_en"] for line in detail["lines"]] == ["Bouquet", "Gift wrap"]
            assert [line["total_fils"] for line in detail["lines"]] == [7250, 175]
            assert len({line["product_id"] for line in detail["lines"]}) == 2
            assert client.post(route, json={"items": items, **contact}, headers=key).json() == invoice

            def legacy(suffix):
                response = client.post(route, json={"description": suffix, "amount_fils": 500},
                                       headers={"Idempotency-Key": f"cash-month-{suffix}"})
                assert response.status_code == 201, response.text
                return response.json()["id"]

            next_month, cancelled, deleted = [legacy(suffix) for suffix in ("next", "cancelled", "deleted")]
            company = issue(key="company-cash-payment-excluded")["id"]
            for ident in (invoice["id"], cancelled, deleted, company):
                db.collection("invoices").document(ident).update({"created_at": datetime(2025, 12, 31, 20, 59, tzinfo=timezone.utc)})
            db.collection("invoices").document(next_month).update({"created_at": datetime(2025, 12, 31, 21, tzinfo=timezone.utc)})
            assert client.post(f"/invoices/{cancelled}/cancel", json={"reason": "Voided cash sale"},
                               headers={"Idempotency-Key": "cancel-cash-month"}).status_code == 200
            assert client.post(f"/invoices/{deleted}/delete", json={"reason": "Remove cash sale", "expected_revision": 0},
                               headers={"Idempotency-Key": "delete-cash-month"}).status_code == 200
            assert client.get(total_url, params={"month": "2025-12"}).json() == {"month": "2025-12", "total_fils": 7425}
            assert client.get(total_url, params={"month": "2026-01"}).json() == {"month": "2026-01", "total_fils": 500}
            assert client.get(total_url, params={"month": "2025-11"}).json() == {"month": "2025-11", "total_fils": 0}
            report = client.get(total_url, params={"month": "2025-12", "include_items": True}).json()
            assert report == {"month": "2025-12", "total_fils": 7425, "invoices": [{
                "id": invoice["id"], "has_photo": False,
                "items": [{"description": "Bouquet", "amount_fils": 7250}, {"description": "Gift wrap", "amount_fils": 175}],
            }]}
            legacy_report = client.get(total_url, params={"month": "2026-01", "include_items": True}).json()
            assert legacy_report["invoices"] == [{"id": next_month, "has_photo": False,
                                                  "items": [{"description": "next", "amount_fils": 500}]}]
            assert client.get(total_url, params={"month": "2025-11", "include_items": True}).json()["invoices"] == []
            assert client.get(total_url, params={"month": "2025-13"}).status_code == 422
            actor = {"id": "unscoped-employee", "role": "employee", "channel_ids": ["store"]}
            assert client.get(total_url).status_code == 403
    finally:
        app.dependency_overrides.pop(core.current_user, None)


def test_wholesale_still_requires_a_company_without_consuming_a_number(db):
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        issue("trolley", customer=None, key="wholesale-no-company")
    assert error.value.status_code == 422
    assert db.data == before


def test_concurrent_sales_across_groups_have_one_continuous_company_sequence(db):
    channels = ["store", "talabat", "trolley", "whatsapp", "keeta", "city"]
    tasks = [(n, channels[n % len(channels)]) for n in range(36)]

    def create(task):
        n, channel = task
        return issue(channel, method="on_account" if n % 2 else "cash", key=f"cross-group-{n}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(create, tasks * 2))
    assert len({row["id"] for row in results}) == 36
    assert {row["number"] for row in results} == {f"TGL#{n:02d}" for n in range(1, 37)}
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 36
    assert db.data["inventory_balances/"+l.key("main", "joori-bouquet")]["qty_milli"] == 64000
    # Application locking is exercised by MemoryDB; distributed Firestore
    # contention remains covered by the separate emulator acceptance gate.


def test_cancellation_reserves_the_company_number_and_never_renumbers_issued_source(db):
    first = issue("store", key="company-to-cancel")
    l.execute("invoice.cancel:"+first["id"], d.Cancel(reason="Fictional company cancellation"),
              ACTOR, "company-cancellation", l.cancellation(first["id"]))
    second = issue("talabat", key="company-after-cancel")
    assert (first["number"], second["number"]) == ("TGL#01", "TGL#02")
    assert db.data["invoices/"+first["id"]]["number"] == "TGL#01"
    assert db.data["invoice_state/"+first["id"]]["cancelled"] is True
    assert db.data["invoice_counters/customer:green-leaf"]["last_value"] == 2
    assert issue("store", customer=None, key="walk-in-after-cancel")["number"] == "POS-00001"


@pytest.mark.parametrize("fault", ["missing_reservation", "mismatched_reservation", "missing_prefix"])
def test_unreserved_or_missing_company_prefix_fails_without_stock_or_counter_writes(db, fault):
    if fault == "missing_reservation":
        db.collection("invoice_prefixes").document("TGL").delete()
    elif fault == "mismatched_reservation":
        db.collection("invoice_prefixes").document("TGL").set({"customer_id": "another-company"})
    else:
        db.data["customers/green-leaf"].pop("prefix")
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        issue("store", key="company-prefix-fault")
    assert error.value.status_code == 409
    assert db.data == before


def _seed_issued_pos_company_invoice(database, body, key):
    """Seed a pre-PO-field operation exactly as the old source writer did.

    The old operation's canonical request hash omitted the not-yet-existing
    optional po_number field. Its named direct sale used shared POS numbering.
    """
    op_id = l.key(ACTOR["id"], "invoice.create", key)
    payload = body.model_dump(mode="json")
    payload.pop("po_number")
    digest = l.key(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    now = datetime.now(timezone.utc)
    metadata = {"schema_version": 2, "actor_uid": ACTOR["id"], "created_at": now}
    product = database.data["products/joori-bouquet"]
    channel = database.data["channels/store"]
    branch = database.data["branches/store-demo"]
    customer = database.data["customers/green-leaf"]
    line = {"product_id": "joori-bouquet", "name_en": product["name_en"], "name_ar": product["name_ar"],
            "barcode": product["barcode"], "unit": product["unit"], "qty_milli": 1000,
            "unit_price_fils": 5500, "gross_fils": 5500, "cost_fils": 1300, "discount_fils": 0, "total_fils": 5500}
    result = {"id": op_id, "number": "POS-00007", "total_fils": 5500, "channel_id": "store", "branch_id": "store-demo",
              "channel_name": channel["name_en"], "branch_name": branch["name_en"]}
    source = {**metadata, "number": "POS-00007", "prefix": "POS", "sequence": 7, "status": "active",
              "channel_id": "store", "branch_id": "store-demo", "customer_id": "green-leaf", "warehouse_id": "main",
              "group": "direct", "platform": None, "channel_name_en": channel["name_en"], "channel_name_ar": channel["name_ar"],
              "branch_name_en": branch["name_en"], "branch_name_ar": branch["name_ar"],
              "customer_name_en": customer["name_en"], "customer_name_ar": customer["name_ar"],
              "lines": [line], "subtotal_fils": 5500, "discount_fils": 0, "total_fils": 5500,
              "cost_fils": 1300, "commission_fils": 0, "discount_type": "none", "discount_bps": 0,
              "payment_method": "cash", "external_ref": None, "local_ref": None, "tax_enabled": False}
    database.collection("invoices").document(op_id).set(source)
    database.collection(f"invoices/{op_id}/lines").document("000").set(line)
    database.collection("invoice_state").document(op_id).set({"cancelled": False, "returned": {}, "refund_fils": 0})
    database.collection("invoice_counters").document("shared-pos").set({"last_value": 7})
    balance = database.data["inventory_balances/"+l.key("main", "joori-bouquet")]
    balance.update(qty_milli=99000, value_fils=128700, updated_at=now)
    database.collection("inventory_moves").document(op_id+"-000").set({**metadata, "product_id": "joori-bouquet",
        "warehouse_id": "main", "delta_milli": -1000, "value_delta_fils": -1300, "reason": "sale", "source_id": op_id, "at": now})
    database.collection("operations").document(op_id).set({**metadata, "action": "invoice.create", "request_hash": digest, "result": result})
    database.collection("audit_logs").document(op_id).set({**metadata, "action": "invoice.create", "entity_ref": op_id})
    return result


def test_old_named_pos_operation_replays_original_number_without_any_mutation(db):
    body = request()
    key = "legacy-pos-retry"
    expected = _seed_issued_pos_company_invoice(db, body, key)
    # A replay must not depend on the company's current prefix reservation.
    reservation = deepcopy(db.data["invoice_prefixes/TGL"])
    db.collection("invoice_prefixes").document("TGL").delete()
    before = deepcopy(db.data)
    assert l.execute("invoice.create", body, ACTOR, key, l.sale) == expected
    assert db.data == before
    assert "invoice_counters/customer:green-leaf" not in db.data
    db.collection("invoice_prefixes").document("TGL").set(reservation)
    old_source = deepcopy(db.data["invoices/"+expected["id"]])
    assert issue("talabat", key="new-company-after-legacy")["number"] == "TGL#01"
    assert issue("store", customer=None, key="new-walk-in-after-legacy")["number"] == "POS-00008"
    assert db.data["invoices/"+expected["id"]] == old_source


@pytest.mark.parametrize("overrides", [{"po_number": "NEW-PO"}, {"expected_total_fils": 5500}])
def test_legacy_replay_compatibility_never_accepts_a_changed_request(db, overrides):
    key = "legacy-pos-changed"
    _seed_issued_pos_company_invoice(db, request(), key)
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        l.execute("invoice.create", request(**overrides), ACTOR, key, l.sale)
    assert error.value.status_code == 409
    assert db.data == before
