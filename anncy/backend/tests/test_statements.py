from copy import deepcopy
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.fixtures import seed
from app.main import app
from app.routers import operations
from app.services import ledger as l, statements as s

ACTOR = {"id": "statement-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()


@pytest.fixture
def db(monkeypatch):
    db = MemoryDB()
    seed(db)
    for module in (core, l, s, operations):
        monkeypatch.setattr(module, "get_db", lambda: db)
    monkeypatch.setattr(l, "atomic", atomic)
    l.execute("opening", d.Adjustment(warehouse_id="main", product_id="joori-bouquet", delta_milli=100000,
              unit_cost_fils=1300, reason="Fictional stock for statement tests"), ACTOR, "statement-opening", l.adjustment)
    return db


def sale(method="on_account", key="statement-sale", qty=2000):
    return l.execute("invoice.create", d.Sale(channel_id="trolley", branch_id="trolley-demo", customer_id="green-leaf",
        payment_method=method, po_number="PO-5552" if key == "statement-sale" else None,
        items=[d.SaleItem(product_id="joori-bouquet", qty_milli=qty)]), ACTOR, key, l.sale)


def payment(amount=3000, kind="receipt", reference="BANK-001", day=TODAY, key="statement-receipt"):
    return l.execute("customer.payment", d.CustomerPayment(customer_id="green-leaf", amount_fils=amount,
        kind=kind, payment_method="bank_transfer", date=day, reference=reference,
        reason="Fictional customer account entry"), ACTOR, key, l.customer_payment)


def test_on_account_requires_customer_and_does_not_expand_expense_methods():
    with pytest.raises(ValidationError):
        d.Sale(channel_id="store", branch_id="store-demo", payment_method="on_account",
               items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000)])
    with pytest.raises(ValidationError):
        d.Expense(date=TODAY, description="Invalid credit expense", amount_fils=100, category="other", payment_method="on_account")


def test_pre_soa_queued_sale_keeps_its_request_hash_and_replays_safely(db):
    body = d.Sale(channel_id="store", branch_id="store-demo", payment_method="cash",
                  items=[d.SaleItem(product_id="joori-bouquet", qty_milli=1000)])
    result = l.execute("invoice.create", body, ACTOR, "pre-soa-queued-sale", l.sale)
    old_payload = body.model_dump(mode="json")
    old_payload.pop("po_number")
    old_hash = l.key(json.dumps(old_payload, sort_keys=True, separators=(",", ":")))
    op = db.data["operations/" + result["id"]]
    assert op["request_hash"] == old_hash
    before = deepcopy(db.data)
    assert l.execute("invoice.create", d.Sale(**old_payload), ACTOR, "pre-soa-queued-sale", l.sale) == result
    assert db.data == before


def test_credit_invoice_receipt_and_return_are_exact_and_company_wide(db):
    invoice = sale()
    assert db.data["customer_account_balances/green-leaf"]["balance_fils"] == 11000
    receipt = payment()
    l.execute("return.create", d.Return(invoice_id=invoice["id"], product_id="joori-bouquet", branch_id="trolley-demo",
        qty_milli=1000, condition="good", reason="Fictional credit note"), ACTOR, "statement-return", l.returned)
    result = s.statement("green-leaf", TODAY, TODAY)
    assert result["opening_balance_fils"] == 0
    assert result["total_debit_fils"] == 11000
    assert result["total_credit_fils"] == 8500
    assert result["closing_balance_fils"] == 2500
    assert [row["kind"] for row in result["rows"]] == ["invoice", "receipt", "return"]
    assert result["rows"][0]["po_number"] == "PO-5552"
    assert result["rows"][1]["payment_number"] == "BANK-001"
    assert result["rows"][2]["return_number"] == invoice["number"]
    assert receipt["balance_fils"] == 8000
    assert db.data["customer_account_balances/green-leaf"]["balance_fils"] == result["closing_balance_fils"]


@pytest.mark.parametrize("method", ["cash", "bank_transfer", "cheque"])
def test_paid_invoice_and_refunded_return_never_create_false_debt(db, method):
    invoice = sale(method=method)
    l.execute("return.create", d.Return(invoice_id=invoice["id"], product_id="joori-bouquet", branch_id="trolley-demo",
        qty_milli=1000, condition="damaged", reason="Fictional refunded return"), ACTOR, "paid-return", l.returned)
    data = s.statement("green-leaf", TODAY, TODAY)
    assert data["closing_balance_fils"] == 0
    assert [row["kind"] for row in data["rows"]] == ["invoice", "settlement", "return", "return_refund"]
    assert data["total_debit_fils"] == data["total_credit_fils"] == 16500


@pytest.mark.parametrize("method", ["cash", "on_account"])
def test_cancelled_customer_invoice_reverses_balance_without_erasing_source(db, method):
    invoice = sale(method=method)
    l.execute("invoice.cancel", d.Cancel(reason="Fictional cancellation"), ACTOR, "statement-cancel", l.cancellation(invoice["id"]))
    data = s.statement("green-leaf", TODAY, TODAY)
    assert data["closing_balance_fils"] == 0
    assert invoice["id"] in {row["invoice_id"] for row in data["rows"]}
    if method == "on_account":
        assert db.data["customer_account_balances/green-leaf"]["balance_fils"] == 0
        assert [row["kind"] for row in data["rows"]] == ["invoice", "cancellation"]
    else:
        assert data["rows"][-1]["kind"] == "cancellation_refund"


def test_opening_balance_carries_all_earlier_activity_and_respects_kuwait_boundary(db):
    invoice = sale()
    # 21:00 UTC is the start of the next Kuwait business date.
    prior = TODAY - timedelta(days=1)
    db.data["invoices/"+invoice["id"]]["created_at"] = datetime.combine(prior, datetime.min.time(), timezone.utc)
    payment(day=prior, amount=2000)
    payment(day=TODAY, amount=1000, reference="BANK-002", key="receipt-two")
    data = s.statement("green-leaf", TODAY, TODAY)
    assert data["opening_balance_fils"] == 9000
    assert len(data["rows"]) == 1 and data["rows"][0]["kind"] == "receipt"
    assert data["closing_balance_fils"] == 8000
    db.data["invoices/"+invoice["id"]]["created_at"] = datetime.combine(prior, datetime.min.time(), timezone.utc).replace(hour=21)
    data = s.statement("green-leaf", TODAY, TODAY)
    assert data["opening_balance_fils"] == -2000
    assert any(row["kind"] == "invoice" for row in data["rows"])


def test_future_sources_are_excluded_and_customer_scope_isolated(db):
    invoice = sale()
    payment(amount=1500)
    # A future source cannot affect a prior end-date balance.
    future = TODAY + timedelta(days=1)
    db.data["invoices/"+invoice["id"]]["created_at"] += timedelta(days=1)
    data = s.statement("green-leaf", TODAY, TODAY)
    assert data["closing_balance_fils"] == -1500
    db.collection("customers").document("other").set({"name_en": "Other company", "active": True})
    assert s.statement("other", TODAY, TODAY)["rows"] == []


def test_receipt_idempotency_reference_dedupe_and_refund_credit_limit_are_atomic(db):
    payment(amount=4000)
    before = deepcopy(db.data)
    assert payment(amount=4000)["balance_fils"] == -4000
    assert db.data == before
    with pytest.raises(HTTPException) as duplicate:
        payment(amount=4000, reference="bank-001", key="same-reference-new-key")
    assert duplicate.value.status_code == 409
    with pytest.raises(HTTPException) as excessive:
        payment(amount=4001, kind="refund", reference="REF-001", key="excess-refund")
    assert excessive.value.status_code == 409
    assert db.data == before
    result = payment(amount=4000, kind="refund", reference="REF-001", key="full-refund")
    assert result["balance_fils"] == 0
    assert s.statement("green-leaf", TODAY, TODAY)["closing_balance_fils"] == 0
    assert db.data["customer_payments/"+result["id"]]["actor_uid"] == ACTOR["id"]


def test_payment_cannot_be_dated_in_future(db):
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as future:
        payment(day=TODAY+timedelta(days=1))
    assert future.value.status_code == 422 and db.data == before


def test_statement_range_and_source_caps_fail_instead_of_showing_partial_balance(db, monkeypatch):
    with pytest.raises(HTTPException):
        s.statement("green-leaf", TODAY, TODAY-timedelta(days=1))
    with pytest.raises(HTTPException):
        s.statement("green-leaf", TODAY-timedelta(days=367), TODAY)
    sale()
    sale(key="second-source")
    monkeypatch.setattr(s, "SOURCE_LIMIT", 1)
    with pytest.raises(HTTPException) as large:
        s.statement("green-leaf", TODAY, TODAY)
    assert large.value.status_code == 422


def test_export_has_nine_columns_numeric_kwd_cached_running_formulas_and_print_layout(db):
    sale()
    payment(amount=1)
    data = s.statement("green-leaf", TODAY, TODAY)
    data["customer"]["name_en"] = '=HYPERLINK("https://example.invalid","not a formula")'
    content = s.statement_workbook(data).getvalue()
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(BytesIO(content)) as archive:
        for name in archive.namelist():
            if name.endswith(".xml") or name.endswith(".rels"):
                ET.fromstring(archive.read(name))
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        assert len(sheet.findall("s:cols/s:col", ns)) == 9
        assert sheet.find("s:pageSetup", ns).attrib["orientation"] == "landscape"
        assert sheet.find("s:sheetViews/s:sheetView/s:pane", ns).attrib["state"] == "frozen"
        assert sheet.find('.//s:c[@r="C3"]', ns).attrib["t"] == "inlineStr"
        assert sheet.find('.//s:c[@r="C3"]/s:f', ns) is None
        assert sheet.find('.//s:c[@r="G10"]/s:v', ns).text == "11.000"
        assert sheet.find('.//s:c[@r="I11"]/s:f', ns).text == "I10+G11-H11"
        assert Decimal(sheet.find('.//s:c[@r="I11"]/s:v', ns).text) == Decimal("10.999")
        styles = archive.read("xl/styles.xml").decode()
        assert "#,##0.000" in styles


def test_authenticated_statement_and_customer_payment_api(db):
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        sale()
        with TestClient(app) as client:
            response = client.post("/customer-payments", headers={"Idempotency-Key": "statement-api-receipt"},
                json={"customer_id": "green-leaf", "amount_fils": 2000, "kind": "receipt", "payment_method": "bank_transfer",
                      "date": TODAY.isoformat(), "reference": "API-001", "reason": "Fictional API receipt"})
            assert response.status_code == 201
            params = {"customer_id": "green-leaf", "start": TODAY.isoformat(), "end": TODAY.isoformat()}
            statement = client.get("/reports/statement", params=params)
            assert statement.status_code == 200 and statement.json()["closing_balance_fils"] == 9000
            exported = client.get("/exports/statement.xlsx", params=params)
            assert exported.status_code == 200 and exported.content[:2] == b"PK"
            assert exported.headers["cache-control"] == "no-store"
    finally:
        app.dependency_overrides.clear()
