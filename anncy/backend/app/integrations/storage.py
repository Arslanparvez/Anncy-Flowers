"""Cloudflare R2 (S3-compatible) presigned upload/download helpers."""
from __future__ import annotations

import re
import uuid
import hashlib
from typing import Any

from fastapi import HTTPException
from firebase_admin import firestore
from firebase_admin.exceptions import FirebaseError
from botocore.exceptions import BotoCoreError, ClientError

from ..config import settings
from ..core import BUCKET, get_db, get_r2_client
from ..services import ledger

_ALLOWED_TYPES = {
    "invoice_receipt_proof": {"image/jpeg", "image/png", "image/webp"},
    "cash_sell_photo": {"image/jpeg", "image/png", "image/webp"},
    "goods_return_receipt": {"application/pdf", "image/jpeg", "image/png", "image/webp"},
    "product_image": {"image/jpeg", "image/png", "image/webp"},
    "invoice_pdf": {"application/pdf"},
    "payment_receipt": {"application/pdf", "image/jpeg", "image/png", "image/webp"},
    "expense_receipt": {"application/pdf", "image/jpeg", "image/png", "image/webp"},
    "purchase_attachment": {"application/pdf", "image/jpeg", "image/png", "image/webp"},
    "business_document": {"application/pdf", "image/jpeg", "image/png", "image/webp"},
}

_EXTENSIONS = {"image/jpeg": {".jpg", ".jpeg"}, "image/png": {".png"}, "image/webp": {".webp"}, "application/pdf": {".pdf"}}


def valid_bytes(data: bytes, content_type: str) -> bool:
    return {
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
        "application/pdf": data.startswith(b"%PDF-"),
    }.get(content_type, False)


def _safe_filename(filename: str) -> str:
    name = filename.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120]
    return name or "upload"


def create_upload(file_name: str, content_type: str, size_bytes: int, purpose: str, actor: dict[str, Any]) -> dict[str, Any]:
    if purpose not in _ALLOWED_TYPES:
        raise HTTPException(status_code=422, detail="Unsupported file purpose")
    if content_type not in _ALLOWED_TYPES[purpose]:
        raise HTTPException(status_code=415, detail="File type is not allowed for this purpose")
    if not 1 <= size_bytes <= settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="File size is outside the configured limit")
    extension = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    if extension not in _EXTENSIONS.get(content_type, set()):
        raise HTTPException(422, "File extension does not match MIME type")
    file_id = uuid.uuid4().hex
    key = f"pending/{file_id}{extension}"
    ref = get_db().collection("file_metadata").document(file_id)
    record = {
        "staging_key": key,
        "bucket": BUCKET,
        "purpose": purpose,
        "original_filename": _safe_filename(file_name),
        "content_type": content_type,
        "size_bytes": size_bytes,
        "uploaded_by": actor["id"],
        "status": "pending_upload",
        "created_at": firestore.SERVER_TIMESTAMP,
    }
    try:
        upload_url = get_r2_client().generate_presigned_url(
            "put_object",
            Params={"Bucket": BUCKET, "Key": key, "ContentType": content_type},
            ExpiresIn=settings.r2_presign_ttl_seconds,
            HttpMethod="PUT",
        )
        ref.create(record)
    except (BotoCoreError, ClientError, FirebaseError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Could not prepare secure file upload") from exc
    return {
        "file_id": file_id,
        "upload_url": upload_url,
        "headers": {"Content-Type": content_type},
        "max_size_bytes": min(size_bytes, settings.max_upload_bytes),
        "expires_in": settings.r2_presign_ttl_seconds,
    }

def complete_upload(file_id: str, actor: dict[str, Any]) -> dict[str, Any]:
    ref = get_db().collection("file_metadata").document(file_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="Upload not found")
    record = snapshot.to_dict() or {}
    if record.get("uploaded_by") != actor["id"] and actor.get("role") not in ("owner", "accountant"):
        raise HTTPException(status_code=403, detail="Not authorized to confirm this upload")
    if record.get("status") == "ready":
        return {"file_id": file_id, "status": "ready"}
    try:
        head = get_r2_client().head_object(Bucket=record["bucket"], Key=record["staging_key"])
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=409, detail="Uploaded object is not available yet") from exc
    if head.get("ContentLength") != record.get("size_bytes") or head.get("ContentType") != record.get("content_type"):
        try:
            get_r2_client().delete_object(Bucket=record["bucket"], Key=record["staging_key"])
        except (BotoCoreError, ClientError):
            pass
        ref.update({"status": "rejected", "updated_at": firestore.SERVER_TIMESTAMP})
        raise HTTPException(status_code=422, detail="Uploaded file metadata does not match the request")
    # Read and validate the exact bytes we promote. Copying after HEAD validation
    # would permit an upload overwrite between validation and promotion.
    response = get_r2_client().get_object(Bucket=record["bucket"], Key=record["staging_key"])
    body = response["Body"]
    try:
        content = body.read(settings.max_upload_bytes + 1)
    finally:
        body.close()
    if len(content) != record["size_bytes"] or not valid_bytes(content, record["content_type"]):
        ref.update({"status": "rejected"})
        raise HTTPException(422, "File signature or size does not match its declared type")
    digest = hashlib.sha256(content).hexdigest()
    final_key = f"{record['purpose']}/{file_id}/{digest}"
    get_r2_client().put_object(Bucket=record["bucket"], Key=final_key, Body=content, ContentType=record["content_type"])

    def finalize(transaction):
        latest = ref.get(transaction=transaction).to_dict() or {}
        if latest.get("status") == "ready":
            return
        if latest.get("status") != "pending_upload":
            raise HTTPException(409, "Upload is no longer pending")
        transaction.update(ref, {"status": "ready", "object_key": final_key, "sha256": digest,
                                 "completed_at": firestore.SERVER_TIMESTAMP})
    ledger.atomic(get_db(), finalize)
    return {"file_id": file_id, "status": "ready"}


def create_download(
    file_id: str,
    actor: dict[str, Any],
    *,
    allow_linked_product_image: bool = False,
    allow_linked_invoice_proof: bool = False,
    allow_linked_expense_receipt: bool = False,
    return_receipt_group_id: str | None = None,
    cash_sell_invoice_id: str | None = None,
) -> dict[str, Any]:
    snapshot = get_db().collection("file_metadata").document(file_id).get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="File not found")
    record = snapshot.to_dict() or {}
    if record.get("status") != "ready":
        raise HTTPException(status_code=409, detail="File is not available for download")
    linked_product_image = allow_linked_product_image and record.get("purpose") == "product_image"
    linked_invoice_proof = allow_linked_invoice_proof and record.get("purpose") == "invoice_receipt_proof"
    linked_expense_receipt = allow_linked_expense_receipt and record.get("purpose") == "expense_receipt"
    if allow_linked_expense_receipt and not linked_expense_receipt:
        raise HTTPException(404, "Expense receipt not found")
    linked_return_receipt = return_receipt_group_id is not None
    if linked_return_receipt and (record.get("purpose") != "goods_return_receipt"
                                  or record.get("return_group_id") != return_receipt_group_id):
        raise HTTPException(404, "Return receipt not found")
    linked_cash_photo = cash_sell_invoice_id is not None
    if linked_cash_photo and (record.get("purpose") != "cash_sell_photo" or record.get("invoice_id") != cash_sell_invoice_id):
        raise HTTPException(404, "Product photo not found")
    if (record.get("uploaded_by") != actor["id"]
            and actor.get("role") not in ("owner", "accountant")
            and not (linked_product_image or linked_invoice_proof or linked_expense_receipt or linked_return_receipt or linked_cash_photo)):
        raise HTTPException(status_code=403, detail="Not authorized to download this file")
    inline = linked_invoice_proof or linked_expense_receipt or linked_return_receipt or linked_cash_photo or record.get("purpose") == "product_image"
    try:
        url = get_r2_client().generate_presigned_url(
            "get_object",
            Params={"Bucket": record["bucket"], "Key": record["object_key"],
                    "ResponseContentDisposition": "inline" if inline else "attachment"},
            ExpiresIn=settings.r2_presign_ttl_seconds,
        )
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=503, detail="Could not prepare secure file download") from exc
    return {"download_url": url, "expires_in": settings.r2_presign_ttl_seconds}


def delete_file(file_id: str, actor: dict[str, Any]) -> None:
    ref = get_db().collection("file_metadata").document(file_id)
    snapshot = ref.get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="File not found")
    record = snapshot.to_dict() or {}
    if record.get("status") == "ready":
        raise HTTPException(409, "Completed business attachments follow the retention process and cannot be deleted here")
    if record.get("uploaded_by") != actor["id"] and actor.get("role") not in ("owner", "accountant"):
        raise HTTPException(status_code=403, detail="Not authorized to delete this file")
    try:
        get_r2_client().delete_object(Bucket=record["bucket"], Key=record.get("staging_key", record.get("object_key")))
        ref.update({"status": "deleted", "deleted_at": firestore.SERVER_TIMESTAMP, "deleted_by": actor["id"]})
    except (BotoCoreError, ClientError) as exc:
        raise HTTPException(status_code=503, detail="Could not delete file") from exc
