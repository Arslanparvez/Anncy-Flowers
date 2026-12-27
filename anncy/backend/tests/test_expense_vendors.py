from copy import deepcopy
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import Mock
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from app import core
from app.demo_store import MemoryDB, atomic
from app.integrations import storage
from app.main import app
from app.routers import operations
from app.services import ledger


@pytest.fixture
def client(monkeypatch):
    db = MemoryDB()
    monkeypatch.setattr(operations, "get_db", lambda: db)
    monkeypatch.setattr(ledger, "get_db", lambda: db)
    monkeypatch.setattr(ledger, "atomic", atomic)
    app.dependency_overrides[core.current_user] = lambda: {"id": "expense-test-user", "access_mode": "mvp"}
    try:
        with TestClient(app) as client:
            yield client, db
    finally:
        app.dependency_overrides.pop(core.current_user, None)


def post_expense(client, key, **values):
    body = {"date": "2026-11-15", "description": "Flowers for an event", "amount_fils": 12345,
            "category": "flower_purchases", "payment_method": "cash", **values}
    return client.post("/expenses", json=body, headers={"Idempotency-Key": key})


def test_default_vendors_custom_vendor_persistence_and_duplicate_retries(client):
    client, db = client
    defaults = client.get("/expense-vendors").json()
    assert [row["name"] for row in defaults] == ["Uni Party", "Al Khuzami Evet Company", "Joy"]
    response = client.post("/expense-vendors", json={"name": "  New   Flower Vendor  "},
                           headers={"Idempotency-Key": "vendor-request-one"})
    assert response.status_code == 201
    vendor = response.json()
    assert vendor["name"] == "New Flower Vendor"
    retry = client.post("/expense-vendors", json={"name": "new flower vendor"},
                        headers={"Idempotency-Key": "vendor-request-two"})
    assert retry.json() == vendor
    assert vendor in client.get("/expense-vendors").json()
    assert len([path for path in db.data if path.startswith("expense_vendors/")]) == 1
    existing = client.post("/expense-vendors", json={"name": "  UNI   PARTY "},
                           headers={"Idempotency-Key": "vendor-request-three"})
    assert existing.json() == defaults[0]


def test_expense_saves_vendor_snapshot_and_bill_id_and_retries_once(client):
    client, db = client
    response = post_expense(client, "expense-request-one", vendor_id="uni-party", bill_id=" BILL-001 ")
    assert response.status_code == 201
    saved = db.data["expenses/" + response.json()["id"]]
    assert (saved["vendor_id"], saved["vendor_name"], saved["bill_id"]) == ("uni-party", "Uni Party", "BILL-001")
    before = deepcopy(db.data)
    assert post_expense(client, "expense-request-one", vendor_id="uni-party", bill_id=" BILL-001 ").json() == response.json()
    assert db.data == before
    custom = client.post("/expense-vendors", json={"name": "Custom Florist"},
                         headers={"Idempotency-Key": "custom-vendor-request"}).json()
    result = post_expense(client, "custom-expense-request", vendor_id=custom["id"])
    assert db.data["expenses/" + result.json()["id"]]["vendor_name"] == "Custom Florist"


def test_invalid_vendor_and_bill_id_fail_without_writing_and_old_payloads_still_work(client):
    client, db = client
    assert post_expense(client, "unknown-vendor-request", vendor_id="unknown").status_code == 404
    assert not db.data
    assert post_expense(client, "long-bill-request", bill_id="x" * 121).status_code == 422
    assert not db.data
    assert client.post("/expense-vendors", json={"name": "   "}, headers={"Idempotency-Key": "blank-vendor-request"}).status_code == 422
    assert post_expense(client, "legacy-expense-request").status_code == 201


def test_edit_expense_keeps_identity_and_receipt_and_updates_filtered_totals(client):
    client, db = client
    file_id = "expense-receipt-original"
    db.collection("file_metadata").document(file_id).set({"purpose": "expense_receipt", "status": "ready",
        "uploaded_by": "expense-test-user"})
    saved = post_expense(client, "original-expense-for-edit", vendor_id="uni-party", receipt_file_id=file_id)
    expense_id = saved.json()["id"]
    original = db.data[f"expenses/{expense_id}"]
    app.dependency_overrides[core.current_user] = lambda: {"id": "expense-test-coworker", "access_mode": "mvp"}
    path = f"/expenses/{expense_id}/edit"
    changes = {"date": "2026-11-16", "description": "Transport for an event", "amount_fils": 21000,
               "category": "transportation", "payment_method": "cheque", "vendor_id": "joy",
               "bill_id": "BILL-42", "receipt_file_id": file_id, "expected_revision": 0}
    headers = {"Idempotency-Key": "edit-expense-test"}
    edited = client.post(path, json=changes, headers=headers)
    assert edited.status_code == 200, edited.text
    assert edited.json() == {"id": expense_id, "revision": 1}
    assert client.post(path, json=changes, headers=headers).json() == edited.json()
    assert client.post(path, json=changes, headers={"Idempotency-Key": "stale-expense-edit"}).status_code == 409
    params = {"start": "2026-11-01", "end": "2026-11-30"}
    matching = client.get("/records/expenses", params={**params, "vendor_id": "joy", "category": "transportation"}).json()
    assert matching["summary"] == {"total_fils": 21000, "count": 1, "category_count": 1}
    row = matching["items"][0]
    assert row["bill_id"] == "BILL-42" and row["receipt_file_id"] == file_id
    assert row["actor_uid"] == original["actor_uid"] and db.data[f"expenses/{expense_id}"]["created_at"] == original["created_at"]
    assert client.get("/records/expenses", params={**params, "vendor_id": "uni-party"}).json()["items"] == []


def test_expense_receipt_opens_inline_for_signed_in_expense_viewers(client, monkeypatch):
    client, db = client
    monkeypatch.setattr(storage, "get_db", lambda: db)
    r2 = Mock()
    r2.generate_presigned_url.return_value = "https://private.invalid/expense-receipt.pdf"
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    file_id = "expense-receipt-original"
    file = db.collection("file_metadata").document(file_id)
    file.set({"purpose": "expense_receipt", "status": "ready", "uploaded_by": "expense-test-user",
              "bucket": "private-test", "object_key": "expense_receipt/sample", "content_type": "application/pdf"})
    saved = post_expense(client, "expense-with-inline-receipt", receipt_file_id=file_id).json()
    plain = post_expense(client, "expense-without-inline-receipt").json()
    path = f"/expenses/{saved['id']}/receipt/download-url"
    app.dependency_overrides.pop(core.current_user)
    assert client.get(path).status_code == 401
    app.dependency_overrides[core.current_user] = lambda: {"id": "expense-test-coworker", "role": "employee", "access_mode": "mvp"}
    assert client.get(f"/uploads/{file_id}/download-url").status_code == 403
    assert client.get(f"/expenses/{plain['id']}/receipt/download-url").status_code == 404
    assert client.get(path).json()["download_url"] == "https://private.invalid/expense-receipt.pdf"
    assert r2.generate_presigned_url.call_args.kwargs["Params"]["ResponseContentDisposition"] == "inline"

    file.update({"purpose": "payment_receipt"})
    assert client.get(path).status_code == 404
    r2.generate_presigned_url.assert_called_once()


def test_employee_deletes_expense_from_totals_and_keeps_recovery_record(client):
    client, db = client
    saved = post_expense(client, "expense-to-delete", vendor_id="uni-party").json()
    ident = saved["id"]
    original = deepcopy(db.data[f"expenses/{ident}"])
    path = f"/expenses/{ident}/delete"
    headers = {"Idempotency-Key": "delete-single-expense"}
    app.dependency_overrides.pop(core.current_user)
    assert client.post(path, json={"expected_revision": 0}, headers=headers).status_code == 401
    app.dependency_overrides[core.current_user] = lambda: {
        "id": "expense-test-coworker", "role": "employee", "access_mode": "mvp"}
    assert client.post(path, json={"expected_revision": 1}, headers=headers).status_code == 409
    deleted = client.post(path, json={"expected_revision": 0}, headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert client.post(path, json={"expected_revision": 0}, headers=headers).json() == deleted.json()
    assert f"expenses/{ident}" not in db.data
    assert db.data[f"expense_deletions/{ident}"]["before"] == original
    params = {"start": "2026-11-01", "end": "2026-11-30"}
    assert client.get("/records/expenses", params=params).json()["summary"] == {"total_fils": 0, "count": 0, "category_count": 0}


def test_expense_records_page_by_recording_time_with_a_legacy_date_fallback(client):
    client, db = client
    first = post_expense(client, "expense-entered-first", date="2026-11-20").json()["id"]
    latest = post_expense(client, "expense-entered-last", date="2026-11-03").json()["id"]
    db.collection("expenses").document(first).update({"created_at": datetime(2026, 11, 20, 9, tzinfo=timezone.utc)})
    db.collection("expenses").document(latest).update({"created_at": "2026-11-21T10:00:00+03:00"})
    db.collection("expenses").document("expense-legacy").set({"date": "2026-11-12", "amount_fils": 1000, "category": "other"})
    query = {"start": "2026-11-01", "end": "2026-11-30", "limit": 1}
    page = client.get("/records/expenses", params=query).json()
    assert [item["id"] for item in page["items"]] == [latest]
    assert page["next_cursor"] == latest
    rest = client.get("/records/expenses", params={**query, "limit": 2, "after": latest}).json()
    assert [item["id"] for item in rest["items"]] == [first, "expense-legacy"]
    assert rest["summary"] == page["summary"]


def test_vendor_category_date_filters_and_totals_include_all_pages_and_legacy_rows(client):
    client, db = client
    for index in range(105):
        db.collection("expenses").document(f"expense-{index:03d}").set({
            "date": "2026-11-15", "vendor_id": "uni-party", "category": "flower_purchases", "amount_fils": 1001,
            "description": "=1+2 & زهور" if index == 0 else "", "bill_id": f"{index:04d}"})
    for ident, values in {
        "rent": {"date": "2026-11-15", "vendor_id": "uni-party", "category": "rent", "amount_fils": 7000},
        "joy": {"date": "2026-11-15", "vendor_id": "joy", "category": "flower_purchases", "amount_fils": 8000},
        "october": {"date": "2026-10-31", "vendor_id": "uni-party", "category": "flower_purchases", "amount_fils": 9000},
        "december": {"date": "2026-12-01", "vendor_id": "uni-party", "category": "flower_purchases", "amount_fils": 9000},
        "legacy": {"date": "2026-11-30", "category": "other", "amount_fils": 3000},
    }.items():
        db.collection("expenses").document(ident).set(values)
    params = {"start": "2026-11-01", "end": "2026-11-30", "vendor_id": "uni-party", "category": "flower_purchases"}
    first = client.get("/records/expenses", params=params)
    assert first.status_code == 200
    first = first.json()
    assert len(first["items"]) == 100
    assert first["summary"] == {"total_fils": 105105, "count": 105, "category_count": 1}
    second = client.get("/records/expenses", params={**params, "after": first["next_cursor"]}).json()
    assert len(second["items"]) == 5 and second["next_cursor"] is None
    assert second["summary"] == first["summary"]
    assert not {row["id"] for row in first["items"]} & {row["id"] for row in second["items"]}
    rent = client.get("/records/expenses", params={**params, "category": "rent"}).json()
    assert rent["summary"]["total_fils"] == 7000
    all_vendors = client.get("/records/expenses", params={"start": params["start"], "end": params["end"]}).json()
    assert all_vendors["summary"] == {"total_fils": 123105, "count": 108, "category_count": 3}
    empty = client.get("/records/expenses", params={**params, "vendor_id": "joy", "category": "rent"}).json()
    assert empty["items"] == [] and empty["summary"]["total_fils"] == 0
    assert client.get("/records/expenses", params={**params, "after": "joy"}).status_code == 422
    assert client.get("/records/expenses", params={**params, "category": "invalid"}).status_code == 422
    assert client.get("/records/expenses", params={**params, "end": "2026-10-01"}).status_code == 422

    export = client.get("/exports/expenses.xlsx", params=params)
    assert export.status_code == 200
    assert export.headers["content-disposition"] == 'attachment; filename="anncy-expenses-2026-11-01-2026-11-30.xlsx"'
    assert export.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert int(export.headers["content-length"]) == len(export.content) > 0
    with ZipFile(BytesIO(export.content)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rows = sheet.findall("s:sheetData/s:row", ns)
    assert len(rows) == 107
    assert rows[0].findall("s:c/s:is/s:t", ns)[-1].text == "Amount (KWD)"
    assert rows[1].findall("s:c/s:is/s:t", ns)[3].text == "=1+2 & زهور"
    assert rows[-2].findall("s:c/s:is/s:t", ns)[4].text == "0104"
    assert rows[1].find("s:c/s:v", ns).text == "1.001"
    assert rows[-1].find("s:c/s:v", ns).text == "105.105"
    assert sheet.find(".//s:f", ns) is None


def test_overlarge_period_does_not_return_a_partial_total(client):
    client, db = client
    for index in range(10001):
        db.collection("expenses").document(f"expense-{index}").set({"date": "2026-11-15", "category": "rent", "amount_fils": 1000})
    response = client.get("/records/expenses", params={"start": "2026-11-01", "end": "2026-11-30"})
    assert response.status_code == 422
    assert "shorter date range" in response.json()["detail"]

def test_delete_vendor_preserves_expenses_and_can_restore(client):
    client, db = client
    issued = post_expense(client, "vendor-delete-expense", vendor_id="uni-party").json()
    headers = {"Idempotency-Key": "vendor-delete-request"}
    path = "/expense-vendors/uni-party/delete"
    response = client.post(path, json={}, headers=headers)
    assert response.status_code == 200
    assert client.post(path, json={}, headers=headers).json() == response.json()
    assert not any(row["id"] == "uni-party" for row in client.get("/expense-vendors").json())
    assert db.data["expenses/" + issued["id"]]["vendor_name"] == "Uni Party"
    assert post_expense(client, "deleted-vendor-expense", vendor_id="uni-party").status_code == 422
    restored = client.post("/expense-vendors", json={"name": "Uni Party"},
                           headers={"Idempotency-Key": "restore-vendor-request"})
    assert restored.status_code == 201
    assert any(row["id"] == "uni-party" for row in client.get("/expense-vendors").json())
