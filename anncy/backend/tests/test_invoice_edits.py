from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger, statements
from app.services.customer_branches import seed_customer_branches
from app.services.invoice_edits import edit_invoice
from app.services.reporting import KUWAIT


ACTOR = {"id": "invoice-editor", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    adapter = MemoryDB()
    for module in (core, ledger, operations, statements):
        monkeypatch.setattr(module, "get_db", lambda: adapter)
    monkeypatch.setattr(ledger, "atomic", atomic)
    seed_customer_branches(adapter, apply=True)
    return adapter


def sale(key="invoice-edit-sale", **overrides):
    body = d.Sale(**{
        "customer_id": "anncy-trolley", "branch_id": "trolley-fintas", "payment_method": "on_account",
        "external_ref": "order-1", "items": [{"product_id": "trolley-rose-1", "qty_milli": 1000},
                                               {"product_id": "trolley-bouquet-crazy", "qty_milli": 1000}],
        **overrides,
    })
    return ledger.execute("invoice.create", body, ACTOR, key, ledger.sale)


def edit_body(**changes):
    return {"expected_revision": 0, "branch_id": "trolley-fintas", "po_number": "PO-2",
            "external_ref": "order-1", "reason": "Correct order details", **changes}


def edit(ident, key="invoice-edit-test", **changes):
    return ledger.execute(f"invoice.edit:{ident}", d.InvoiceEdit(**edit_body(**changes)), ACTOR, key, edit_invoice(ident))


def test_cash_sell_edit_updates_lines_without_customer_balance(db):
    issued = ledger.execute("invoice.cash", d.CashSellItems(items=[
        {"description": "Original", "amount_fils": 1000}]), ACTOR, "cash-edit-create", ledger.cash_sell)
    ident = issued["id"]
    changes = dict(branch_id=None, po_number=None, external_ref=None, cash_details={
        "items": [{"description": "Updated", "amount_fils": 2500}],
        "customer_name": "Customer", "customer_address": "Address"})
    result = edit(ident, **changes)
    assert edit(ident, **changes) == result
    invoice = db.data[f"invoices/{ident}"]
    assert invoice["total_fils"] == 2500
    assert invoice["lines"][0]["name_en"] == "Updated"
    assert invoice["customer_name_en"] == "Customer"
    assert invoice["number"] == issued["number"]
    assert db.data[f"invoices/{ident}/lines/000"]["total_fils"] == 2500
    assert not any(path.startswith("customer_accounts/") for path in db.data)
    with pytest.raises(HTTPException) as error:
        edit(ident, key="cash-edit-stale", **changes)
    assert error.value.status_code == 409


def test_edit_updates_the_existing_invoice_and_reconciles_balance(db):
    issued = sale()
    ident = issued["id"]
    original = db.data[f"invoices/{ident}"]
    original_day = original["created_at"].astimezone(KUWAIT).date()
    db.collection("invoice_receipts").document(ident).set({"invoice_id": ident, "file_id": "existing-proof"})
    # A later catalogue price does not reprice a product already on the invoice.
    db.collection("pos_company_catalogues").document("anncy-trolley").set({
        "name_en": "Trolley", "prefix": "TRL", "products": [
            {"id": "trolley-rose-1", "name_en": "Rose 1", "barcode": "123", "sale_price_fils": 5000},
        ],
    })
    body = edit_body(branch_id="trolley-hattin", external_ref="order-2", pricing={
        "items": [{"product_id": "trolley-rose-1", "qty_milli": 3000, "expected_price_fils": 1073}],
        "discount_type": "fixed", "discount_fils": 219, "expected_total_fils": 3000,
    })
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            path = f"/invoices/{ident}"
            headers = {"Idempotency-Key": "invoice-api-edit"}
            response = client.post(path + "/edit", json=body, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json() == {"id": ident, "number": "TRL#01", "revision": 1}
            assert client.post(path + "/edit", json=body, headers=headers).json() == response.json()
            assert client.post(path + "/edit", json=body, headers={"Idempotency-Key": "stale-invoice-edit"}).status_code == 409
            invoice = client.get(path).json()
    finally:
        app.dependency_overrides.pop(core.current_user, None)

    assert invoice["number"] == issued["number"] and invoice["id"] == ident
    assert invoice["branch_name_en"] == "Hattin" and invoice["branch_name_ar"] == "حطين"
    assert invoice["receipt_proof"]["file_id"] == "existing-proof"
    assert invoice["po_number"] == "PO-2" and invoice["total_fils"] == 3000
    assert invoice["lines"][0]["unit_price_fils"] == 1073
    assert db.data[f"invoices/{ident}"]["created_at"] == original["created_at"]
    assert f"invoices/{ident}/lines/001" not in db.data
    assert db.data[f"invoices/{ident}/lines/000"] == invoice["lines"][0]
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 3000
    assert statements.statement("anncy-trolley", original_day, original_day)["closing_balance_fils"] == 3000
    assert f'external_orders/{ledger.key("anncy", "trolley-fintas", "order-1")}' not in db.data
    assert db.data[f'external_orders/{ledger.key("anncy", "trolley-hattin", "order-2")}']["invoice_id"] == ident
    revisions = list(db.collection("invoice_revisions").stream())
    assert len(revisions) == 1
    audit = revisions[0].to_dict()
    assert audit["before"]["total_fils"] == 4648 and audit["after"]["total_fils"] == 3000
    assert audit["actor_uid"] == ACTOR["id"] and audit["reason"] == body["reason"]
    assert sale("next-invoice-number", external_ref="order-3", items=[
        {"product_id": "trolley-rose-1", "qty_milli": 1000}])["number"] == "TRL#02"


def test_date_only_edit_updates_invoice_list_and_statement_with_same_number(db):
    issued = sale()
    ident = issued["id"]
    original = datetime(2025, 1, 10, 22, 40, tzinfo=timezone.utc)
    db.collection("invoices").document(ident).update({"created_at": original})
    body = edit_body(po_number=None, invoice_date="2025-01-03")
    headers = {"Idempotency-Key": "date-only-invoice-edit"}
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            path = f"/invoices/{ident}"
            response = client.post(path + "/edit", json=body, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json() == {"id": ident, "number": issued["number"], "revision": 1}
            assert client.post(path + "/edit", json=body, headers=headers).json() == response.json()
            invoice = client.get(path).json()
            target = client.get("/invoices", params={"start": "2025-01-03", "end": "2025-01-03"}).json()
            old = client.get("/invoices", params={"start": "2025-01-11", "end": "2025-01-11"}).json()
    finally:
        app.dependency_overrides.pop(core.current_user, None)

    changed = datetime.fromisoformat(invoice["created_at"])
    assert changed == datetime(2025, 1, 2, 22, 40, tzinfo=timezone.utc)
    assert [row["number"] for row in target["items"]] == [issued["number"]]
    assert not old["items"]
    assert invoice["number"] == issued["number"] and invoice["total_fils"] == issued["total_fils"]
    day = changed.astimezone(KUWAIT).date()
    statement = statements.statement("anncy-trolley", day, day)
    assert statement["closing_balance_fils"] == issued["total_fils"]
    audit = next(iter(db.collection("invoice_revisions").stream())).to_dict()
    assert audit["before"]["created_at"] == original and audit["after"]["created_at"] == changed
    assert edit(ident, expected_revision=1, po_number=None, invoice_date="2025-01-04")["number"] == issued["number"]
    assert db.data[f"invoices/{ident}"]["original_created_at"] == original


def test_invoice_date_cannot_follow_a_linked_return_or_go_into_the_future(db):
    issued = sale()
    ident = issued["id"]
    original = datetime(2025, 1, 10, 10, tzinfo=timezone.utc)
    db.collection("invoices").document(ident).update({"created_at": original})
    ledger.execute("return.create", d.Return(invoice_id=ident, product_id="trolley-rose-1", qty_milli=1000,
                   condition="good", reason="Chronology test", date="2025-01-12"), ACTOR, "return-date-edit", ledger.returned)
    tomorrow = datetime.now(KUWAIT).date() + timedelta(days=1)
    for selected_date, detail in [("2025-01-13", "linked goods return"), (tomorrow, "in the future")]:
        with pytest.raises(HTTPException) as error:
            edit(ident, invoice_date=selected_date)
        assert error.value.status_code == 422 and detail in error.value.detail
    assert db.data[f"invoices/{ident}"]["created_at"] == original
    assert edit(ident, invoice_date="2025-01-12")["number"] == issued["number"]


@pytest.mark.parametrize("condition", ["paid", "returned", "corrected", "cancelled"])
def test_edit_respects_existing_settlement_and_returns(db, condition):
    issued = sale(payment_method="cash" if condition in {"paid", "corrected"} else "on_account")
    ident = issued["id"]
    if condition == "returned":
        db.collection("invoice_state").document(ident).update({"returned": {"trolley-rose-1": {"qty_milli": 1000}}})
    if condition == "corrected":
        ledger.execute(f"invoice.mark-unpaid:{ident}", d.MarkUnpaid(reason="Fix payment"), ACTOR, "mark-edit-unpaid", ledger.mark_unpaid(ident))
    if condition == "cancelled":
        ledger.execute(f"invoice.cancel:{ident}", d.Cancel(reason="Order cancelled"), ACTOR, "cancel-edit-invoice", ledger.cancellation(ident))
    with pytest.raises(HTTPException) as error:
        edit(ident, pricing={"items": [{"product_id": "trolley-rose-1", "qty_milli": 2000}]})
    assert error.value.status_code == 409
    assert not list(db.collection("invoice_revisions").stream())
    if condition != "cancelled":
        assert edit(ident)["number"] == issued["number"]


def test_invalid_branch_and_duplicate_order_reference_cannot_modify_invoice(db):
    first = sale()
    sale("invoice-with-existing-order", external_ref="order-2")
    stored = db.data[f'invoices/{first["id"]}']
    for changes, status in [({"branch_id": "mutlaa-n6"}, 422), ({"external_ref": "order-2"}, 409)]:
        with pytest.raises(HTTPException) as error:
            edit(first["id"], **changes)
        assert error.value.status_code == status
    assert db.data[f'invoices/{first["id"]}'] == stored
    assert not list(db.collection("invoice_revisions").stream())
