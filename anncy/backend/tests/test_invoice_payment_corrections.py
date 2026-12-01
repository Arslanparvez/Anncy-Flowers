"""Unreceived checkout payments are reversed explicitly, without rewriting history."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger as l, statements as s

ACTOR = {"id": "correction-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()
CUSTOMER = "anncy-trolley"


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, l, s, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(l, "atomic", atomic)
    return database


def sale(method="cash", key="correction-test-sale"):
    return l.execute("invoice.create", d.Sale(customer_id=CUSTOMER, payment_method=method,
        items=[d.SaleItem(product_id="trolley-baby-rose", qty_milli=3000)]), ACTOR, key, l.sale)


def correct(invoice, key="correction-test-mark-unpaid", **kwargs):
    body = d.MarkUnpaid(**{"reason": "Payment was not received from the company", **kwargs})
    return l.execute(f'invoice.mark-unpaid:{invoice["id"]}', body, ACTOR, key, l.mark_unpaid(invoice["id"]))


def statement(start=TODAY, end=TODAY):
    return s.statement(CUSTOMER, start, end)


def overview(day=TODAY):
    return next(row for row in s.company_accounts(day)["companies"] if row["customer"]["id"] == CUSTOMER)


def return_one(invoice):
    return l.execute("return.create", d.Return(invoice_id=invoice["id"], customer_id=CUSTOMER,
        product_id="trolley-baby-rose", qty_milli=1000, condition="good", reason="Returned one bouquet"),
        ACTOR, "correction-test-return", l.returned)


def receipt(amount):
    return l.execute("customer.payment", d.CustomerPayment(customer_id=CUSTOMER, amount_fils=amount,
        kind="receipt", payment_method="bank_transfer", date=TODAY, reference="ACTUAL-BANK-001",
        reason="Actual company bank receipt"), ACTOR, "correction-test-receipt", l.customer_payment)


@pytest.mark.parametrize("method", ["cash", "bank_transfer", "cheque"])
def test_payment_correction_preserves_source_and_reconciles_every_view(db, method):
    invoice = sale(method)
    source = deepcopy(db.data[f'invoices/{invoice["id"]}'])
    result = correct(invoice, expected_total_fils=18525)
    assert db.data[f'invoices/{invoice["id"]}'] == source
    correction = db.data[f'invoice_payment_corrections/{result["correction_id"]}']
    state = db.data[f'invoice_state/{invoice["id"]}']
    assert correction["original_payment_method"] == method
    assert correction["total_fils"] == result["total_fils"] == 18525
    assert correction["reason"] == "Payment was not received from the company"
    assert state["payment_correction"] == {"id": result["correction_id"], **correction}
    assert state["returned"] == {} and state["refund_fils"] == 0 and not state["cancelled"]
    assert db.data[f'audit_logs/{result["correction_id"]}']["entity_ref"] == invoice["id"]
    assert db.data[f'audit_logs/{result["correction_id"]}']["action"].startswith("invoice.mark-unpaid:")
    rows = statement()["rows"]
    assert [row["kind"] for row in rows] == ["invoice", "settlement", "payment_correction"]
    assert rows[1]["credit_fils"] == rows[2]["debit_fils"] == 18525
    assert rows[1]["payment_reversed"] is True
    assert rows[1]["reversal_reference"] == rows[2]["payment_number"] == f'REV / POS / {invoice["number"]}'
    assert rows[2]["original_payment_method"] == method
    assert statement()["closing_balance_fils"] == result["balance_fils"] == 18525
    assert overview()["received_fils"] == overview()["refunded_fils"] == 0
    assert overview()["invoiced_fils"] == overview()["balance_fils"] == overview()["outstanding_fils"] == 18525
    assert db.data[f"customer_account_balances/{CUSTOMER}"]["balance_fils"] == 18525
    detail = operations.invoice_detail(invoice["id"], ACTOR)
    listed = operations.invoices(TODAY, TODAY, 100, None, False, ACTOR)["items"][0]
    company = s.company_invoices(CUSTOMER, TODAY, TODAY)["items"][0]
    for row in (detail, listed, company):
        assert row["payment_method"] == "on_account"
        assert row["original_payment_method"] == method
        assert row["payment_correction"]["id"] == result["correction_id"]
    assert not any(path.startswith(("inventory_", "warehouses/", "branches/", "damaged_stock/")) for path in db.data)
    with ZipFile(BytesIO(s.statement_workbook(statement()).getvalue())) as archive:
        xml = archive.read("xl/worksheets/sheet1.xml").decode()
        assert result["payment_correction"]["reference"] in xml
        assert ">18.525<" in xml


def test_retry_is_exactly_once_and_new_key_cannot_correct_twice(db):
    invoice = sale()
    first = correct(invoice)
    before = deepcopy(db.data)
    assert correct(invoice) == first and db.data == before
    for kwargs in ({"key": "another-correction-key"}, {"reason": "Changed correction reason"}):
        with pytest.raises(HTTPException) as error:
            correct(invoice, **kwargs)
        assert error.value.status_code == 409 and db.data == before
    assert len(list(db.collection("invoice_payment_corrections").stream())) == 1


def test_old_statement_stays_settled_and_correction_uses_recorded_date(db):
    invoice = sale()
    yesterday = TODAY - timedelta(days=1)
    db.data[f'invoices/{invoice["id"]}']["created_at"] -= timedelta(days=1)
    old_statement = statement(yesterday, yesterday)
    old_overview = overview(yesterday)
    correct(invoice)
    assert statement(yesterday, yesterday) == old_statement
    assert overview(yesterday) == old_overview
    assert old_statement["closing_balance_fils"] == 0
    assert old_statement["rows"][1]["payment_reversed"] is False
    current = statement()
    assert current["opening_balance_fils"] == 0
    assert [row["kind"] for row in current["rows"]] == ["payment_correction"]
    assert current["rows"][0]["date"] == TODAY.isoformat()
    assert current["closing_balance_fils"] == 18525


def test_cancellation_reverses_corrected_due_without_cash_refund(db):
    invoice = sale()
    original = deepcopy(db.data[f'invoices/{invoice["id"]}'])
    correction = correct(invoice)
    l.execute(f'invoice.cancel:{invoice["id"]}', d.Cancel(reason="Cancelled company sale"),
              ACTOR, "cancel-after-correction", l.cancellation(invoice["id"]))
    assert db.data[f'invoices/{invoice["id"]}'] == original
    assert db.data[f'invoice_state/{invoice["id"]}']["payment_correction"] == correction["payment_correction"]
    assert db.data[f'cancellations/{invoice["id"]}']["payment_method"] == "on_account"
    assert [row["kind"] for row in statement()["rows"]] == ["invoice", "settlement", "payment_correction", "cancellation"]
    assert overview()["balance_fils"] == overview()["received_fils"] == overview()["refunded_fils"] == 0
    assert overview()["invoiced_fils"] == 0
    assert db.data[f"customer_account_balances/{CUSTOMER}"]["balance_fils"] == 0


@pytest.mark.parametrize("before_correction", [True, False])
def test_returns_and_real_receipts_reconcile_and_keep_return_state(db, before_correction):
    invoice = sale()
    if before_correction:
        return_one(invoice)
    correct(invoice)
    if not before_correction:
        return_one(invoice)
    receipt(5000)
    state = db.data[f'invoice_state/{invoice["id"]}']
    assert state["returned"]["trolley-baby-rose"] == {"qty_milli": 1000, "refund_fils": 6175, "cost_fils": 0}
    assert state["refund_fils"] == 6175
    assert state["payment_correction"]
    assert statement()["closing_balance_fils"] == 7350
    assert overview()["received_fils"] == 5000 and overview()["returned_fils"] == 6175
    assert overview()["outstanding_fils"] == 7350
    assert db.data[f"customer_account_balances/{CUSTOMER}"]["balance_fils"] == 7350


@pytest.mark.parametrize("mutation", ["on_account", "cancelled", "inactive", "legacy", "inventory", "unknown_company", "wrong_channel", "bad_total"])
def test_ineligible_invoice_cannot_write_any_correction(db, mutation):
    invoice = sale("on_account" if mutation == "on_account" else "cash")
    source = db.data[f'invoices/{invoice["id"]}']
    if mutation == "cancelled":
        db.data[f'invoice_state/{invoice["id"]}']["cancelled"] = True
    if mutation == "inactive":
        source["status"] = "draft"
    if mutation == "legacy":
        source["schema_version"] = 1
    if mutation == "inventory":
        source["inventory_tracked"] = True
    if mutation == "unknown_company":
        source["customer_id"] = "unconfigured-company"
    if mutation == "wrong_channel":
        source["channel_id"] = "other-channel"
    if mutation == "bad_total":
        source["total_fils"] = "18525"
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        correct(invoice)
    assert error.value.status_code == 409 and db.data == before


def test_unknown_no_access_and_snapshot_conflicts_leave_every_record_unchanged(db, monkeypatch):
    invoice = sale()
    before = deepcopy(db.data)
    for ident, expected_status, kwargs in (("missing", 404, {}), (invoice["id"], 409, {"expected_total_fils": 18526})):
        with pytest.raises(HTTPException) as error:
            correct({"id": ident}, **kwargs)
        assert error.value.status_code == expected_status and db.data == before
    monkeypatch.setattr(l, "can_use", lambda *args: False)
    with pytest.raises(HTTPException) as denied:
        correct(invoice)
    assert denied.value.status_code == 403 and db.data == before


def test_api_requires_authentication_reason_and_snapshot_then_returns_correction(db):
    invoice = sale()
    path = f'/invoices/{invoice["id"]}/mark-unpaid'
    headers = {"Idempotency-Key": "mark-unpaid-api-test"}
    try:
        with TestClient(app) as client:
            assert client.post(path, headers=headers, json={"reason": "Never received"}).status_code == 401
            app.dependency_overrides[core.current_user] = lambda: ACTOR
            before = deepcopy(db.data)
            for body in ({}, {"reason": "x"}, {"reason": "Never received", "expected_total_fils": "18525"}):
                assert client.post(path, headers=headers, json=body).status_code == 422
                assert db.data == before
            response = client.post(path, headers=headers, json={"reason": "Never received", "expected_total_fils": 18525})
            assert response.status_code == 200, response.text
            assert response.json()["payment_method"] == "on_account"
            assert response.json()["original_payment_method"] == "cash"
            assert client.post(path, headers=headers, json={"reason": "Never received", "expected_total_fils": 18525}).json() == response.json()
    finally:
        app.dependency_overrides.clear()
