from datetime import datetime, timedelta
from io import BytesIO
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import core
from app.demo_store import MemoryDB, atomic
from app.integrations import storage
from app.main import app
from app.services import ledger, statements
from app.services.reporting import KUWAIT


CUSTOMER = "anncy-mutlaa"
TODAY = datetime.now(KUWAIT).date()
ACTOR = {"id": "standalone-return", "role": "user", "active": True, "access_mode": "mvp"}


@pytest.fixture
def setup(monkeypatch):
    db = MemoryDB()
    for module in (core, ledger, statements, storage):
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


def test_branch_and_uploaded_receipt_are_saved_with_the_grouped_return(setup, monkeypatch):
    db, client = setup
    branch = db.collection("pos_customer_branches").document("mutlaa-n6")
    branch.set({"customer_id": CUSTOMER, "active": True, "name_en": "N6", "name_ar": "N6"})
    wrong = db.collection("pos_customer_branches").document("trolley-fintas")
    wrong.set({"customer_id": "anncy-trolley", "active": True, "name_en": "Fintas"})
    assert post(client, body(branch_id="trolley-fintas")).status_code == 422
    content = b"%PDF-1.4 test return receipt"
    r2 = Mock()
    r2.generate_presigned_url.side_effect = ["https://storage.invalid/upload", "https://storage.invalid/receipt"]
    r2.head_object.return_value = {"ContentLength": len(content), "ContentType": "application/pdf"}
    r2.get_object.return_value = {"Body": BytesIO(content)}
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    upload = client.post("/uploads/presign", json={"file_name": "return.pdf", "content_type": "application/pdf",
                         "size_bytes": len(content), "purpose": "goods_return_receipt"})
    assert upload.status_code == 201, upload.text
    file_id = upload.json()["file_id"]
    assert post(client, body(receipt_file_id=file_id)).status_code == 422
    assert client.post(f"/uploads/{file_id}/complete").status_code == 200
    first = post(client, body(branch_id="mutlaa-n6", receipt_file_id=file_id))
    assert first.status_code == 201, first.text
    saved = first.json()
    assert saved["branch_id"] == "mutlaa-n6"
    assert saved["receipt_filename"] == "return.pdf"
    assert db.data[f"file_metadata/{file_id}"]["return_group_id"] == saved["id"]
    assert post(client, body(branch_id="mutlaa-n6", receipt_file_id=file_id), "another-return-key").status_code == 409
    branch.update({"name_en": "Renamed branch"})

    query = {"customer_id": CUSTOMER, "start": str(TODAY), "end": str(TODAY)}
    history = client.get("/company-returns/journal", params=query).json()["items"]
    assert len(history) == 1
    record = history[0]
    assert record["branch_name_en"] == "N6" and record["receipt_filename"] == "return.pdf"
    assert record["refund_fils"] == 11700
    assert {item["qty_milli"] for item in record["items"]} == {2000, 3000}
    assert {entry["location"] for entry in statements.statement(CUSTOMER, TODAY, TODAY)["rows"]} == {"N6"}

    receipt_path = f'/company-returns/{saved["id"]}/receipt/download-url'
    app.dependency_overrides[core.current_user] = lambda: {"id": "other", "channel_ids": ["anncy"], "branch_ids": []}
    assert client.get(receipt_path).status_code == 403
    assert client.get("/company-returns/journal", params=query).json()["items"] == []
    app.dependency_overrides[core.current_user] = lambda: {"id": "coworker", "channel_ids": ["anncy"], "branch_ids": ["mutlaa-n6"]}
    assert client.get(receipt_path).json()["download_url"] == "https://storage.invalid/receipt"


def test_journal_paginates_newest_recorded_returns_first_without_splitting_products(setup, monkeypatch):
    db, client = setup
    earlier = post(client, body(), "earlier-return-key")
    backdated = str(TODAY - timedelta(days=1))
    newest = post(client, body(date=backdated), "newest-return-key")
    assert earlier.status_code == newest.status_code == 201
    query = {"customer_id": CUSTOMER, "start": backdated, "end": str(TODAY), "limit": 1}
    first = client.get("/company-returns/journal", params=query).json()
    second = client.get("/company-returns/journal", params={**query, "after":first["next_cursor"]}).json()
    assert len(first["items"][0]["items"]) == len(second["items"][0]["items"]) == 2
    assert first["items"][0]["id"] == newest.json()["id"]
    assert second["items"][0]["id"] == earlier.json()["id"]
    assert second["next_cursor"] is None
    filtered = client.get("/company-returns/journal", params={**query, "start": str(TODAY)}).json()
    assert [row["id"] for row in filtered["items"]] == [earlier.json()["id"]]

    batches = []
    get_all = db.get_all

    def track_batch(refs, **options):
        batches.append([ref.path for ref in refs if ref.path.startswith("company_returns/")])
        return get_all(refs, **options)

    monkeypatch.setattr(db, "get_all", track_batch)
    both = client.get("/company-returns/journal", params={**query, "limit": 2}).json()["items"]
    assert [batch for batch in batches if batch] == [[f"company_returns/{row['id']}" for row in both]]


def test_delete_return_reverses_only_its_credit_and_archives_receipt_link(setup):
    db, client = setup
    file_id = "receipt-to-retain"
    db.collection("file_metadata").document(file_id).set({"purpose": "goods_return_receipt", "status": "ready",
        "uploaded_by": ACTOR["id"], "original_filename": "receipt.pdf"})
    first = post(client, body(receipt_file_id=file_id)).json()
    remaining = post(client, body(), "another-live-return").json()
    ident = first["id"]
    path = f"/company-returns/{ident}/delete"
    headers = {"Idempotency-Key": "delete-standalone-return"}
    actor = {"id": "return-coworker", "role": "employee", "channel_ids": ["unrelated"]}
    app.dependency_overrides[core.current_user] = lambda: actor
    assert client.post(path, json={"expected_revision": 0}, headers=headers).status_code == 403
    actor["access_mode"] = "mvp"
    assert client.post(path, json={"expected_revision": 1}, headers=headers).status_code == 409

    deleted = client.post(path, json={"expected_revision": 0}, headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"id": ident, "balance_fils": -remaining["refund_fils"]}
    assert client.post(path, json={"expected_revision": 0}, headers=headers).json() == deleted.json()
    assert client.get(f"/company-returns/{ident}/receipt/download-url").status_code == 404
    assert db.data[f"file_metadata/{file_id}"]["return_group_id"] == ident
    archive = db.data[f"company_return_deletions/{ident}"]
    assert archive["before"]["receipt_file_id"] == file_id and len(archive["lines"]) == 2
    query = {"customer_id": CUSTOMER, "start": str(TODAY), "end": str(TODAY)}
    assert [row["id"] for row in client.get("/company-returns/journal", params=query).json()["items"]] == [remaining["id"]]
    assert statements.statement(CUSTOMER, TODAY, TODAY)["closing_balance_fils"] == -remaining["refund_fils"]


def test_edit_return_preserves_number_and_saved_price_and_replaces_its_credit(setup):
    db, client = setup
    file_id = "return-receipt-original"
    db.collection("file_metadata").document(file_id).set({"purpose": "goods_return_receipt", "status": "ready",
        "uploaded_by": ACTOR["id"], "original_filename": "receipt.pdf"})
    saved = post(client, body(receipt_file_id=file_id)).json()
    return_id = saved["id"]
    db.collection("pos_company_catalogues").document(CUSTOMER).set({
        "name_en": "Multaa", "prefix": "MLT", "products": [
            {"id": "mutlaa-zohour-banch", "name_en": "Flowers by the bunch", "sale_price_fils": 8000},
        ],
    })
    db.collection("pos_customer_branches").document("mutlaa-n6").set({"customer_id": CUSTOMER, "name_en": "N6"})
    query = {"customer_id": CUSTOMER, "start": str(TODAY), "end": str(TODAY)}
    original = client.get("/company-returns/journal", params=query).json()["items"][0]
    assert original["editable"] and original["revision"] == 0
    assert original["items"][0]["product_id"] == "mutlaa-zohour-banch"

    path = f"/company-returns/{return_id}/edit"
    changes = body(expected_revision=0, branch_id="mutlaa-n6", invoice_reference="BILL-123", expected_refund_fils=4500,
                   items=[{"product_id": "mutlaa-zohour-banch", "qty_milli": 1000, "condition": "damaged"}])
    headers = {"Idempotency-Key": "edit-return-credit"}
    response = client.post(path, json=changes, headers=headers)
    assert response.status_code == 200, response.text
    edited = response.json()
    assert (edited["id"], edited["number"], edited["revision"]) == (return_id, saved["number"], 1)
    assert edited["created_at"] == saved["created_at"]
    assert edited["refund_fils"] == 4500 and edited["balance_fils"] == -4500
    assert edited["receipt_filename"] == "receipt.pdf"
    assert client.post(path, json=changes, headers=headers).json() == edited
    assert client.post(path, json=changes, headers={"Idempotency-Key": "stale-return-edit"}).status_code == 409
    journal = client.get("/company-returns/journal", params=query).json()["items"]
    assert len(journal) == 1 and len(journal[0]["items"]) == 1
    assert journal[0]["editable"] and journal[0]["revision"] == 1
    assert journal[0]["invoice_reference"] == "BILL-123" and journal[0]["branch_id"] == "mutlaa-n6"
    assert journal[0]["items"][0]["condition"] == "damaged"
    assert db.data[f"customer_account_balances/{CUSTOMER}"]["balance_fils"] == -4500
    assert statements.statement(CUSTOMER, TODAY, TODAY)["closing_balance_fils"] == -4500

    receipt_removed = client.post(path, json={**changes, "expected_revision": 1, "remove_receipt": True},
                                  headers={"Idempotency-Key": "remove-return-receipt"})
    assert receipt_removed.status_code == 200, receipt_removed.text
    assert "receipt_filename" not in receipt_removed.json()
    assert db.data[f"file_metadata/{file_id}"]["return_group_id"] is None
    assert client.get(f"/company-returns/{return_id}/receipt/download-url").status_code == 404
