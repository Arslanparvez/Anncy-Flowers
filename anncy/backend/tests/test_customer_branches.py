"""Customer-specific database branches, safe seeding and invoice name snapshots."""
from copy import deepcopy

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, pos_catalogue
from app.demo_store import MemoryDB, atomic
from app.main import app
from app.routers import operations
from app.services import ledger
from app.services.customer_branches import COLLECTION, customer_branches, seed_customer_branches

ACTOR = {"id": "customer-branches-test", "active": True, "access_mode": "mvp"}


@pytest.fixture
def db(monkeypatch):
    database = MemoryDB()
    for module in (core, ledger, operations):
        monkeypatch.setattr(module, "get_db", lambda: database)
    monkeypatch.setattr(ledger, "atomic", atomic)
    return database


@pytest.fixture
def client(db):
    seed_customer_branches(db, apply=True)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def test_seed_inserts_all_supplied_names_once_and_preserves_saved_edits(db):
    preview = seed_customer_branches(db)
    assert preview["missing"] == 25
    assert not db.data
    assert seed_customer_branches(db, apply=True)["created"] == 25
    for customer_id, expected in pos_catalogue.CUSTOMER_BRANCHES.items():
        assert customer_branches(customer_id, db) == [{**branch, "customer_id": customer_id} for branch in expected]
    trolley = db.collection(COLLECTION).document("trolley-fintas")
    trolley.update({"name_en": "Saved Fintas name", "active": False})
    before = deepcopy(db.data)
    assert seed_customer_branches(db, apply=True)["created"] == 0
    assert db.data == before


def test_seed_rejects_conflicting_ownership_without_partial_inserts(db):
    db.collection(COLLECTION).document("mutlaa-n8").set({"customer_id": "anncy-trolley"})
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        seed_customer_branches(db, apply=True)
    assert error.value.status_code == 409
    assert db.data == before


def test_api_filters_by_customer_and_reads_saved_changes_on_each_request(client, db):
    trolley = client.get("/pos/companies/anncy-trolley/branches")
    mutlaa = client.get("/pos/companies/anncy-mutlaa/branches")
    assert trolley.status_code == mutlaa.status_code == 200
    assert len(trolley.json()) == 20
    assert [row["name_en"] for row in mutlaa.json()] == ["N6", "N9", "N10", "N11", "N8"]
    assert {row["customer_id"] for row in trolley.json()} == {"anncy-trolley"}
    assert {row["customer_id"] for row in mutlaa.json()} == {"anncy-mutlaa"}
    assert not {row["id"] for row in trolley.json()} & {row["id"] for row in mutlaa.json()}
    db.collection(COLLECTION).document("trolley-fintas").update({"name_en": "Fintas updated", "name_ar": "الفنطاس الجديد"})
    db.collection(COLLECTION).document("trolley-adan").update({"active": False})
    db.collection(COLLECTION).document("trolley-hattin").delete()
    db.collection(COLLECTION).document("trolley-new").set({
        "customer_id": "anncy-trolley", "name_en": "New DB branch", "name_ar": "فرع جديد", "active": True})
    refreshed = client.get("/pos/companies/anncy-trolley/branches").json()
    assert len(refreshed) == 19
    assert next(row for row in refreshed if row["id"] == "trolley-fintas")["name_en"] == "Fintas updated"
    assert not {"trolley-adan", "trolley-hattin"} & {row["id"] for row in refreshed}
    assert refreshed[-1]["name_en"] == "New DB branch"
    assert client.get("/pos/companies/anncy-mutlaa/branches").json() == mutlaa.json()
    assert trolley.headers["cache-control"] == "no-store"


def test_mishref_and_trolley_customer_reference_appear_on_new_invoice(client, db):
    db.collection("customers").document("anncy-trolley").set({"prefix": "TRL", "invoice_header_reference": "102886"})
    headers = {"Idempotency-Key": "trolley-mishref-invoice"}
    trolley = client.post("/invoices", json={"customer_id": "anncy-trolley", "branch_id": "trolley-mishref",
        "payment_method": "cash", "items": [{"product_id": "trolley-rose-1", "qty_milli": 1000}]}, headers=headers)
    assert trolley.status_code == 201, trolley.text
    details = client.get(f'/invoices/{trolley.json()["id"]}').json()
    assert details["number"] == "TRL#01"
    assert details["branch_name_en"] == "Mishref" and details["branch_name_ar"] == "مشرف"
    assert details["invoice_header_reference"] == "102886"
    assert db.data["customers/anncy-trolley"]["invoice_header_reference"] == "102886"
    mutlaa = client.post("/invoices", json={"customer_id": "anncy-mutlaa", "branch_id": "mutlaa-n6",
        "payment_method": "cash", "items": [{"product_id": "mutlaa-balloon", "qty_milli": 1000}]},
        headers={"Idempotency-Key": "multaa-without-trolley-reference"})
    assert mutlaa.status_code == 201, mutlaa.text
    assert "invoice_header_reference" not in client.get(f'/invoices/{mutlaa.json()["id"]}').json()


def test_customers_without_branches_and_unknown_customers(client, db):
    assert client.get("/pos/companies/anncy-saad/branches").json() == []
    assert client.get("/pos/companies/unknown/branches").status_code == 404
    db.collection("pos_company_catalogues").document("custom-company").set({
        "name_en": "Custom", "products": [], "active": True})
    db.collection(COLLECTION).document("custom-branch").set({
        "customer_id": "custom-company", "name_en": "Saved branch", "name_ar": "فرع"})
    assert client.get("/pos/companies/custom-company/branches").json()[0]["id"] == "custom-branch"
    db.collection("pos_company_catalogues").document("custom-company").update({"active": False})
    assert client.get("/pos/companies/custom-company/branches").status_code == 404


def test_branch_endpoint_requires_authentication(db):
    with TestClient(app) as client:
        path = "/pos/companies/anncy-trolley/branches"
        headers = {"Idempotency-Key": "unauthenticated-branch-change"}
        assert client.get(path).status_code == 401
        assert client.post(path, json={"name_en": "New"}, headers=headers).status_code == 401
        assert client.post(f"{path}/trolley-fintas/edit", json={"name_en": "New", "expected_revision": 0},
                           headers=headers).status_code == 401


def test_company_branch_add_rename_and_delete_are_scoped_and_preserve_issued_invoices(client, db):
    trolley = "/pos/companies/anncy-trolley/branches"
    multaa = "/pos/companies/anncy-mutlaa/branches"
    name = {"name_en": "  New  Store  ", "name_ar": "فرع جديد"}
    headers = {"Idempotency-Key": "test-add-branch"}
    app.dependency_overrides[core.current_user] = lambda: {**ACTOR, "role": "employee"}
    added = client.post(trolley, json=name, headers=headers)
    assert added.status_code == 201, added.text
    branch = added.json()
    ident = branch["id"]
    assert branch["name_en"] == "New Store" and branch["revision"] == 0
    assert client.post(trolley, json=name, headers=headers).json() == branch
    assert client.post(trolley, json={"name_en": "new store"}, headers={"Idempotency-Key": "test-duplicate-branch"}).status_code == 409

    sale = {"customer_id": "anncy-trolley", "branch_id": ident, "payment_method": "cash",
            "items": [{"product_id": "trolley-rose-1", "qty_milli": 1000}]}
    issued = client.post("/invoices", json=sale, headers={"Idempotency-Key": "sale-before-branch-rename"})
    assert issued.status_code == 201, issued.text
    invoice_url = f"/invoices/{issued.json()['id']}"
    rename = {"name_en": "Renamed Store", "expected_revision": 0}
    assert client.post(f"{multaa}/{ident}/edit", json=rename, headers={"Idempotency-Key": "wrong-company-edit"}).status_code == 404
    renamed = client.post(f"{trolley}/{ident}/edit", json=rename, headers={"Idempotency-Key": "normal-branch-edit"})
    assert renamed.status_code == 200 and renamed.json()["revision"] == 1
    next_sale = client.post("/invoices", json=sale, headers={"Idempotency-Key": "sale-after-branch-rename"})
    assert next_sale.json()["branch_name"] == "Renamed Store"
    delete_url = f"{trolley}/{ident}/delete"
    request = {"expected_revision": 1}
    delete_key = {"Idempotency-Key": "normal-branch-delete"}
    assert client.post(delete_url, json=request, headers=delete_key).status_code == 403
    app.dependency_overrides[core.current_user] = lambda: {**ACTOR, "role": "accountant"}
    assert client.post(delete_url, json={"expected_revision": 0}, headers={"Idempotency-Key": "stale-branch-delete"}).status_code == 409
    assert client.post(delete_url, json=request, headers=delete_key).json() == {"id": ident}
    assert client.post(delete_url, json=request, headers=delete_key).json() == {"id": ident}
    assert ident not in {row["id"] for row in client.get(trolley).json()}
    assert db.data[f"{COLLECTION}/{ident}"]["active"] is False
    assert client.get(invoice_url).json()["branch_name_en"] == "New Store"
    assert client.post("/invoices", json=sale, headers={"Idempotency-Key": "sale-after-branch-delete"}).status_code == 409


@pytest.mark.parametrize("customer_id,branch_id,product_id", [
    ("anncy-trolley", "trolley-fintas", "trolley-rose-1"),
    ("anncy-mutlaa", "mutlaa-n10", "mutlaa-balloon"),
])
def test_invoice_keeps_selected_database_branch_names_after_branch_changes(client, db, customer_id, branch_id, product_id):
    branch_ref = db.collection(COLLECTION).document(branch_id)
    # A saved edit must win over the seed names both at selection and checkout.
    branch_ref.update({"name_en": "Saved branch name", "name_ar": "اسم الفرع المحفوظ"})
    body = {"customer_id": customer_id, "branch_id": branch_id, "payment_method": "cash",
            "items": [{"product_id": product_id, "qty_milli": 1000}]}
    headers = {"Idempotency-Key": "branch-invoice-test"}
    response = client.post("/invoices", json=body, headers=headers)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["branch_id"] == branch_id
    assert result["branch_name"] == "Saved branch name"
    branch_ref.update({"name_en": "Later name", "name_ar": "اسم لاحق", "active": False})
    invoice = client.get("/invoices/" + result["id"]).json()
    assert invoice["branch_id"] == branch_id
    assert invoice["branch_name_en"] == "Saved branch name"
    assert invoice["branch_name_ar"] == "اسم الفرع المحفوظ"
    assert invoice["inventory_tracked"] is False and invoice["warehouse_id"] is None
    assert client.post("/invoices", json=body, headers=headers).json() == result
    assert len(list(db.collection("invoices").stream())) == 1


@pytest.mark.parametrize("customer_id,branch_id,product_id,inactive", [
    ("anncy-trolley", "mutlaa-n6", "trolley-rose-1", False),
    ("anncy-mutlaa", "trolley-fintas", "mutlaa-balloon", False),
    ("anncy-trolley", "missing", "trolley-rose-1", False),
    ("anncy-trolley", "trolley-fintas", "trolley-rose-1", True),
])
def test_checkout_rejects_wrong_missing_or_inactive_branch_atomically(client, db, customer_id, branch_id, product_id, inactive):
    if inactive:
        db.collection(COLLECTION).document(branch_id).update({"active": False})
    before = deepcopy(db.data)
    response = client.post("/invoices", json={"customer_id": customer_id, "branch_id": branch_id,
        "payment_method": "cash", "items": [{"product_id": product_id, "qty_milli": 1000}]},
        headers={"Idempotency-Key": "invalid-branch-test"})
    assert response.status_code == (409 if inactive else 422), response.text
    assert db.data == before


def test_checkout_accepts_a_branch_added_in_the_database(client, db):
    db.collection(COLLECTION).document("new-trolley-branch").set({
        "customer_id": "anncy-trolley", "name_en": "New branch", "name_ar": "فرع جديد", "active": True})
    response = client.post("/invoices", json={"customer_id": "anncy-trolley", "branch_id": "new-trolley-branch",
        "payment_method": "cash", "items": [{"product_id": "trolley-rose-1", "qty_milli": 1000}]},
        headers={"Idempotency-Key": "new-db-branch-sale"})
    assert response.status_code == 201, response.text
    assert response.json()["branch_name"] == "New branch"
