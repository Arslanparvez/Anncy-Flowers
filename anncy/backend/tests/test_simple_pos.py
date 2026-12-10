"""Exercise the live register against an empty database, without any stock setup."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, domain as d, pos_catalogue
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger as l

ACTOR = {"id": "simple-pos-test", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, l, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(l, "atomic", atomic)
    return database


def sale(customer="anncy-trolley", items=None, **overrides):
    return d.Sale(**{"customer_id": customer, "payment_method": "cash",
                     "items": items or [{"product_id": "trolley-bouquet-rose", "qty_milli": 1000}], **overrides})


def issue(body, key="simple-pos-sale"):
    return l.execute("invoice.create", body, ACTOR, key, l.sale)


def assert_no_stock(db):
    assert not any(path.startswith(("inventory_", "warehouses/", "branches/")) for path in db.data)


def test_trolley_bill_saves_exact_three_decimal_prices_without_stock(db):
    result = issue(sale(items=[{"product_id": "trolley-bouquet-rose", "qty_milli": 1000},
                               {"product_id": "trolley-baby-rose", "qty_milli": 1000}], expected_total_fils=14268))
    invoice = db.data["invoices/"+result["id"]]
    assert result["number"] == "TRL#01"
    assert result["total_fils"] == 14268
    assert [line["unit_price_fils"] for line in invoice["lines"]] == [8093, 6175]
    assert invoice["channel_id"] == "anncy"
    assert invoice["branch_id"] is None and invoice["warehouse_id"] is None
    assert invoice["inventory_tracked"] is False
    assert invoice["customer_name_en"] == "Trolley"
    assert invoice["company_name_en"] == "Anncy Flowers"
    assert_no_stock(db)


def test_saad_bill_uses_listed_prices_without_automatic_discount(db):
    result = issue(sale("anncy-saad", [{"product_id": "saad-liliyem", "qty_milli": 16000}],
                        expected_total_fils=72000))
    invoice = db.data["invoices/"+result["id"]]
    assert invoice["subtotal_fils"] == 72000
    assert invoice["discount_fils"] == 0
    assert invoice["discount_bps"] == 0
    assert result["total_fils"] == 72000
    assert_no_stock(db)


@pytest.mark.parametrize("requested_discount", [{}, {"discount_type": "fixed", "discount_fils": 500}])
def test_mutlaa_bill_automatically_applies_25_percent(db, requested_discount):
    customer = next(row for row in pos_catalogue.CUSTOMERS if row["id"] == "anncy-mutlaa")
    db.collection(pos_catalogue.CATALOGUE_COLLECTION).document(customer["id"]).set({**customer, "discount_bps": 0})
    result = issue(sale("anncy-mutlaa", [
        {"product_id": "mutlaa-zohour-banch", "qty_milli": 11000},
        {"product_id": "mutlaa-rose-bouquet", "qty_milli": 1000},
        {"product_id": "mutlaa-rose-habbah", "qty_milli": 10000},
        {"product_id": "mutlaa-balloon", "qty_milli": 70000},
    ], expected_total_fils=95812, payment_method="on_account", **requested_discount))
    invoice = db.data["invoices/"+result["id"]]
    assert invoice["subtotal_fils"] == 127750
    assert invoice["discount_type"] == "percent"
    assert invoice["discount_fils"] == 31938
    assert invoice["discount_bps"] == 2500
    assert sum(line["total_fils"] for line in invoice["lines"]) == 95812
    assert sum(line["discount_fils"] for line in invoice["lines"]) == 31938
    assert db.data["customer_account_balances/anncy-mutlaa"]["balance_fils"] == 95812
    assert_no_stock(db)


def test_same_bill_barcode_has_customer_specific_names_and_prices(db):
    mutlaa = issue(sale("anncy-mutlaa", [{"product_id": "mutlaa-baby-rose", "qty_milli": 1000}]), "mutlaa-price")
    saad = issue(sale("anncy-saad", [{"product_id": "saad-rose-baby", "qty_milli": 1000}]), "saad-price")
    trolley = issue(sale(items=[{"product_id": "trolley-baby-rose", "qty_milli": 1000}]), "trolley-price")
    lines = [db.data["invoices/"+r["id"]]["lines"][0] for r in (mutlaa, saad, trolley)]
    assert {line["barcode"] for line in lines} == {"895060123765"}
    assert [line["unit_price_fils"] for line in lines] == [6250, 4000, 6175]


@pytest.mark.parametrize("overrides", [
    {"customer_id": None}, {"customer_id": "green-leaf"}, {"branch_id": "some-branch"},
    {"items": [{"product_id": "mutlaa-balloon", "qty_milli": 1000}]},
    {"items": [{"product_id": "joori-stem", "qty_milli": 1000}]},
])
def test_invalid_customer_branch_or_product_is_rejected_atomically(db, overrides):
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        issue(sale(**overrides))
    assert error.value.status_code == 422
    assert db.data == before


def test_stale_or_tampered_price_and_total_do_not_consume_invoice_numbers(db):
    for override in (
        {"items": [{"product_id": "trolley-bouquet-rose", "qty_milli": 1000, "expected_price_fils": 1}]},
        {"expected_total_fils": 1},
    ):
        with pytest.raises(HTTPException) as error:
            issue(sale(**override))
        assert error.value.status_code == 409
        assert not db.data
    assert issue(sale())["number"] == "TRL#01"


def test_retry_and_cancellation_keep_one_invoice_and_never_restore_stock(db):
    body = sale(payment_method="on_account")
    first = issue(body)
    assert issue(body) == first
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 8093
    l.execute("invoice.cancel:"+first["id"], d.Cancel(reason="Customer cancelled the order"),
              ACTOR, "simple-pos-cancel", l.cancellation(first["id"]))
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == 0
    assert db.data["invoice_counters/customer:anncy-trolley"]["last_value"] == 1
    assert issue(body, "simple-pos-after-cancel")["number"] == "TRL#02"
    assert_no_stock(db)


def test_concurrent_retries_do_not_duplicate_invoices(db):
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda n: issue(sale(), f"simple-order-{n}"), list(range(12))*2))
    assert len({row["id"] for row in results}) == 12
    assert {row["number"] for row in results} == {f"TRL#{n:02d}" for n in range(1, 13)}
    assert_no_stock(db)


def test_authenticated_configuration_and_invoice_api_need_no_branch_or_warehouse(db):
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            config = client.get("/pos/configuration").json()
            assert config["company"]["name_en"] == "Anncy Flowers"
            assert {c["id"]: c["discount_bps"] for c in config["customers"]} == {
                "anncy-trolley": 0, "anncy-mutlaa": 2500, "anncy-saad": 0}
            assert [c["name_en"] for c in config["customers"]] == [
                "Trolley", "Jamaya Al Multaa City", "Jamaya Madinat Saad Al Abdullah Cooperative Society"]
            assert [(c["id"], len(c["products"])) for c in config["customers"]] == [
                ("anncy-trolley", 4), ("anncy-mutlaa", 6), ("anncy-saad", 5)]
            body = {"customer_id": "anncy-trolley", "payment_method": "cash", "items": [
                {"product_id": "trolley-rose-1", "qty_milli": 1000, "expected_price_fils": 1073}]}
            response = client.post("/invoices", json=body, headers={"Idempotency-Key": "simple-api-checkout"})
            assert response.status_code == 201, response.text
            detail = client.get("/invoices/"+response.json()["id"])
            assert detail.status_code == 200
            assert detail.json()["lines"][0]["unit_price_fils"] == 1073
            assert detail.json()["state"]["cancelled"] is False
        assert_no_stock(db)
    finally:
        app.dependency_overrides.clear()
