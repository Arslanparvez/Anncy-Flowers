"""Channel catalog and owner/accountant product management."""
from __future__ import annotations

from typing import Annotated, Literal
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException
from firebase_admin import firestore
from pydantic import BaseModel, ConfigDict, Field

from ..common import C, rows
from ..core import audit, can_use, db, get_db, has_permission, require_permission, admin_only
from ..integrations.storage import create_download
from ..domain import kwd_to_fils
from .. import domain as d
from ..services import ledger

router = APIRouter(tags=["products"])


def fixed_prices(payload):
    for field in ("price", "cost"):
        decimal = payload.pop(field, None)
        if decimal is not None:
            converted = kwd_to_fils(decimal)
            if converted > 1_000_000_000:
                raise HTTPException(422, "Price exceeds the configured monetary limit")
            if payload.get(f"{field}_fils") is not None and payload[f"{field}_fils"] != converted:
                raise HTTPException(422, "Conflicting decimal and integer prices")
            payload[f"{field}_fils"] = converted
        if payload.get(f"{field}_fils", "absent") is None:
            payload.pop(f"{field}_fils")
    payload.pop("bom", None)  # Recipes use the validated, versioned BOM endpoint.
    return payload


class OpeningStock(d.Input):
    warehouse_id: d.Id
    qty_milli: d.Quantity
    unit_cost_fils: d.Fils
    reason: str = Field(default="Opening stock on product creation", min_length=3, max_length=500)


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name_en: str = Field(min_length=1, max_length=120)
    name_ar: str = Field(default="", max_length=120)
    barcode: str = Field(min_length=1, max_length=64, pattern=r"^[0-9]+$")
    channel_id: str | None = Field(default=None, min_length=1)
    branch_ids: list[str] = Field(default_factory=list, max_length=200)
    price: Decimal | None = Field(default=None, ge=0, decimal_places=3)
    cost: Decimal | None = Field(default=None, ge=0, decimal_places=3)
    price_fils: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    cost_fils: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    category: str = Field(default="", max_length=100)
    unit: str = Field(default="pcs", min_length=1, max_length=40)
    active: bool = True
    kind: Literal["raw", "finished"] = "finished"
    bom: list[dict] = Field(default_factory=list)
    image_file_id: str | None = None
    image_url: str | None = None  # legacy external URL compatibility
    opening_stock: OpeningStock | None = None


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name_en: str | None = Field(default=None, min_length=1, max_length=120)
    name_ar: str | None = Field(default=None, max_length=120)
    barcode: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[0-9]+$")
    channel_id: str | None = Field(default=None, min_length=1)
    branch_ids: list[str] | None = Field(default=None, max_length=200)
    price: Decimal | None = Field(default=None, ge=0, decimal_places=3)
    cost: Decimal | None = Field(default=None, ge=0, decimal_places=3)
    price_fils: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    cost_fils: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    category: str | None = Field(default=None, max_length=100)
    unit: str | None = Field(default=None, min_length=1, max_length=40)
    active: bool | None = None
    kind: Literal["raw", "finished"] | None = None
    bom: list[dict] | None = None
    image_file_id: str | None = None
    image_url: str | None = None


def _channel(channel_id: str) -> dict:
    snapshot = C("channels").document(channel_id).get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="Sales channel not found")
    channel = snapshot.to_dict() or {}
    if channel.get("active") is False:
        raise HTTPException(status_code=409, detail="Sales channel is inactive")
    return channel


def _validate_branch_assignments(channel_id: str, branch_ids: list[str]) -> None:
    if len(set(branch_ids)) != len(branch_ids):
        raise HTTPException(status_code=422, detail="Branch assignments must not contain duplicates")
    for branch_id in branch_ids:
        snapshot = C("branches").document(branch_id).get()
        if not snapshot.exists:
            raise HTTPException(status_code=422, detail=f"Branch {branch_id} does not exist")
        branch = snapshot.to_dict() or {}
        if branch.get("channel_id") != channel_id:
            raise HTTPException(status_code=422, detail="Assigned branches must belong to the product's channel")
        if branch.get("active") is False:
            raise HTTPException(status_code=422, detail="Products cannot be assigned to inactive branches")


def _validate_image(image_file_id: str | None) -> None:
    if not image_file_id:
        return
    snapshot = get_db().collection("file_metadata").document(image_file_id).get()
    if not snapshot.exists:
        raise HTTPException(status_code=422, detail="Product image was not uploaded")
    metadata = snapshot.to_dict() or {}
    if metadata.get("status") != "ready" or metadata.get("purpose") != "product_image":
        raise HTTPException(status_code=422, detail="Product image is not a completed image upload")


def _commit_product(ref, product: dict, barcode: str, existing_id: str | None = None) -> None:
    """Atomically reserve a globally unique barcode and write its product record."""
    index_ref = C("product_barcodes").document(barcode)

    def commit(transaction):
        current = ref.get(transaction=transaction)
        current_data = current.to_dict() or {} if current.exists else {}
        if existing_id and not current.exists:
            raise HTTPException(status_code=404, detail="Product not found")

        index = index_ref.get(transaction=transaction)
        indexed_product_id = (index.to_dict() or {}).get("product_id") if index.exists else None
        if indexed_product_id and indexed_product_id != ref.id:
            raise HTTPException(status_code=409, detail="Barcode already exists")

        # Also detect products created before the barcode index was introduced.
        query = C("products").where("barcode", "==", barcode)
        matches = transaction.get(query)
        if any(item.id != ref.id for item in matches):
            raise HTTPException(status_code=409, detail="Barcode already exists")

        old_barcode = current_data.get("barcode")
        if existing_id and old_barcode and old_barcode != barcode:
            old_index_ref = C("product_barcodes").document(str(old_barcode))
            old_index = old_index_ref.get(transaction=transaction)
            if old_index.exists and (old_index.to_dict() or {}).get("product_id") == ref.id:
                transaction.delete(old_index_ref)

        transaction.set(index_ref, {"product_id": ref.id})
        transaction.set(ref, product, merge=existing_id is not None)

    ledger.atomic(get_db(), commit)


def _product_with_opening_stock(work: ledger.Work, body: ProductIn):
    """Create catalogue data and its first audited inventory receipt together."""
    opening = body.opening_stock
    if opening is None:
        raise ValueError("Opening stock is required for this operation")
    if work.read("products", work.id, required=False):
        raise HTTPException(409, "The generated product identity already exists")
    if body.channel_id:
        work.read("channels", body.channel_id, active=True)
        if len(set(body.branch_ids)) != len(body.branch_ids):
            raise HTTPException(422, "Branch assignments must not contain duplicates")
        for branch_id in body.branch_ids:
            branch = work.read("branches", branch_id, required=False)
            if not branch:
                raise HTTPException(422, f"Branch {branch_id} does not exist")
            if branch.get("channel_id") != body.channel_id:
                raise HTTPException(422, "Assigned branches must belong to the product's channel")
            if branch.get("active") is False:
                raise HTTPException(422, "Products cannot be assigned to inactive branches")
    elif body.branch_ids:
        raise HTTPException(422, "Select a channel for branch-specific availability")
    if body.image_file_id:
        image = work.read("file_metadata", body.image_file_id, required=False)
        if not image:
            raise HTTPException(422, "Product image was not uploaded")
        if image.get("status") != "ready" or image.get("purpose") != "product_image":
            raise HTTPException(422, "Product image is not a completed image upload")
    work.warehouse(opening.warehouse_id)
    reservation = work.read("product_barcodes", body.barcode, required=False)
    if reservation and reservation.get("product_id") != work.id:
        raise HTTPException(409, "Barcode already exists")
    # Include older catalogue rows that do not yet have a barcode reservation.
    query = work.db.collection("products").where("barcode", "==", body.barcode)
    if any(snapshot.id != work.id for snapshot in work.tx.get(query)):
        raise HTTPException(409, "Barcode already exists")
    product = fixed_prices(body.model_dump(exclude={"opening_stock"}))
    if "price_fils" not in product:
        raise HTTPException(422, "Selling price is required")
    product.setdefault("cost_fils", 0)
    value = d.rounded_ratio(opening.unit_cost_fils * opening.qty_milli, 1000)
    work.source("products", product)
    work.put("product_barcodes", body.barcode, {"product_id": work.id})
    work.stock(opening.warehouse_id, work.id, opening.qty_milli, "adjustment", value)
    work.source("adjustments", {
        "warehouse_id": opening.warehouse_id, "product_id": work.id, "delta_milli": opening.qty_milli,
        "unit_cost_fils": opening.unit_cost_fils, "reason": opening.reason, "cost_fils": value,
        "source": "product_creation",
    })
    return {"id": work.id, "opening_stock": {
        "warehouse_id": opening.warehouse_id, "qty_milli": opening.qty_milli, "value_fils": value,
    }}


@router.get("/products")
def products(
    channel_id: str | None = None,
    branch_id: str | None = None,
    include_inactive: bool = False,
    u=Depends(require_permission("inventory.read")),
):
    if include_inactive and not has_permission(u, "products.manage"):
        raise HTTPException(status_code=403, detail="Only Owner/Accountant can view inactive products")
    if channel_id and not can_use(u, channel_id):
        raise HTTPException(status_code=403, detail="No access to this channel")
    if branch_id:
        branch_snapshot = C("branches").document(branch_id).get()
        if not branch_snapshot.exists:
            raise HTTPException(status_code=404, detail="Branch not found")
        branch = branch_snapshot.to_dict() or {}
        if channel_id and branch.get("channel_id") != channel_id:
            raise HTTPException(status_code=422, detail="Branch does not belong to this channel")
        channel_id = branch.get("channel_id", "")
        if not can_use(u, channel_id, branch_id):
            raise HTTPException(status_code=403, detail="No access to this branch")

    query = C("products")
    if not include_inactive:
        query = query.where("active", "==", True)
    catalogue = rows(query.limit(1001))
    if len(catalogue) > 1000:
        raise HTTPException(422, "Catalogue exceeds MVP limit; use export")
    visible = [product for product in catalogue
               if can_use(u, product.get("channel_id", ""))
               and (not channel_id or not product.get("channel_id") or product.get("channel_id") == channel_id)
               and (not branch_id or not product.get("branch_ids") or branch_id in product.get("branch_ids", []))]
    for product in visible:
        if "price_fils" in product:
            product["price"] = product["price_fils"] / 1000
            product["cost"] = product.get("cost_fils", 0) / 1000
    if u.get("role") == "employee" and u.get("access_mode") != "mvp":
        pos_fields = {"id", "name_en", "name_ar", "barcode", "channel_id", "branch_ids", "price", "category",
                      "unit", "active", "kind", "image_url", "image_file_id", "stock"}
        return [{key: value for key, value in product.items() if key in pos_fields} for product in visible]
    return visible


@router.post("/products", status_code=201)
def add_product(b: ProductIn, u=Depends(admin_only),
                idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    if b.opening_stock is not None:
        return ledger.execute("product.create_with_opening_stock", b, u, idempotency_key, _product_with_opening_stock)
    if b.channel_id:
        _channel(b.channel_id)
        _validate_branch_assignments(b.channel_id, b.branch_ids)
    elif b.branch_ids:
        raise HTTPException(422, "Select a channel for branch-specific availability")
    _validate_image(b.image_file_id)
    ref = C("products").document()
    product = fixed_prices(b.model_dump(exclude={"opening_stock"}))
    if "price_fils" not in product:
        raise HTTPException(422, "Selling price is required")
    product.setdefault("cost_fils", 0)
    _commit_product(ref, product, b.barcode)
    audit(u, "product.create", ref.id, {"channel_id": b.channel_id, "barcode": b.barcode})
    return {"id": ref.id}


@router.patch("/products/{pid}")
def edit_product(pid: str, b: ProductPatch, u=Depends(admin_only)):
    payload = fixed_prices(b.model_dump(exclude_unset=True))
    if not payload:
        raise HTTPException(status_code=422, detail="No product fields supplied")
    for key, value in payload.items():
        if value is None and key not in {"image_file_id", "image_url", "channel_id"}:
            raise HTTPException(status_code=422, detail=f"{key} cannot be null")

    ref = C("products").document(pid)
    current_snapshot = ref.get()
    if not current_snapshot.exists:
        raise HTTPException(status_code=404, detail="Product not found")
    current = current_snapshot.to_dict() or {}
    target_channel_id = payload.get("channel_id", current.get("channel_id", ""))
    if target_channel_id:
        _channel(target_channel_id)
    target_branch_ids = payload.get("branch_ids", current.get("branch_ids", [])) or []
    if target_channel_id:
        _validate_branch_assignments(target_channel_id, target_branch_ids)
    target_image_file = payload.get("image_file_id", current.get("image_file_id"))
    target_image_url = payload.get("image_url", current.get("image_url"))
    if "image_file_id" in payload:
        _validate_image(payload["image_file_id"])

    update = {key: value for key, value in payload.items() if key not in {"barcode", "branch_ids"}}
    if "branch_ids" in payload:
        update["branch_ids"] = target_branch_ids
    barcode = payload.get("barcode", current.get("barcode"))
    if not barcode or not str(barcode).isdigit():
        raise HTTPException(status_code=422, detail="Barcode must be numeric")

    if barcode != current.get("barcode"):
        _commit_product(ref, {**update, "barcode": barcode}, barcode, existing_id=pid)
    elif update:
        # Also initialize/repair the barcode index for legacy products.
        _commit_product(ref, {**update, "barcode": barcode}, barcode, existing_id=pid)
    audit(u, "product.update", pid, update)
    return {"ok": True}


@router.get("/products/{pid}/image-url")
def product_image_url(
    pid: str,
    branch_id: str | None = None,
    u=Depends(require_permission("inventory.read")),
):
    snapshot = C("products").document(pid).get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="Product not found")
    product = snapshot.to_dict() or {}
    channel_id = product.get("channel_id", "")
    if product.get("active") is False or not can_use(u, channel_id):
        raise HTTPException(status_code=404, detail="Product image not found")
    if u.get("role") == "employee" and u.get("access_mode") != "mvp":
        assigned = product.get("branch_ids") or []
        if (not branch_id or not can_use(u, channel_id, branch_id)
                or (assigned and branch_id not in assigned)):
            raise HTTPException(status_code=403, detail="No access to this product image")
    elif branch_id:
        if not can_use(u, channel_id, branch_id):
            raise HTTPException(status_code=403, detail="No access to this product image")
        branch = C("branches").document(branch_id).get()
        if not branch.exists or (channel_id and (branch.to_dict() or {}).get("channel_id") != channel_id):
            raise HTTPException(status_code=422, detail="Branch does not belong to this product's channel")
    if product.get("image_file_id"):
        return create_download(product["image_file_id"], u, allow_linked_product_image=True)
    if product.get("image_url"):
        return {"download_url": product["image_url"], "expires_in": None}
    raise HTTPException(status_code=404, detail="Product image not found")
