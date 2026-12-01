"""MVP configuration and fixed price lists; future role fields do not gate work."""
from __future__ import annotations

import uuid
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, field_validator
from .. import domain as d
from ..core import current_user, get_db
from ..services.ledger import execute, key
from ..services.invoice_prefixes import reserve as reserve_invoice_prefix

router = APIRouter(tags=["configuration"])


class Entity(d.Input):
    name_en: str = Field(min_length=1, max_length=120)
    name_ar: str = Field(default="", max_length=120)
    active: bool = True


class Customer(Entity):
    prefix: str | None = Field(default=None, min_length=1, max_length=12, pattern=r"^[A-Za-z][A-Za-z0-9]*$")

    @field_validator("prefix", mode="before")
    @classmethod
    def blank_prefix_is_automatic(cls, value):
        return None if isinstance(value, str) and not value.strip() else value


class Channel(Entity):
    group: Literal["wholesale", "direct", "online"]
    commission_bps: int = Field(default=0, ge=0, le=10000, strict=True)


class Branch(Entity):
    channel_id: d.Id
    warehouse_id: d.Id


class Price(d.Input):
    product_id: d.Id
    scope: Literal["customer", "channel"]
    scope_id: d.Id
    price_fils: d.Fils
    active: bool = True


def save_entity(collection, ident, body, user):
    def save(work, value):
        existing = work.read(collection, ident, required=False)
        data = value.model_dump()
        if collection == "customers":
            data["prefix"] = reserve_invoice_prefix(work, ident, data["name_en"], data.get("prefix"), existing)
        if collection == "branches":
            work.read("channels", data["channel_id"], active=True)
            work.warehouse(data["warehouse_id"])
            if existing and existing["channel_id"] != data["channel_id"]:
                raise HTTPException(409, "Create a new branch to change its sales channel")
        if collection == "channels" and existing and existing["group"] != data["group"]:
            raise HTTPException(409, "Sales group is immutable; create a new channel")
        work.source(collection, {**(existing or {}), **data, "updated_by": user["id"]}, ident)
        return {"id": ident, "prefix": data["prefix"]} if collection == "customers" else {"id": ident}
    return execute(f"{collection}.save", body, user, uuid.uuid4().hex, save)


@router.get("/channels")
@router.get("/branches")
@router.get("/customers")
@router.get("/warehouses")
@router.get("/suppliers")
@router.get("/price-lists")
def entities(request: Request, channel_id: d.Id | None = None, user=Depends(current_user)):
    del user
    collection = request.url.path.strip("/").replace("-", "_")
    snapshots = list(get_db().collection(collection).limit(1001).stream())
    if len(snapshots) > 1000:
        raise HTTPException(422, "Catalogue exceeds MVP limit; use export")
    result = [{"id": row.id, **row.to_dict()} for row in snapshots]
    if collection == "branches" and channel_id:
        result = [row for row in result if row.get("channel_id") == channel_id]
    if collection == "suppliers":
        for row in result:
            balance = get_db().collection("supplier_balances").document(row["id"]).get().to_dict() or {}
            row["outstanding_fils"] = balance.get("outstanding_fils", 0)
    return result


@router.post("/customers", status_code=201)
def customer(body: Customer, user=Depends(current_user)):
    return save_entity("customers", uuid.uuid4().hex, body, user)


@router.put("/customers/{ident}")
def edit_customer(ident: d.Id, body: Customer, user=Depends(current_user)):
    return save_entity("customers", ident, body, user)


@router.post("/warehouses", status_code=201)
def warehouse(body: Entity, user=Depends(current_user)):
    return save_entity("warehouses", uuid.uuid4().hex, body, user)


@router.put("/warehouses/{ident}")
def edit_warehouse(ident: d.Id, body: Entity, user=Depends(current_user)):
    return save_entity("warehouses", ident, body, user)


@router.post("/suppliers", status_code=201)
def supplier(body: Entity, user=Depends(current_user)):
    return save_entity("suppliers", uuid.uuid4().hex, body, user)


@router.put("/suppliers/{ident}")
def edit_supplier(ident: d.Id, body: Entity, user=Depends(current_user)):
    return save_entity("suppliers", ident, body, user)


@router.post("/channels", status_code=201)
def channel(body: Channel, user=Depends(current_user)):
    return save_entity("channels", uuid.uuid4().hex, body, user)


@router.put("/channels/{ident}")
def edit_channel(ident: d.Id, body: Channel, user=Depends(current_user)):
    return save_entity("channels", ident, body, user)


@router.post("/branches", status_code=201)
def branch(body: Branch, user=Depends(current_user)):
    return save_entity("branches", uuid.uuid4().hex, body, user)


@router.put("/branches/{ident}")
def edit_branch(ident: d.Id, body: Branch, user=Depends(current_user)):
    return save_entity("branches", ident, body, user)


@router.post("/price-lists")
def save_price(body: Price, user=Depends(current_user)):
    def save(work, value):
        work.read("products", value.product_id, active=True)
        work.read("customers" if value.scope == "customer" else "channels", value.scope_id, active=True)
        ident = key(value.scope, value.scope_id, value.product_id)
        work.source("price_lists", value.model_dump(), ident)
        return {"id": ident}
    return execute("price.save", body, user, uuid.uuid4().hex, save)


@router.get("/boms/{product_id}")
def get_bom(product_id: d.Id, user=Depends(current_user)):
    del user
    return get_db().collection("boms").document(product_id).get().to_dict() or {"components": []}


@router.put("/boms/{product_id}")
def save_bom(product_id: d.Id, body: d.Bom, user=Depends(current_user)):
    def save(work, value):
        product = work.read("products", product_id, active=True)
        previous = work.read("boms", product_id, required=False) or {}
        if product.get("kind") != "finished" or len({line.material_id for line in value.components}) != len(value.components):
            raise HTTPException(422, "Select a finished product and distinct raw components")
        for line in value.components:
            if line.material_id == product_id or work.read("products", line.material_id, active=True).get("kind") != "raw":
                raise HTTPException(422, "BOM components must be distinct raw materials")
        work.source("boms", {**value.model_dump(), "version": previous.get("version", 0) + 1}, product_id)
        return {"id": product_id}
    return execute("bom.save", body, user, uuid.uuid4().hex, save)
