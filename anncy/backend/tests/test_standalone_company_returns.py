from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import core
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.services import ledger, statements
from app.services.reporting import KUWAIT


CUSTOMER = "anncy-mutlaa"
TODAY = datetime.now(KUWAIT).date()
ACTOR = {"id": "standalone-return", "role": "user", "active": True, "access_mode": "mvp"}


@pytest.fixture
def setup(monkeypatch):
    db = MemoryDB()
    for module in (core, ledger, statements):
        monkeypatch.setattr(module, "get_db", lambda: db)
    monkeypatch.setattr(ledger, "atomic", atomic)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            yield db, client
    finally:
        app.dependency_overrides.pop(core.current_user, None)


def body(**changes):
    return {"customer_id": CUSTOMER, "date": str(TODAY), "reason": "Unsold flowers returned",
            "items": [{"product_id": "mutlaa-zohour-banch", "qty_milli": 2000},
                      {"product_id": "mutlaa-balloon", "qty_milli": 3000, "condition": "damaged"}], **changes}


def post(client, payload, key="standalone-return-test"):
    return client.post("/company-returns/standalone", json=payload, headers={"Idempotency-Key": key})


def test_return_without_any_sale_credits_the_statement_and_saves_product_names(setup):
    db, client = setup
    response = post(client, body(expected_refund_fils=11700))
    assert response.status_code == 201, response.text
    saved = response.json()
    assert saved["refund_fils"] == 11700 and saved["balance_fils"] == -11700
    assert saved["invoice_reference"] is None
    assert [line["unit_price_fils"] for line in saved["items"]] == [4500, 900]
    assert post(client, body(expected_refund_fils=11700)).json() == saved
    assert len(list(db.collection("returns").stream())) == 2
    assert not list(db.collection("invoices").stream())
    assert not list(db.collection("invoice_state").stream())
    assert db.data[f"customer_account_balances/{CUSTOMER}"]["balance_fils"] == -11700
    history = client.get("/company-returns", params={"customer_id": CUSTOMER, "start": TODAY, "end": TODAY}).json()
    assert {row["name_en"] for row in history["items"]} == {"Zohour Banch", "Balloon"}
    assert all(row["invoice_id"] is None for row in history["items"])
    statement = statements.statement(CUSTOMER, TODAY, TODAY)
    assert statement["closing_balance_fils"] == -11700
    assert {row["return_number"] for row in statement["rows"]} == {saved["number"]}
    assert all(row["invoice_id"] is None and row["kind"] == "return" for row in statement["rows"])


def test_reference_is_optional_text_and_catalogue_changes_reprice_at_save(setup):
    db, client = setup
    db.collection("pos_company_catalogues").document(CUSTOMER).set({
        "name_en": "Multaa", "prefix": "MLT", "products": [
            {"id": "mutlaa-zohour-banch", "name_en": "Flowers by the bunch", "sale_price_fils": 5000},
        ],
    })
    items = [{"product_id": "mutlaa-zohour-banch", "qty_milli": 3000}]
    stale = post(client, body(items=items, expected_refund_fils=13500))
    assert stale.status_code == 409
    assert not list(db.collection("returns").stream())
    response = post(client, body(items=items, invoice_reference="EXTERNAL-123", expected_refund_fils=15000))
    assert response.status_code == 201, response.text
    assert response.json()["items"][0]["name_en"] == "Flowers by the bunch"
    statement = statements.statement(CUSTOMER, TODAY, TODAY)
    assert statement["rows"][0]["return_number"] == "EXTERNAL-123"
    assert statement["closing_balance_fils"] == -15000


@pytest.mark.parametrize("changes,status", [
    ({"items": []}, 422),
    ({"items": [{"product_id": "trolley-rose-1", "qty_milli": 2000}]}, 422),
    ({"items": [{"product_id": "mutlaa-balloon", "qty_milli": 1500}]}, 422),
    ({"date": str(TODAY + timedelta(days=1))}, 422),
])
def test_invalid_returns_cannot_update_accounts(setup, changes, status):
    db, client = setup
    assert post(client, body(**changes)).status_code == status
    assert not db.data
