"""Company price edits, isolated catalogues, immutable invoices and safe retries."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import core, domain as d, pos_catalogue
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.services import ledger
from app.services.company_catalogue import CompanyCreate, CompanyPrices, create_company, update_prices

ACTOR = {"id": "company-price-test", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, ledger):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "atomic", atomic)
    return database


def prices(product_id="trolley-baby-rose", old=6175, new=7250):
    return CompanyPrices(products=[{"product_id": product_id, "expected_price_fils": old, "sale_price_fils": new}])


def save(body=None, ident="anncy-trolley", key="company-price-save"):
    return ledger.execute(f"pos.company.prices:{ident}", body or prices(), ACTOR, key, update_prices(ident))


def issue(price, key):
    return ledger.execute("invoice.create", d.Sale(customer_id="anncy-trolley", payment_method="on_account",
        items=[d.SaleItem(product_id="trolley-baby-rose", qty_milli=1000, expected_price_fils=price)]),
        ACTOR, key, ledger.sale)


def test_original_company_prices_persist_without_duplicates_or_cross_company_changes(db):
    originals = deepcopy(pos_catalogue.CUSTOMERS)
    result = save()
    assert result["id"] == "anncy-trolley"
    configuration = pos_catalogue.configuration(db)["customers"]
    assert [row["id"] for row in configuration] == [row["id"] for row in originals]
    assert configuration[0]["products"][1]["sale_price_fils"] == 7250
    assert configuration[0]["products"][0] == originals[0]["products"][0]
    assert configuration[1:] == originals[1:]
    assert pos_catalogue.CUSTOMERS == originals
    assert pos_catalogue.customer("anncy-trolley", db)["products"][1]["sale_price_fils"] == 7250
    result["products"][1]["sale_price_fils"] = 1
    assert pos_catalogue.customer("anncy-trolley", db)["products"][1]["sale_price_fils"] == 7250
    assert not any(path.startswith(("inventory_", "warehouses/", "branches/")) for path in db.data)


def test_added_company_can_change_multiple_prices_and_keep_its_details(db):
    company = ledger.execute("pos.company.create", CompanyCreate(name_en="New Price Company", products=[
        {"name_en": "Rose", "sale_price_fils": 2345}, {"name_en": "Lily", "sale_price_fils": 3500}]),
        ACTOR, "price-company-create", create_company)
    source_before = deepcopy(db.data[f'pos_company_catalogues/{company["id"]}'])
    body = CompanyPrices(products=[
        {"product_id": company["products"][0]["id"], "expected_price_fils": 2345, "sale_price_fils": 0},
        {"product_id": company["products"][1]["id"], "expected_price_fils": 3500, "sale_price_fils": 1_000_000_000},
    ])
    result = save(body, ident=company["id"])
    stored = db.data[f'pos_company_catalogues/{company["id"]}']
    assert [product["sale_price_fils"] for product in result["products"]] == [0, 1_000_000_000]
    assert stored["prefix"] == company["prefix"]
    assert stored["created_at"] == source_before["created_at"]
    assert stored["updated_by"] == ACTOR["id"]
    assert len(pos_catalogue.all_customers(db)) == 4


def test_edit_keeps_old_invoices_and_returns_at_original_price_and_sales_use_new_price(db):
    original = issue(6175, "old-price-invoice")
    snapshot = deepcopy(db.data[f'invoices/{original["id"]}'])
    rename = {"expected_name_en": snapshot["lines"][0]["name_en"], "expected_name_ar": snapshot["lines"][0]["name_ar"],
              "name_en": "Baby Rose Gift Bouquet", "name_ar": "باقة بيبي روز للهدايا"}
    saved = save(CompanyPrices(products=[{**prices().products[0].model_dump(), "names": rename}]))
    product = saved["products"][1]
    assert product["name_en"] == rename["name_en"] and product["barcode"] == snapshot["lines"][0]["barcode"]
    before_rejected = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        issue(6175, "stale-price-invoice")
    assert error.value.status_code == 409
    assert db.data == before_rejected
    updated = issue(7250, "new-price-invoice")
    assert updated["total_fils"] == 7250 and updated["number"] == "TRL#02"
    line = db.data[f'invoices/{updated["id"]}']["lines"][0]
    assert (line["name_en"], line["name_ar"]) == (rename["name_en"], rename["name_ar"])
    assert db.data[f'invoices/{original["id"]}'] == snapshot
    returned = ledger.execute("return.create", d.Return(invoice_id=original["id"], reason="Original sale price return",
        product_id="trolley-baby-rose", qty_milli=1000, condition="good"), ACTOR, "old-price-return", ledger.returned)
    assert db.data[f'returns/{returned["id"]}']["refund_fils"] == 6175


def test_retry_after_a_later_edit_does_not_reapply_old_prices_and_logs_one_change(db):
    first = save()
    changes = list(db.collection("pos_company_price_changes").stream())
    assert len(changes) == 1
    assert changes[0].to_dict()["products"] == [{"product_id": "trolley-baby-rose", "name_en": "Baby Rose Bouquet",
        "previous_price_fils": 6175, "sale_price_fils": 7250}]
    payload = {"products": [{"product_id": "trolley-baby-rose", "expected_price_fils": 6175, "sale_price_fils": 7250}]}
    op_id = ledger.key(ACTOR["id"], "pos.company.prices:anncy-trolley", "company-price-save")
    assert db.data[f"operations/{op_id}"]["request_hash"] == ledger.key(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    save(prices(old=7250, new=8000), key="company-price-later")
    before = deepcopy(db.data)
    assert save() == first
    assert db.data == before
    assert pos_catalogue.customer("anncy-trolley", db)["products"][1]["sale_price_fils"] == 8000
    with pytest.raises(HTTPException) as error:
        save(prices(new=9000))
    assert error.value.status_code == 409
    assert db.data == before


@pytest.mark.parametrize("second", [
    {"product_id": "mutlaa-balloon", "expected_price_fils": 900, "sale_price_fils": 1000},
    {"product_id": "missing-product", "expected_price_fils": 0, "sale_price_fils": 1000},
    {"product_id": "trolley-rose-1", "expected_price_fils": 1000, "sale_price_fils": 2000},
])
def test_invalid_or_stale_batch_is_rejected_without_partial_changes(db, second):
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        save(CompanyPrices(products=[prices().products[0].model_dump(), second]))
    assert error.value.status_code in {409, 422}
    assert db.data == before


def test_missing_and_inactive_companies_are_rejected(db):
    with pytest.raises(HTTPException) as error:
        save(ident="missing-company")
    assert error.value.status_code == 404
    save()
    db.collection("pos_company_catalogues").document("anncy-trolley").update({"active": False})
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        save(prices(old=7250), key="inactive-company-price")
    assert error.value.status_code == 404
    assert db.data == before


@pytest.mark.parametrize("value", [-1, 1.5, True, "1000", 1_000_000_001])
@pytest.mark.parametrize("field", ["expected_price_fils", "sale_price_fils"])
def test_prices_require_bounded_integer_fils(value, field):
    product = prices().products[0].model_dump()
    product[field] = value
    with pytest.raises(ValidationError):
        CompanyPrices(products=[product])


def test_empty_and_duplicate_price_changes_are_rejected():
    for products in ([], [prices().products[0], prices().products[0]]):
        with pytest.raises(ValidationError):
            CompanyPrices(products=products)


def test_concurrent_stale_edits_allow_only_one_price_update(db):
    def attempt(index):
        try:
            return save(prices(new=7000 + index), key=f"concurrent-price-{index}")
        except HTTPException as error:
            return error.status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, range(6)))
    assert len([result for result in results if isinstance(result, dict)]) == 1
    assert results.count(409) == 5
    assert len(list(db.collection("pos_company_price_changes").stream())) == 1


def test_authenticated_price_api_renames_a_product_without_changing_its_price(db):
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            path = "/pos/companies/anncy-trolley/prices"
            original = pos_catalogue.customer("anncy-trolley", db)["products"][1]
            change = prices(new=6175).products[0].model_dump()
            names = {"expected_name_en": original["name_en"], "expected_name_ar": original["name_ar"],
                     "name_en": "  Gift Bouquet  ", "name_ar": ""}
            payload = {"products": [{**change, "names": names}]}
            headers = {"Idempotency-Key": "company-prices-api"}
            assert client.post(path, json=payload, headers=headers).status_code == 403
            app.dependency_overrides[core.current_user] = lambda: {**ACTOR, "role": "accountant"}
            assert client.post(path, json=payload).status_code == 422
            duplicate = {"products": [{**change, "names": {**names, "name_en": "  bouquet  rose  "}}]}
            assert client.post(path, json=duplicate, headers=headers).status_code == 422
            response = client.post(path, json=payload, headers=headers)
            assert response.status_code == 200, response.text
            assert client.post(path, json=payload, headers=headers).json() == response.json()
            assert client.post(path, json=payload, headers={"Idempotency-Key": "stale-product-name"}).status_code == 409
            saved = client.get("/pos/configuration").json()["customers"][0]["products"][1]
            assert (saved["id"], saved["name_en"], saved["name_ar"], saved["sale_price_fils"]) == (original["id"], "Gift Bouquet", "", 6175)
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    with TestClient(app) as client:
        assert client.post(path, json=payload, headers=headers).status_code in {401, 403}


def test_catalogue_addition_and_deletion_work_from_an_empty_company(db):
    company = pos_catalogue.customer("anncy-saad", db)
    company["products"] = []
    db.collection(pos_catalogue.CATALOGUE_COLLECTION).document(company["id"]).set(company)
    path = f"/pos/companies/{company['id']}/prices"
    addition = {"name_en": "  Flower Basket  ", "name_ar": "سلة زهور", "barcode": "0007412", "sale_price_fils": 1750}
    app.dependency_overrides[core.current_user] = lambda: {**ACTOR, "role": "admin"}
    try:
        with TestClient(app) as client:
            headers = {"Idempotency-Key": "add-product-to-empty-catalogue"}
            response = client.post(path, json={"additions": [addition]}, headers=headers)
            assert response.status_code == 200, response.text
            item = response.json()["products"][0]
            assert (item["name_en"], item["name_ar"], item["barcode"], item["sale_price_fils"]) == (
                "Flower Basket", "سلة زهور", "0007412", 1750)
            assert client.post(path, json={"additions": [addition]}, headers=headers).json() == response.json()
            invoice = ledger.execute("invoice.create", d.Sale(customer_id=company["id"], payment_method="cash",
                items=[d.SaleItem(product_id=item["id"], qty_milli=1000)]), ACTOR, "sale-with-added-product", ledger.sale)
            invoice_path = f"invoices/{invoice['id']}"
            issued = deepcopy(db.data[invoice_path])

            delete = {"product_id": item["id"], "expected_name_en": item["name_en"], "expected_name_ar": item["name_ar"],
                      "expected_price_fils": item["sale_price_fils"]}
            headers = {"Idempotency-Key": "delete-existing-company-product"}
            stale = client.post(path, json={"deletions": [{**delete, "expected_price_fils": 42}]}, headers=headers)
            assert stale.status_code == 409
            deleted = client.post(path, json={"deletions": [delete]}, headers=headers)
            assert deleted.status_code == 200 and deleted.json()["products"] == []
            assert client.post(path, json={"deletions": [delete]}, headers=headers).json() == deleted.json()
            assert db.data[invoice_path] == issued
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    assert pos_catalogue.customer(company["id"], db)["products"] == []
    assert any(row.to_dict().get("removed_products") == [item] for row in db.collection("pos_company_price_changes").stream())
    with pytest.raises(HTTPException) as error:
        ledger.execute("invoice.create", d.Sale(customer_id=company["id"], payment_method="cash",
            items=[d.SaleItem(product_id=item["id"], qty_milli=1000)]), ACTOR, "sale-with-removed-product", ledger.sale)
    assert error.value.status_code == 422


def test_batch_product_changes_reject_duplicate_barcodes_without_removing_existing_products(db):
    original = pos_catalogue.customer("anncy-trolley", db)["products"]
    remove, keep = original[:2]
    delete = {"product_id": remove["id"], "expected_name_en": remove["name_en"], "expected_name_ar": remove["name_ar"],
              "expected_price_fils": remove["sale_price_fils"]}
    invalid = {"deletions": [delete], "additions": [{"name_en": "New Roses", "barcode": keep["barcode"], "sale_price_fils": 1500}]}
    with pytest.raises(HTTPException) as error:
        save(CompanyPrices(**invalid))
    assert error.value.status_code == 422
    assert pos_catalogue.customer("anncy-trolley", db)["products"] == original
    replacement = {**invalid["additions"][0], "name_en": remove["name_en"], "barcode": remove["barcode"]}
    updated = save(CompanyPrices(products=prices().products, deletions=[delete], additions=[replacement]))["products"]
    assert [item["id"] for item in updated[:-1]] == [item["id"] for item in original[1:]]
    assert updated[0]["sale_price_fils"] == 7250
    assert updated[-1]["id"] != remove["id"] and updated[-1]["barcode"] == remove["barcode"]
