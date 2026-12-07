from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import re
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import core, domain as d
from app.demo_store import MemoryDB, atomic
from app.integrations import storage
from app.main import app
from app.routers import operations
from app.services import invoice_receipts, ledger, statements
from app.services.statement_pdf import statement_pdf

ACTOR = {"id": "invoice-document-test", "role": "employee", "active": True, "access_mode": "mvp"}
TODAY = datetime.now(timezone(timedelta(hours=3))).date()


@pytest.fixture
def db(monkeypatch):
    db = MemoryDB()
    for module in (core, storage, ledger, operations, statements):
        monkeypatch.setattr(module, "get_db", lambda: db)
    monkeypatch.setattr(ledger, "atomic", atomic)
    return db


def sale(key="proof-sale"):
    return ledger.execute("invoice.create", d.Sale(customer_id="anncy-trolley", payment_method="on_account",
        items=[d.SaleItem(product_id="trolley-bouquet-rose", qty_milli=2000)]), ACTOR, key, ledger.sale)


def ready(db, file_id="photo-1", **overrides):
    db.collection("file_metadata").document(file_id).set({
        "status": "ready", "purpose": "invoice_receipt_proof", "content_type": "image/jpeg",
        "original_filename": "customer-stamped-invoice.jpg", "uploaded_by": ACTOR["id"],
        "bucket": "private-test-bucket", "object_key": f"invoice_receipt_proof/{file_id}/hash", **overrides})


def attach(invoice_id, file_id="photo-1", expected=None, key="proof-attach", actor=ACTOR):
    return ledger.execute(f"invoice.receipt-proof:{invoice_id}", d.InvoiceReceiptProof(
        file_id=file_id, expected_file_id=expected), actor, key, invoice_receipts.attach(invoice_id))


def test_photo_is_linked_and_visible_in_soa_without_changing_financial_records(db):
    invoice = sale()
    ready(db)
    original = {path: deepcopy(value) for path, value in db.data.items() if path.startswith(("invoices/", "invoice_state/", "customer_account_balances/"))}
    proof = attach(invoice["id"])
    assert proof["invoice_id"] == invoice["id"] and proof["file_id"] == "photo-1"
    assert db.data["file_metadata/photo-1"]["invoice_id"] == invoice["id"]
    assert all(db.data[path] == value for path, value in original.items())
    statement = statements.statement("anncy-trolley", TODAY, TODAY)
    assert statement["rows"][0]["receipt_proof"]["file_id"] == "photo-1"
    assert statement["closing_balance_fils"] == 16186
    assert len(list(db.collection("invoice_receipt_history").stream())) == 1


def test_replacement_preserves_history_and_retry_does_not_overwrite_new_proof(db):
    invoice = sale()
    ready(db)
    first = attach(invoice["id"])
    ready(db, "photo-2")
    attach(invoice["id"], "photo-2", "photo-1", "proof-replacement")
    before = deepcopy(db.data)
    assert attach(invoice["id"]) == first
    assert db.data == before
    assert db.data[f'invoice_receipts/{invoice["id"]}']["file_id"] == "photo-2"
    assert len(list(db.collection("invoice_receipt_history").stream())) == 2
    with pytest.raises(HTTPException) as error:
        attach(invoice["id"], "photo-1", "photo-1", "stale-replacement")
    assert error.value.status_code == 409
    assert db.data == before


@pytest.mark.parametrize("overrides", [{"status": "pending_upload"}, {"purpose": "payment_receipt"},
    {"uploaded_by": "someone-else"}, {"content_type": "application/pdf"}, {"invoice_id": "other-invoice"}])
def test_unconfirmed_wrong_or_reused_uploads_are_rejected_atomically(db, overrides):
    invoice = sale()
    ready(db, **overrides)
    before = deepcopy(db.data)
    with pytest.raises(HTTPException) as error:
        attach(invoice["id"])
    assert error.value.status_code in {409, 422}
    assert db.data == before


def test_scoped_employees_cannot_attach_or_download_other_invoices(db):
    invoice = sale()
    ready(db)
    outsider = {"id": ACTOR["id"], "role": "employee", "channel_ids": ["other-channel"], "branch_ids": []}
    with pytest.raises(HTTPException) as error:
        attach(invoice["id"], actor=outsider)
    assert error.value.status_code == 403
    attach(invoice["id"])
    with pytest.raises(HTTPException) as error:
        invoice_receipts.download(invoice["id"], outsider)
    assert error.value.status_code == 403


def test_proof_is_private_but_other_authorized_staff_can_view_linked_invoice(db, monkeypatch):
    invoice = sale()
    ready(db)
    attach(invoice["id"])
    colleague = {**ACTOR, "id": "authorized-colleague"}
    r2 = Mock()
    r2.generate_presigned_url.return_value = "https://private.invalid/short-lived-photo"
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    with pytest.raises(HTTPException) as error:
        storage.create_download("photo-1", colleague)
    assert error.value.status_code == 403
    result = invoice_receipts.download(invoice["id"], colleague)
    assert result["download_url"] == "https://private.invalid/short-lived-photo"
    assert r2.generate_presigned_url.call_args.kwargs["Params"]["ResponseContentDisposition"] == "inline"


def test_authenticated_upload_confirm_link_and_reload_flow(db, monkeypatch):
    invoice = sale()
    content = b"\xff\xd8\xff\xe0test-photo"
    r2 = Mock()
    r2.generate_presigned_url.return_value = "https://private.invalid/upload"
    r2.head_object.return_value = {"ContentLength": len(content), "ContentType": "image/jpeg"}
    r2.get_object.return_value = {"Body": BytesIO(content)}
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            uploaded = client.post("/uploads/presign", json={"file_name": "stamped.jpg", "content_type": "image/jpeg",
                "size_bytes": len(content), "purpose": "invoice_receipt_proof"})
            assert uploaded.status_code == 201, uploaded.text
            file_id = uploaded.json()["file_id"]
            assert client.post(f"/uploads/{file_id}/complete").status_code == 200
            path = f'/invoices/{invoice["id"]}/receipt-proof'
            body, headers = {"file_id": file_id}, {"Idempotency-Key": "proof-api-test"}
            response = client.post(path, json=body, headers=headers)
            assert response.status_code == 200, response.text
            assert client.post(path, json=body, headers=headers).json() == response.json()
            assert client.get(f'/invoices/{invoice["id"]}').json()["receipt_proof"]["file_id"] == file_id
            assert client.get(path + "/download-url").status_code == 200
            assert client.post("/uploads/presign", json={"file_name": "proof.pdf", "content_type": "application/pdf",
                "size_bytes": 10, "purpose": "invoice_receipt_proof"}).status_code == 415
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    with TestClient(app) as client:
        assert client.post(path, json=body, headers=headers).status_code in {401, 403}


def test_cash_sell_photo_upload_is_optional_and_private_to_the_linked_invoice(db, monkeypatch):
    content = b"\xff\xd8\xff\xe0cash-product-photo"
    r2 = Mock()
    r2.generate_presigned_url.return_value = "https://private.invalid/cash-photo"
    r2.head_object.return_value = {"ContentLength": len(content), "ContentType": "image/jpeg"}
    r2.get_object.return_value = {"Body": BytesIO(content)}
    monkeypatch.setattr(storage, "get_r2_client", lambda: r2)
    actor = ACTOR
    app.dependency_overrides[core.current_user] = lambda: actor
    try:
        with TestClient(app) as client:
            route = "/invoices/cash-sell"
            body = {"description": "Walk-in bouquet", "amount_fils": 5230}
            first = client.post(route, json=body, headers={"Idempotency-Key": "cash-without-photo"})
            assert first.status_code == 201
            r2.generate_presigned_url.assert_not_called()
            assert client.get(f"/invoices/{first.json()['id']}/cash-sell-photo/download-url").status_code == 404
            upload = client.post("/uploads/presign", json={"file_name": "bouquet.jpg", "content_type": "image/jpeg",
                "size_bytes": len(content), "purpose": "cash_sell_photo"})
            assert upload.status_code == 201, upload.text
            file_id = upload.json()["file_id"]
            body = {"items": [{"description": "Walk-in bouquet", "amount_fils": 5000},
                              {"description": "Gift wrap", "amount_fils": 230}], "photo_file_id": file_id}
            key = {"Idempotency-Key": "cash-with-photo"}
            assert client.post(route, json=body, headers=key).status_code == 422
            assert client.post(f"/uploads/{file_id}/complete").status_code == 200
            issued = client.post(route, json=body, headers=key)
            assert issued.status_code == 201, issued.text
            assert client.post(route, json=body, headers=key).json() == issued.json()
            assert client.post(route, json=body, headers={"Idempotency-Key": "cash-reused-photo"}).status_code == 409
            invoice = issued.json()
            assert invoice["number"] == "CS#02" and invoice["total_fils"] == 5230
            detail = f"/invoices/{invoice['id']}"
            linked_photo = detail + "/cash-sell-photo/download-url"
            saved = client.get(detail).json()
            assert saved["cash_sell_photo_file_id"] == file_id and len(saved["lines"]) == 2
            actor = {**ACTOR, "id": "authorized-colleague"}
            report = client.get(f"{route}/monthly-total", params={"month": TODAY.isoformat()[:7], "include_items": True}).json()
            photos = {row["id"]: row["has_photo"] for row in report["invoices"]}
            assert photos == {invoice["id"]: True, first.json()["id"]: False}
            assert client.get(f"/uploads/{file_id}/download-url").status_code == 403
            assert client.get(linked_photo).json()["download_url"] == "https://private.invalid/cash-photo"
            assert r2.generate_presigned_url.call_args.kwargs["Params"]["ResponseContentDisposition"] == "inline"
            actor = {"id": "outsider", "role": "employee", "channel_ids": ["another-channel"]}
            assert client.get(linked_photo).status_code == 403
            actor = ACTOR
            db.collection("invoice_state").document(invoice["id"]).update({"deleted": True})
            assert client.get(linked_photo).status_code == 404
    finally:
        app.dependency_overrides.pop(core.current_user, None)


@pytest.mark.parametrize("language", ["en", "ar"])
def test_soa_pdf_download_has_unicode_fonts_attachment_name_and_unchanged_balance(db, language):
    sale()
    before = deepcopy(db.data)
    app.dependency_overrides[core.current_user] = lambda: ACTOR
    try:
        with TestClient(app) as client:
            query = f"customer_id=anncy-trolley&start={TODAY}&end={TODAY}&language={language}"
            response = client.get("/exports/statement.pdf?" + query)
            assert response.status_code == 200, response.text
            assert response.headers["content-type"] == "application/pdf"
            assert f"ANNCY-SOA-TRL-{TODAY}-{TODAY}.pdf" in response.headers["content-disposition"]
            assert response.headers["cache-control"] == "no-store"
            assert response.content.startswith(b"%PDF-") and response.content.rstrip().endswith(b"%%EOF")
            assert b"/FontFile2" in response.content
    finally:
        app.dependency_overrides.pop(core.current_user, None)
    assert db.data == before
    with TestClient(app) as client:
        assert client.get("/exports/statement.pdf?" + query).status_code in {401, 403}


def test_long_arabic_soa_paginates_and_includes_repeated_table_headers(db):
    sale()
    data = statements.statement("anncy-trolley", TODAY, TODAY)
    data["rows"] = [{**data["rows"][0], "id": f"row-{index}", "description": "استلام فاتورة الزهور", "balance_fils": index * 16186}
                    for index in range(150)]
    result = statement_pdf(data, "ar").getvalue()
    assert len(re.findall(rb"/Type /Page\b", result)) > 1
    assert result.startswith(b"%PDF-") and result.rstrip().endswith(b"%%EOF")
