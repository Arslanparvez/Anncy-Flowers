"""Current company accounts reconcile from sources without inventory setup."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import json
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger as l, statements as s

ACTOR = {"id": "company-account-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, l, s, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(l, "atomic", atomic)
    return database


def sale(method="on_account", key="company-test-sale", customer="anncy-trolley", product="trolley-baby-rose", qty=3000, **kwargs):
    body = d.Sale(customer_id=customer, payment_method=method,
                  items=[d.SaleItem(product_id=product, qty_milli=qty)], **kwargs)
    return l.execute("invoice.create", body, ACTOR, key, l.sale)


def returned(invoice, key="company-test-return", **kwargs):
    body = d.Return(**{"invoice_id": invoice["id"], "customer_id": "anncy-trolley", "product_id": "trolley-baby-rose",
                       "qty_milli": 1000, "condition": "good", "reason": "Company returned one bouquet", **kwargs})
    return l.execute("return.create", body, ACTOR, key, l.returned)


def payment(amount, kind="receipt", key="company-test-payment", **kwargs):
    body = d.CustomerPayment(**{"customer_id": "anncy-trolley", "kind": kind, "amount_fils": amount,
                                "payment_method": "bank_transfer", "date": TODAY,
                                "reference": key, "reason": "Company account payment", **kwargs})
    return l.execute("customer.payment", body, ACTOR, key, l.customer_payment)


def test_payment_slip_is_retained_and_retry_is_once(db):
    db.data['file_metadata/payment-slip-test'] = {
        'uploaded_by': ACTOR['id'], 'purpose': 'payment_receipt', 'status': 'ready'}
    first = payment(1000, payment_method='cash', receipt_file_id='payment-slip-test')
    assert payment(1000, payment_method='cash', receipt_file_id='payment-slip-test') == first
    source = db.data[f'customer_payments/{first["id"]}']
    assert source['receipt_file_id'] == 'payment-slip-test'
    report = s.statement('anncy-trolley', TODAY, TODAY)
    assert report['closing_balance_fils'] == -1000
    assert report['rows'][0]['receipt_file_id'] == 'payment-slip-test'


@pytest.mark.parametrize('metadata', [
    {'uploaded_by': 'another-user', 'purpose': 'payment_receipt', 'status': 'ready'},
    {'uploaded_by': ACTOR['id'], 'purpose': 'expense_receipt', 'status': 'ready'},
    {'uploaded_by': ACTOR['id'], 'purpose': 'payment_receipt', 'status': 'pending_upload'},
])
def test_payment_slip_rejects_unready_or_unowned_upload(db, metadata):
    db.data['file_metadata/payment-slip-test'] = metadata
    with pytest.raises(HTTPException) as error:
        payment(1000, receipt_file_id='payment-slip-test')
    assert error.value.status_code == 422
    assert not list(db.collection('customer_payments').stream())


def assert_no_stock(db):
    assert not any(path.startswith(("inventory_", "warehouses/", "branches/", "damaged_stock/")) for path in db.data)


def summary(customer_id="anncy-trolley", day=TODAY):
    data = s.company_accounts(day)
    return next(row for row in data["companies"] if row["customer"]["id"] == customer_id)


def test_all_three_companies_have_zero_accounts_before_first_sale_without_writes(db):
    data = s.company_accounts(TODAY)
    assert [row["customer"]["name_en"] for row in data["companies"]] == [
        "Trolley", "Jamaya Al Multaa City", "Jamaya Madinat Saad Al Abdullah Cooperative Society"]
    assert data["total_outstanding_fils"] == data["total_credit_fils"] == data["net_balance_fils"] == 0
    for row in data["companies"]:
        statement = s.statement(row["customer"]["id"], TODAY, TODAY)
        assert not statement["rows"]
        assert statement["opening_balance_fils"] == statement["closing_balance_fils"] == 0
    assert not db.data


def test_credit_sale_receipt_and_return_reconcile_in_statement_and_company_totals(db):
    invoice = sale()
    payment(5000)
    credit = returned(invoice)
    account = summary()
    assert account["invoiced_fils"] == 18525
    assert account["received_fils"] == 5000
    assert account["returned_fils"] == credit["refund_fils"] == 6175
    assert account["balance_fils"] == account["outstanding_fils"] == 7350
    statement = s.statement("anncy-trolley", TODAY, TODAY)
    assert [row["kind"] for row in statement["rows"]] == ["invoice", "receipt", "return"]
    assert statement["closing_balance_fils"] == account["balance_fils"]
    assert db.data["customer_account_balances/anncy-trolley"]["balance_fils"] == account["balance_fils"]
    assert credit["settlement"] == "account_credit"
    assert statement["rows"][-1]["return_number"] == invoice["number"]
    assert summary("anncy-mutlaa")["balance_fils"] == summary("anncy-saad")["balance_fils"] == 0
    assert_no_stock(db)


@pytest.mark.parametrize("method", ["cash", "bank_transfer", "cheque"])
@pytest.mark.parametrize("condition", ["good", "damaged"])
def test_paid_return_creates_credit_until_explicit_refund_payout(db, method, condition):
    invoice = sale(method=method)
    returned(invoice, condition=condition)
    statement = s.statement("anncy-trolley", TODAY, TODAY)
    assert [row["kind"] for row in statement["rows"]] == ["invoice", "settlement", "return"]
    assert statement["closing_balance_fils"] == -6175
    assert summary()["credit_fils"] == 6175
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as over:
        payment(6176, "refund", key="too-large-payout")
    assert over.value.status_code == 409 and db.data == before
    payout = payment(6175, "refund", key="actual-return-refund")
    assert payout["balance_fils"] == 0
    assert s.statement("anncy-trolley", TODAY, TODAY)["closing_balance_fils"] == 0
    assert summary()["refunded_fils"] == 6175
    assert summary()["received_fils"] == 18525
    assert_no_stock(db)


def test_partial_returns_use_cumulative_discounted_total_and_cannot_exceed_sale(db):
    invoice = sale(discount_type="fixed", discount_fils=1)
    results = [returned(invoice, key=f"discounted-return-{n}") for n in range(3)]
    assert sum(row["refund_fils"] for row in results) == 18524
    assert [row["refund_fils"] for row in results] == [6175, 6174, 6175]
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as excessive:
        returned(invoice, key="one-too-many")
    assert excessive.value.status_code == 409 and db.data == before
    assert summary()["balance_fils"] == 0
    assert_no_stock(db)


@pytest.mark.parametrize("overrides", [
    {"customer_id": "anncy-mutlaa"}, {"product_id": "mutlaa-balloon"},
    {"qty_milli": 500}, {"branch_id": "fake-branch"},
    {"date": TODAY+timedelta(days=1)}, {"date": TODAY-timedelta(days=1)},
])
def test_wrong_company_product_quantity_branch_or_date_is_atomic(db, overrides):
    invoice = sale()
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        returned(invoice, **overrides)
    assert error.value.status_code == 422 and db.data == before


def test_cancelled_invoice_cannot_be_returned(db):
    invoice = sale()
    l.execute("invoice.cancel:"+invoice["id"], d.Cancel(reason="Customer cancelled the order"),
              ACTOR, "cancel-before-return", l.cancellation(invoice["id"]))
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as cancelled:
        returned(invoice)
    assert cancelled.value.status_code == 409 and db.data == before
    assert s.company_invoices("anncy-trolley", TODAY, TODAY)["items"] == []
    assert summary()["invoiced_fils"] == summary()["balance_fils"] == 0


def test_return_retry_preserves_original_result_and_legacy_hash_without_new_fields(db):
    invoice = sale()
    body = d.Return(invoice_id=invoice["id"], product_id="trolley-baby-rose", qty_milli=1000,
                    condition="good", reason="An idempotent company return")
    result = l.execute("return.create", body, ACTOR, "retry-company-return", l.returned)
    original = body.model_dump(mode="json", exclude={"customer_id", "date"})
    assert db.data["operations/"+result["id"]]["request_hash"] == l.key(json.dumps(original, sort_keys=True, separators=(",", ":")))
    before = deepcopy(db.data)
    assert l.execute("return.create", d.Return(**original), ACTOR, "retry-company-return", l.returned) == result
    assert db.data == before


def test_backdated_return_appears_on_its_business_date_even_when_recorded_later(db):
    invoice = sale()
    original_date = TODAY-timedelta(days=3)
    db.data["invoices/"+invoice["id"]]["created_at"] -= timedelta(days=3)
    return_date = TODAY-timedelta(days=2)
    result = returned(invoice, date=return_date)
    statement = s.statement("anncy-trolley", return_date, return_date)
    assert statement["opening_balance_fils"] == 18525
    assert statement["closing_balance_fils"] == 12350
    assert [row["kind"] for row in statement["rows"]] == ["return"]
    assert summary(day=original_date)["balance_fils"] == 18525
    assert summary(day=return_date)["returned_fils"] == 6175
    history = s.company_returns("anncy-trolley", return_date, return_date)
    assert history["items"][0]["id"] == result["id"]
    assert history["items"][0]["date"] == return_date.isoformat()


def test_advance_receipt_before_first_sale_creates_only_its_company_account(db):
    payment(10000)
    assert summary()["credit_fils"] == 10000
    assert db.data["customers/anncy-trolley"]["prefix"] == "TRL"
    assert summary("anncy-mutlaa")["balance_fils"] == 0
    sale()
    assert summary()["outstanding_fils"] == 8525
    assert_no_stock(db)


def test_company_picker_history_pagination_and_cross_company_cursor_are_safe(db):
    invoices = [sale(key=f"paged-company-sale-{n}") for n in range(3)]
    sale(customer="anncy-mutlaa", product="mutlaa-balloon", key="other-company-sale")
    first = s.company_invoices("anncy-trolley", TODAY, TODAY, limit=2)
    assert len(first["items"]) == 2 and first["next_cursor"]
    second = s.company_invoices("anncy-trolley", TODAY, TODAY, limit=2, after=first["next_cursor"])
    assert len(second["items"]) == 1 and second["next_cursor"] is None
    assert {row["id"] for row in first["items"]+second["items"]} == {row["id"] for row in invoices}
    with pytest.raises(HTTPException):
        s.company_invoices("anncy-mutlaa", TODAY, TODAY, after=first["next_cursor"])
    for n, invoice in enumerate(invoices):
        returned(invoice, key=f"paged-company-return-{n}")
    first_returns = s.company_returns("anncy-trolley", TODAY, TODAY, limit=2)
    next_returns = s.company_returns("anncy-trolley", TODAY, TODAY, limit=2, after=first_returns["next_cursor"])
    assert len(first_returns["items"]+next_returns["items"]) == 3
    assert all(row["settlement"] == "account_credit" and row["name_en"] == "Baby Rose Bouquet"
               for row in first_returns["items"]+next_returns["items"])
    assert s.company_returns("anncy-mutlaa", TODAY, TODAY)["items"] == []


def test_authenticated_company_endpoints_and_return_api_need_no_stock(db):
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            totals = client.get("/reports/company-accounts", params={"as_of": TODAY.isoformat()})
            assert totals.status_code == 200 and len(totals.json()["companies"]) == 3
            params = {"customer_id": "anncy-trolley", "start": TODAY.isoformat(), "end": TODAY.isoformat()}
            empty = client.get("/reports/statement", params=params)
            assert empty.status_code == 200 and empty.json()["closing_balance_fils"] == 0
            invoice = sale()
            response = client.post("/returns", headers={"Idempotency-Key": "current-return-api"}, json={
                "invoice_id": invoice["id"], "customer_id": "anncy-trolley", "product_id": "trolley-baby-rose",
                "qty_milli": 1000, "condition": "damaged", "reason": "Returned damaged bouquet", "date": TODAY.isoformat()})
            assert response.status_code == 201, response.text
            assert response.json()["settlement"] == "account_credit"
            assert client.get("/company-invoices", params=params).json()["items"][0]["state"]["returned"]
            history = client.get("/company-returns", params=params)
            assert history.status_code == 200 and len(history.json()["items"]) == 1
            exported = client.get("/exports/statement.xlsx", params=params)
            assert exported.status_code == 200 and exported.content[:2] == b"PK"
        assert_no_stock(db)
    finally:
        app.dependency_overrides.clear()


def test_current_company_excel_has_eight_columns_and_exact_running_balances(db):
    invoice = sale()
    payment(5000)
    returned(invoice)
    data = s.statement("anncy-trolley", TODAY, TODAY)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(BytesIO(s.statement_workbook(data).getvalue())) as archive:
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(archive.read(name))
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        assert len(sheet.findall("s:cols/s:col", ns)) == 8
        headers = [cell.find("s:is/s:t", ns).text for cell in sheet.findall('.//s:row[@r="7"]/s:c', ns)]
        assert headers == ["Date", "P.O. Number", "Invoice Number", "Goods Return Number", "Payment Number", "Debit", "Credit", "Balance"]
        assert sheet.find('s:dimension', ns).attrib["ref"] == "A1:H17"
        assert sheet.find('.//s:c[@r="F10"]/s:v', ns).text == "18.525"
        assert sheet.find('.//s:c[@r="G11"]/s:v', ns).text == "5.000"
        assert sheet.find('.//s:c[@r="G12"]/s:v', ns).text == "6.175"
        assert sheet.find('.//s:c[@r="H12"]/s:f', ns).text == "H11+F12-G12"
        assert Decimal(sheet.find('.//s:c[@r="H12"]/s:v', ns).text) == Decimal("7.350")
        assert sheet.find('.//s:c[@r="H14"]/s:v', ns).text == "7.350"
        assert workbook.find('.//s:definedName[@name="_xlnm.Print_Area"]', ns).text == "'Statement of account'!$A$1:$H$17"
        assert {merge.attrib["ref"] for merge in sheet.findall("s:mergeCells/s:mergeCell", ns)} >= {
            "A1:H1", "C4:E4", "F4:G4", "B9:G9", "A13:E13", "A14:G14"}
        styles = archive.read("xl/styles.xml").decode()
        assert "#,##0.000" in styles and "FF173D32" in styles
        assert sheet.find("s:pageSetup", ns).attrib["orientation"] == "landscape"
