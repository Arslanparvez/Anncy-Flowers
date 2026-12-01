"""Company/product returns reconcile against original sales without a picker."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger as l, statements as s, return_allocation as allocation

ACTOR = {"id": "automatic-return-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()
CUSTOMER = "anncy-saad"
PRODUCT = "saad-liliyem"


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, l, s, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(l, "atomic", atomic)
    return database


def sale(db, key, qty=3000, days=2, method="on_account", **kwargs):
    result = l.execute("invoice.create", d.Sale(customer_id=CUSTOMER, payment_method=method,
        items=[d.SaleItem(product_id=PRODUCT, qty_milli=qty)], **kwargs), ACTOR, key, l.sale)
    db.data[f'invoices/{result["id"]}']["created_at"] = datetime.combine(TODAY - timedelta(days=days),
        datetime.min.time(), tzinfo=timezone.utc)
    return result


def returned(key="automatic-return-operation", **kwargs):
    body = d.CompanyReturn(**{"customer_id": CUSTOMER, "product_id": PRODUCT, "qty_milli": 1000,
        "date": TODAY, "condition": "good", "reason": "Company returned flowers", "invoice_reference": "INV-RETURN-001", **kwargs})
    return l.execute("company.return", body, ACTOR, key, l.company_return)


def overview():
    return next(row for row in s.company_accounts(TODAY)["companies"] if row["customer"]["id"] == CUSTOMER)


def test_returns_span_oldest_invoices_preserve_original_discount_and_audit(db):
    first = sale(db, "automatic-first-sale", discount_type="fixed", discount_fils=1000)
    second = sale(db, "automatic-second-sale", qty=2000, days=1)
    source = {ident: deepcopy(db.data[f'invoices/{ident}']) for ident in (first["id"], second["id"])}
    available = s.company_returnable_products(CUSTOMER, TODAY, ACTOR)
    product = available["items"][0]
    assert product["product_id"] == PRODUCT and product["remaining_milli"] == 5000
    assert [row["invoice_id"] for row in product["allocations"]] == [first["id"], second["id"]]
    result = returned(qty_milli=4000, expected_refund_fils=17000)
    assert result["refund_fils"] == 17000
    assert [(row["invoice_id"], row["qty_milli"], row["refund_fils"]) for row in result["allocations"]] == [
        (first["id"], 3000, 12500), (second["id"], 1000, 4500)]
    assert overview()["balance_fils"] == overview()["outstanding_fils"] == 4500
    assert overview()["returned_fils"] == 17000
    report = s.statement(CUSTOMER, TODAY - timedelta(days=5), TODAY)
    assert report["closing_balance_fils"] == 4500
    assert sum(row["credit_fils"] for row in report["rows"] if row["kind"] == "return") == 17000
    history = s.company_returns(CUSTOMER, TODAY, TODAY)
    assert len(history["items"]) == 2
    assert {row["number"] for row in history["items"]} == {result["number"]}
    for ident in source:
        assert db.data[f'invoices/{ident}'] == source[ident]
    assert db.data[f'company_returns/{result["id"]}']["allocations"] == result["allocations"]
    assert db.data[f'audit_logs/{result["id"]}']["action"] == "company.return"
    assert not any(path.startswith(("inventory_", "warehouses/", "branches/", "damaged_stock/")) for path in db.data)


def test_retry_deduplicates_all_allocations_and_changed_payload_rejected(db):
    sale(db, "automatic-retry-sale", qty=2000)
    first = returned()
    before = deepcopy(db.data)
    assert returned() == first and db.data == before
    with pytest.raises(HTTPException) as error:
        returned(qty_milli=2000)
    assert error.value.status_code == 409 and db.data == before


def test_entered_invoice_reference_is_saved_for_each_allocation_and_safe_to_retry(db):
    first_invoice = sale(db, "invoice-reference-first-sale", qty=1000)
    second_invoice = sale(db, "invoice-reference-second-sale", qty=1000, days=1)
    result = returned(qty_milli=2000, invoice_reference="  CUSTOMER-INV-123  ")
    assert result["invoice_reference"] == "CUSTOMER-INV-123"
    assert db.data[f'company_returns/{result["id"]}']["invoice_reference"] == "CUSTOMER-INV-123"
    records = s.company_returns(CUSTOMER, TODAY, TODAY)["items"]
    assert len(records) == 2
    assert {row["invoice_reference"] for row in records} == {"CUSTOMER-INV-123"}
    assert {row["invoice_number"] for row in records} == {first_invoice["number"], second_invoice["number"]}
    report = s.statement(CUSTOMER, TODAY - timedelta(days=3), TODAY)
    return_rows = [row for row in report["rows"] if row["kind"] == "return"]
    assert {row["return_number"] for row in return_rows} == {"CUSTOMER-INV-123"}
    assert sum(row["credit_fils"] for row in return_rows) == result["refund_fils"]
    with ZipFile(s.statement_workbook(report)) as workbook:
        sheet = workbook.read("xl/worksheets/sheet1.xml").decode()
    assert "CUSTOMER-INV-123" in sheet
    assert result["number"] not in sheet
    before = deepcopy(db.data)
    assert returned(qty_milli=2000, invoice_reference="CUSTOMER-INV-123") == result
    assert db.data == before
    with pytest.raises(HTTPException) as error:
        returned(qty_milli=2000, invoice_reference="OTHER-INVOICE")
    assert error.value.status_code == 409 and db.data == before


def test_invoice_reference_is_required_trimmed_and_length_limited():
    values = {"customer_id": CUSTOMER, "product_id": PRODUCT, "qty_milli": 1000,
              "date": TODAY, "condition": "good", "reason": "Returned flowers"}
    for invalid in ({}, {"invoice_reference": ""}, {"invoice_reference": "   "},
                    {"invoice_reference": None}, {"invoice_reference": "X" * 101}):
        with pytest.raises(ValidationError):
            d.CompanyReturn(**values, **invalid)
    assert d.CompanyReturn(**values, invoice_reference="  INV#R35  ").invoice_reference == "INV#R35"
    assert d.CompanyReturn(**values, invoice_reference="X" * 100).invoice_reference == "X" * 100


def test_historical_return_uses_sales_invoice_on_soa_without_rewriting_source(db):
    invoice = sale(db, "historical-invoice-reference-sale")
    result = returned()
    for allocation in result["allocations"]:
        db.data[f'returns/{allocation["return_id"]}'].pop("invoice_reference")
    before = deepcopy(db.data)
    report = s.statement(CUSTOMER, TODAY - timedelta(days=3), TODAY)
    rows = [row for row in report["rows"] if row["kind"] == "return"]
    assert rows[0]["return_number"] == invoice["number"]
    assert db.data == before
    assert db.data[f'company_returns/{result["id"]}']["number"] == result["number"]


def test_original_and_automatic_returns_share_remaining_and_cumulative_rounding(db):
    invoice = sale(db, "automatic-rounding-sale", discount_type="fixed", discount_fils=1)
    original = d.Return(invoice_id=invoice["id"], customer_id=CUSTOMER, product_id=PRODUCT,
        qty_milli=1000, condition="good", date=TODAY, reason="Initial invoice-linked return")
    first = l.execute("return.create", original, ACTOR, "automatic-original-return", l.returned)
    assert first["refund_fils"] == 4500
    assert s.company_returnable_products(CUSTOMER, TODAY, ACTOR)["items"][0]["remaining_milli"] == 2000
    second = returned(key="automatic-rounding-return-two")
    third = returned(key="automatic-rounding-return-three", condition="damaged")
    assert first["refund_fils"] + second["refund_fils"] + third["refund_fils"] == 13499
    assert overview()["balance_fils"] == 0
    assert not s.company_returnable_products(CUSTOMER, TODAY, ACTOR)["items"]
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        returned(key="automatic-overreturn")
    assert error.value.status_code == 409 and db.data == before


def test_paid_sales_return_company_credit_without_cash_payout(db):
    sale(db, "automatic-paid-sale", method="cash")
    result = returned()
    assert result["settlement"] == "account_credit" and result["balance_fils"] == -4500
    assert overview()["credit_fils"] == 4500 and overview()["refunded_fils"] == 0


@pytest.mark.parametrize("mutation", ["cancelled", "draft", "legacy", "inventory", "wrong-channel", "future-sale"])
def test_ineligible_sales_never_credit_company(db, mutation):
    invoice = sale(db, "automatic-ineligible-sale")
    record = db.data[f'invoices/{invoice["id"]}']
    if mutation == "cancelled": db.data[f'invoice_state/{invoice["id"]}']["cancelled"] = True
    if mutation == "draft": record["status"] = "draft"
    if mutation == "legacy": record["schema_version"] = 1
    if mutation == "inventory": record["inventory_tracked"] = True
    if mutation == "wrong-channel": record["channel_id"] = "other-channel"
    if mutation == "future-sale": record["created_at"] = datetime.now(timezone.utc) + timedelta(days=1)
    before = deepcopy(db.data)
    assert not s.company_returnable_products(CUSTOMER, TODAY, ACTOR)["items"]
    with pytest.raises(HTTPException) as error:
        returned()
    assert error.value.status_code == 409 and db.data == before


def test_backdated_returns_only_match_sales_on_or_before_return_date(db):
    older = sale(db, "automatic-backdate-older", days=5)
    sale(db, "automatic-backdate-newer", days=1)
    on_date = TODAY - timedelta(days=3)
    available = s.company_returnable_products(CUSTOMER, on_date, ACTOR)
    assert available["items"][0]["remaining_milli"] == 3000
    result = returned(date=on_date)
    assert result["allocations"][0]["invoice_id"] == older["id"]
    report = s.statement(CUSTOMER, on_date, on_date)
    assert report["total_credit_fils"] == 4500


def test_stale_preview_unknown_product_future_date_and_no_access_are_rejected(db, monkeypatch):
    sale(db, "automatic-invalid-sale")
    before = deepcopy(db.data)
    for kwargs, status in (({"expected_refund_fils": 1}, 409), ({"product_id": "other-product"}, 409),
                           ({"customer_id": "unknown-customer"}, 404), ({"date": TODAY + timedelta(days=1)}, 422)):
        with pytest.raises(HTTPException) as error:
            returned(**kwargs)
        assert error.value.status_code == status and db.data == before
    monkeypatch.setattr(allocation, "can_use", lambda *args: False)
    assert not s.company_returnable_products(CUSTOMER, TODAY, ACTOR)["items"]
    with pytest.raises(HTTPException) as error:
        returned()
    assert error.value.status_code == 409 and db.data == before


def test_fractional_quantities_are_not_accepted():
    with pytest.raises(ValidationError):
        d.CompanyReturn(customer_id=CUSTOMER, product_id=PRODUCT, qty_milli=1500,
                        date=TODAY, condition="good", reason="Invalid fractional return", invoice_reference="INV-FRACTIONAL")


def test_api_auth_validation_preview_and_return(db):
    sale(db, "automatic-api-sale")
    try:
        with TestClient(app) as client:
            path = f'/company-returnable-products?customer_id={CUSTOMER}&date={TODAY}'
            assert client.get(path).status_code == 401
            app.dependency_overrides[core.current_user] = lambda: ACTOR
            assert client.get(path).json()["items"][0]["remaining_milli"] == 3000
            body = {"customer_id": CUSTOMER, "product_id": PRODUCT, "qty_milli": 1000,
                    "condition": "good", "date": TODAY.isoformat(), "reason": "API company return", "expected_refund_fils": 4500,
                    "invoice_reference": "INV#R35"}
            assert client.post('/company-returns', json=body).status_code == 422
            headers = {"Idempotency-Key": "automatic-api-return"}
            before = deepcopy(db.data)
            for invalid in (None, "", "   "):
                invalid_body = {**body, "invoice_reference": invalid}
                if invalid is None:
                    invalid_body.pop("invoice_reference")
                assert client.post('/company-returns', json=invalid_body, headers=headers).status_code == 422
                assert db.data == before
            response = client.post('/company-returns', json=body, headers=headers)
            assert response.status_code == 201, response.text
            assert response.json()["refund_fils"] == 4500
            assert client.post('/company-returns', json=body, headers=headers).json() == response.json()
            report = client.get('/reports/statement', params={"customer_id": CUSTOMER, "start": TODAY, "end": TODAY}).json()
            assert {row["return_number"] for row in report["rows"] if row["kind"] == "return"} == {"INV#R35"}
    finally:
        app.dependency_overrides.clear()


def test_new_company_catalogue_products_return_and_reconcile(db):
    from app.services.company_catalogue import CompanyCreate, create_company
    body = CompanyCreate(name_en="Returnable Company", products=[{"name_en": "New bouquet", "sale_price_fils": 7123}])
    company = l.execute("pos.company.create", body, ACTOR, "automatic-custom-company", create_company)
    product = company["products"][0]
    invoice = l.execute("invoice.create", d.Sale(customer_id=company["id"], payment_method="on_account",
        items=[d.SaleItem(product_id=product["id"], qty_milli=2000)]), ACTOR, "automatic-custom-company-sale", l.sale)
    available = s.company_returnable_products(company["id"], TODAY, ACTOR)
    assert available["items"][0]["name_en"] == "New bouquet"
    assert available["items"][0]["remaining_milli"] == 2000
    result = returned(customer_id=company["id"], product_id=product["id"], expected_refund_fils=7123)
    assert result["allocations"][0]["invoice_id"] == invoice["id"]
    assert result["refund_fils"] == result["balance_fils"] == 7123
    report = s.statement(company["id"], TODAY, TODAY)
    assert report["closing_balance_fils"] == 7123
    assert len(s.company_returns(company["id"], TODAY, TODAY)["items"]) == 1
