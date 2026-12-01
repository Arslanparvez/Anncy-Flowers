from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from app import core
from app.demo_store import MemoryDB, atomic
from app.fixtures import seed
from app.main import app
from app.routers import products
from app.services import ledger

ACTOR = {"id": "opening-product-test", "role": "employee", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    seed(database)
    for module in (core, products, ledger):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "atomic", atomic)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    yield database
    app.dependency_overrides.clear()


def payload(**overrides):
    body = {
        "name_en": "Opening stock test rose", "name_ar": "", "barcode": "000987654321",
        "kind": "finished", "unit": "stem", "price_fils": 2500, "cost_fils": 1250,
        "channel_id": "store", "branch_ids": ["store-demo"],
        "opening_stock": {"warehouse_id": "main", "qty_milli": 5000, "unit_cost_fils": 1200,
                          "reason": "Verified fictional opening count"},
    }
    body.update(overrides)
    return body


def post(client, body, key="product-opening-request"):
    return client.post("/products", json=body, headers={"Idempotency-Key": key})


def test_one_save_creates_product_barcode_balance_and_audited_source(db):
    with TestClient(app) as client:
        response = post(client, payload())
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["opening_stock"] == {"warehouse_id": "main", "qty_milli": 5000, "value_fils": 6000}
    product_id = result["id"]
    product = db.data["products/"+product_id]
    assert product["price_fils"] == 2500 and product["cost_fils"] == 1250
    assert product["unit"] == "stem" and "opening_stock" not in product
    assert product["schema_version"] == 2 and product["actor_uid"] == ACTOR["id"]
    assert db.data["product_barcodes/000987654321"] == {"product_id": product_id}
    balance = db.data["inventory_balances/"+ledger.key("main", product_id)]
    assert balance["qty_milli"] == 5000 and balance["value_fils"] == 6000
    source = db.data["adjustments/"+product_id]
    assert source["product_id"] == product_id and source["delta_milli"] == 5000
    assert source["unit_cost_fils"] == 1200 and source["cost_fils"] == 6000
    assert source["reason"] == "Verified fictional opening count" and source["actor_uid"] == ACTOR["id"]
    move = next(row for path, row in db.data.items() if path.startswith("inventory_moves/") and row["product_id"] == product_id)
    assert move["source_id"] == product_id and move["value_delta_fils"] == 6000
    assert db.data["audit_logs/"+product_id]["action"] == "product.create_with_opening_stock"


def test_retry_reuses_product_and_stock_and_rejects_changed_payload(db):
    with TestClient(app) as client:
        first = post(client, payload())
        assert first.status_code == 201
        before = deepcopy(db.data)
        assert post(client, payload()).json() == first.json()
        assert db.data == before
        changed = payload()
        changed["opening_stock"]["qty_milli"] = 6000
        rejected = post(client, changed)
        assert rejected.status_code == 409
        assert db.data == before


@pytest.mark.parametrize("indexed", [True, False])
def test_duplicate_barcode_including_legacy_products_rolls_back_everything(db, indexed):
    barcode = db.data["products/joori-bouquet"]["barcode"]
    if indexed:
        db.collection("product_barcodes").document(barcode).set({"product_id": "joori-bouquet"})
    before = deepcopy(db.data)
    with TestClient(app) as client:
        response = post(client, payload(barcode=barcode))
    assert response.status_code == 409 and response.json()["detail"] == "Barcode already exists"
    assert db.data == before


@pytest.mark.parametrize("warehouse, expected", [("missing", 404), ("inactive", 409)])
def test_invalid_warehouse_does_not_create_product_or_opening_movement(db, warehouse, expected):
    if warehouse == "inactive":
        db.collection("warehouses").document(warehouse).set({"name_en": "Inactive", "active": False})
    body = payload()
    body["opening_stock"]["warehouse_id"] = warehouse
    before = deepcopy(db.data)
    with TestClient(app) as client:
        response = post(client, body)
    assert response.status_code == expected
    assert db.data == before


@pytest.mark.parametrize("channel, branches, expected", [
    (None, ["store-demo"], 422),
    ("missing", [], 404),
    ("store", ["store-demo", "store-demo"], 422),
    ("store", ["trolley-demo"], 422),
    ("store", ["missing"], 422),
])
def test_channel_and_branch_assignments_are_validated_inside_atomic_creation(db, channel, branches, expected):
    before = deepcopy(db.data)
    with TestClient(app) as client:
        response = post(client, payload(channel_id=channel, branch_ids=branches))
    assert response.status_code == expected
    assert db.data == before


def test_inactive_channel_branch_and_incomplete_image_are_rejected_without_partial_save(db):
    with TestClient(app) as client:
        db.data["channels/store"]["active"] = False
        before = deepcopy(db.data)
        assert post(client, payload()).status_code == 409
        assert db.data == before
        db.data["channels/store"]["active"] = True
        db.data["branches/store-demo"]["active"] = False
        before = deepcopy(db.data)
        assert post(client, payload()).status_code == 422
        assert db.data == before
        db.data["branches/store-demo"]["active"] = True
        db.collection("file_metadata").document("pending-image").set({"status": "pending", "purpose": "product_image"})
        before = deepcopy(db.data)
        assert post(client, payload(image_file_id="pending-image")).status_code == 422
        assert db.data == before


def test_completed_image_and_legacy_decimal_prices_work_with_opening_stock(db):
    db.collection("file_metadata").document("ready-image").set({"status": "ready", "purpose": "product_image"})
    body = payload(image_file_id="ready-image")
    body.pop("price_fils")
    body.pop("cost_fils")
    body.update(price="2.500", cost="1.250")
    with TestClient(app) as client:
        response = post(client, body)
    assert response.status_code == 201
    product = db.data["products/"+response.json()["id"]]
    assert product["price_fils"] == 2500 and product["cost_fils"] == 1250
    assert "price" not in product and "cost" not in product and "opening_stock" not in product


@pytest.mark.parametrize("key", [None, "short", "x"*121])
def test_opening_stock_requires_a_valid_idempotency_key(db, key):
    before = deepcopy(db.data)
    with TestClient(app) as client:
        response = client.post("/products", json=payload(), headers={"Idempotency-Key": key} if key else {})
    assert response.status_code == 422 and db.data == before


def test_product_without_opening_stock_preserves_old_client_response_and_storage(db):
    body = payload()
    body.pop("opening_stock")
    with TestClient(app) as client:
        response = client.post("/products", json=body)
    assert response.status_code == 201 and set(response.json()) == {"id"}
    product = db.data["products/"+response.json()["id"]]
    assert "opening_stock" not in product
    assert not any(path.startswith("inventory_balances/") or path.startswith("adjustments/") for path in db.data)


def test_product_patch_does_not_accept_or_repeat_opening_stock(db):
    with TestClient(app) as client:
        created = post(client, payload()).json()
        before = deepcopy(db.data)
        response = client.patch("/products/"+created["id"], json={"opening_stock": payload()["opening_stock"]})
    assert response.status_code == 422 and db.data == before


def test_fractional_opening_quantity_uses_exact_historical_book_value(db):
    body = payload(kind="raw", channel_id=None, branch_ids=[])
    body["opening_stock"].update(qty_milli=1500, unit_cost_fils=333)
    with TestClient(app) as client:
        response = post(client, body)
    assert response.status_code == 201
    assert response.json()["opening_stock"]["value_fils"] == 500
