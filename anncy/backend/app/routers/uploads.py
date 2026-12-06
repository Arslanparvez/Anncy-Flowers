"""Authenticated API for private R2 upload and download URLs."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from ..core import audit, current_user, require_permission
from ..integrations.storage import complete_upload, create_download, create_upload, delete_file

router = APIRouter(prefix="/uploads", tags=["uploads"])


class PresignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    content_type: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    size_bytes: int = Field(gt=0, le=100 * 1024 * 1024)
    purpose: Literal["product_image", "invoice_pdf", "invoice_receipt_proof", "cash_sell_photo", "goods_return_receipt",
                     "expense_receipt", "payment_receipt", "purchase_attachment", "business_document"]


@router.post("/presign", status_code=status.HTTP_201_CREATED)
def presign(body: PresignRequest, user: dict = Depends(require_permission("files.upload"))):
    if body.purpose == "product_image" and user.get("access_mode") != "mvp" and user.get("role") not in ("owner", "accountant"):
        raise HTTPException(status_code=403, detail="Only Owner/Accountant can upload product images")
    result = create_upload(body.file_name, body.content_type, body.size_bytes, body.purpose, user)
    audit(user, "file.upload.presign", result["file_id"], {"purpose": body.purpose})
    return result


@router.post("/{file_id}/complete")
def finish_upload(file_id: str, user: dict = Depends(current_user)):
    result = complete_upload(file_id, user)
    audit(user, "file.upload.complete", file_id)
    return result


@router.get("/{file_id}/download-url")
def download_url(file_id: str, user: dict = Depends(current_user)):
    return create_download(file_id, user)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_file(file_id: str, user: dict = Depends(current_user)):
    delete_file(file_id, user)
    audit(user, "file.delete", file_id)
    return None
