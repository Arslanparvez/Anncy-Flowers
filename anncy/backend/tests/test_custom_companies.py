"""Company catalogue creation and its real sale/account consumers, in memory only."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d, pos_catalogue
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger, statements
from app.services.company_catalogue import CompanyCreate, create_company


ACTOR = {"id": "custom-company-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, ledger, statements, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "atomic", atomic)
    return database


def body(**overrides):
    return CompanyCreate(**{"name_en": "New Flower Company", "products": [
        {"name_en": "Rose bouquet", "barcode": "NEW-001", "sale_price_fils": 6125},
        {"name_en": "Gift card", "sale_price_fils": 0}], **overrides})


def create(payload=None, key="custom-company-create"):
    return ledger.execute("pos.company.create", payload or body(), ACTOR, key, create_company)


def test_created_company_persists_products_prefix_and_clean_configuration(db):
    company = create()
    configured = pos_catalogue.configuration(db)
    assert len(configured["customers"]) == 4
    assert configured["customers"][:3] == pos_catalogue.CUSTOMERS
    row = configured["customers"][3]
    assert row["id"] == company["id"] and row["prefix"] == "NFC"
    assert [product["sale_price_fils"] for product in row["products"]] == [6125, 0]
    assert row["discount_bps"] == 0
    assert len({product["id"] for product in row["products"]}) == 2
    row["products"][0]["sale_price_fils"] = 1
    assert pos_catalogue.customer(company["id"], db)["products"][0]["sale_price_fils"] == 6125
    assert db.data['invoice_prefixes/NFC']['customer_id'] == company['id']
    assert len(list(db.collection('audit_logs').stream())) == 1
    assert not any(path.startswith(('inventory_', 'warehouses/', 'branches/')) for path in db.data)


def test_retry_is_exactly_once_and_name_cannot_be_duplicated(db):
    company = create()
    before = deepcopy(db.data)
    assert create() == company
    assert db.data == before
    with pytest.raises(HTTPException) as error:
        create(body(name_en='  NEW   flower company  '), 'another-company-name')
    assert error.value.status_code == 409
    assert db.data == before
    with pytest.raises(HTTPException) as error:
        create(body(name_en='Different Company'), 'custom-company-create')
    assert error.value.status_code == 409


@pytest.mark.parametrize('name,prefix', [('TROLLEY', None), ('Different Company', 'TRL'),
    ('Different Company', 'MLT'), ('Different Company', 'SAA'), ('Different Company', 'POS')])
def test_built_in_names_and_prefixes_stay_reserved(db, name, prefix):
    with pytest.raises(HTTPException) as error:
        create(body(name_en=name, prefix=prefix))
    assert error.value.status_code == 409
    assert not db.data


def test_generated_prefix_skips_built_in_and_custom_reservations(db):
    first = create(body(name_en='Trolley Retail Limited'), 'prefix-built-in-collision')
    second = create(body(name_en='Tulip Rose Limited'), 'prefix-new-company-collision')
    assert first['prefix'] == 'TRL2'
    assert second['prefix'] == 'TRL3'


def test_concurrent_duplicate_creation_has_one_company(db):
    def attempt(index):
        try:
            return create(key=f'concurrent-company-{index}')
        except HTTPException as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(6)))
    assert len([result for result in results if isinstance(result, dict)]) == 1
    assert results.count(409) == 5
    assert len(pos_catalogue.all_customers(db)) == 4


@pytest.mark.parametrize('overrides', [
    {'name_en': ' '}, {'products': []}, {'prefix': 'bad-prefix'},
    {'products': [{'name_en': 'Rose', 'sale_price_fils': -1}]},
    {'products': [{'name_en': 'Rose', 'sale_price_fils': 1.5}]},
    {'products': [{'name_en': 'Rose', 'sale_price_fils': True}]},
    {'products': [{'name_en': 'Rose', 'sale_price_fils': 1000}, {'name_en': ' ROSE ', 'sale_price_fils': 2000}]},
    {'products': [{'name_en': 'Rose', 'barcode': 'SAME', 'sale_price_fils': 1000}, {'name_en': 'Lily', 'barcode': 'SAME', 'sale_price_fils': 2000}]},
])
def test_invalid_catalogues_are_rejected_before_transaction(overrides):
    with pytest.raises(ValidationError):
        body(**overrides)


def test_custom_company_prices_and_outstanding_reconcile_without_stock(db):
    company = create()
    product = company['products'][0]
    sale_body = d.Sale(customer_id=company['id'], payment_method='on_account',
        items=[d.SaleItem(product_id=product['id'], qty_milli=2000, expected_price_fils=6125)],
        expected_total_fils=12250)
    invoice = ledger.execute('invoice.create', sale_body, ACTOR, 'custom-company-sale', ledger.sale)
    assert invoice['number'] == 'NFC#01'
    source = db.data[f'invoices/{invoice["id"]}']
    assert source['total_fils'] == 12250 and source['customer_name_en'] == company['name_en']
    assert source['inventory_tracked'] is False
    report = statements.statement(company['id'], TODAY, TODAY)
    assert report['closing_balance_fils'] == 12250
    overview = statements.company_accounts(TODAY)
    account = next(row for row in overview['companies'] if row['customer']['id'] == company['id'])
    assert account['outstanding_fils'] == 12250
    wrong = d.Sale(customer_id='anncy-trolley', payment_method='cash',
        items=[d.SaleItem(product_id=product['id'], qty_milli=1000)])
    with pytest.raises(HTTPException) as error:
        ledger.execute('invoice.create', wrong, ACTOR, 'wrong-company-product', ledger.sale)
    assert error.value.status_code == 422


def test_api_creates_company_and_validates_authentication(db, monkeypatch):
    from app.services import company_names
    monkeypatch.setattr(company_names, "translate_name", lambda name, target: "شركة الزهور الجديدة")
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            response = client.post('/pos/companies', json=body().model_dump(),
                headers={'Idempotency-Key': 'custom-company-api'})
            assert response.status_code == 201, response.text
            assert client.post('/pos/companies', json=body().model_dump(),
                headers={'Idempotency-Key': 'custom-company-api'}).json() == response.json()
            configuration = client.get('/pos/configuration').json()
            assert configuration['customers'][-1]['id'] == response.json()['id']
            assert client.post('/pos/companies', json=body().model_dump()).status_code == 422
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    with TestClient(app) as client:
        assert client.post('/pos/companies', json=body().model_dump(),
            headers={'Idempotency-Key': 'custom-company-no-auth'}).status_code in {401, 403}
