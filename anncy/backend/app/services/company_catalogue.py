"""Create company catalogues and update their prices through the transaction log."""
from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Annotated

from fastapi import HTTPException
from pydantic import Field, model_serializer, model_validator

from .. import domain as d, pos_catalogue


def normalized_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class CompanyProduct(d.Input):
    name_en: str = Field(min_length=1, max_length=150)
    name_ar: str = Field(default="", max_length=150)
    barcode: str = Field(default="", max_length=100)
    sale_price_fils: d.Fils


class CompanyCreate(d.Input):
    name_en: str = Field(default="", max_length=200)
    name_ar: str = Field(default="", max_length=200)
    prefix: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9]{0,11}$")] | None = None
    products: list[CompanyProduct] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_products(self):
        if not self.name_en and not self.name_ar:
            raise ValueError("Enter an English or Arabic company name")
        if any(name and len(name) < 2 for name in (self.name_en, self.name_ar)):
            raise ValueError("Company names must contain at least two characters")
        names = [normalized_name(product.name_en) for product in self.products]
        barcodes = [product.barcode for product in self.products if product.barcode]
        if len(set(names)) != len(names):
            raise ValueError("Combine duplicate product names in this company")
        if len(set(barcodes)) != len(barcodes):
            raise ValueError("Product barcodes must be unique within this company")
        return self


class CompanyProductNameChange(d.Input):
    expected_name_en: str = Field(max_length=150)
    expected_name_ar: str = Field(max_length=150)
    name_en: str = Field(min_length=1, max_length=150)
    name_ar: str = Field(max_length=150)


class CompanyPriceChange(d.Input):
    product_id: d.Id
    expected_price_fils: d.Fils
    sale_price_fils: d.Fils
    names: CompanyProductNameChange | None = None

    @model_serializer(mode="wrap")
    def serialize_changes(self, handler):
        data = handler(self)
        # Preserve request hashes for price-only edits queued before names were editable.
        if self.names is None:
            data.pop("names", None)
        return data


class CompanyPrices(d.Input):
    products: list[CompanyPriceChange] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def distinct_products(self):
        if len({product.product_id for product in self.products}) != len(self.products):
            raise ValueError("Combine duplicate product price changes")
        return self


def update_prices(ident: str):
    def save(work, body: CompanyPrices):
        company = pos_catalogue.customer(ident, db=work.db, transaction=work.tx)
        if not company:
            raise HTTPException(404, "Company catalogue not found")
        stored = work.read("pos_company_catalogues", ident, required=False)
        products = {product["id"]: product for product in company["products"]}
        changes = []
        renamed = set()
        for change in body.products:
            product = products.get(change.product_id)
            if product is None:
                raise HTTPException(422, "Product does not belong to this company")
            if product["sale_price_fils"] != change.expected_price_fils:
                raise HTTPException(409, "A product price changed. Reload prices and review your changes before saving.")
            entry = {"product_id": change.product_id, "name_en": product["name_en"],
                     "previous_price_fils": product["sale_price_fils"], "sale_price_fils": change.sale_price_fils}
            if names := change.names:
                old_en, old_ar = product["name_en"].strip(), (product.get("name_ar") or "").strip()
                if (old_en, old_ar) != (names.expected_name_en, names.expected_name_ar):
                    raise HTTPException(409, "A product name changed. Reload the catalogue before saving.")
                new_name = normalized_name(names.name_en)
                if new_name != normalized_name(old_en):
                    renamed.add(new_name)
                entry.update(previous_name_en=product["name_en"], previous_name_ar=product.get("name_ar") or "",
                             name_en=names.name_en, name_ar=names.name_ar)
                product.update(name_en=names.name_en, name_ar=names.name_ar)
            product["sale_price_fils"] = change.sale_price_fils
            changes.append(entry)
        if renamed:
            counts = Counter(normalized_name(product["name_en"]) for product in products.values())
            if any(counts[name] > 1 for name in renamed):
                raise HTTPException(422, "Product names in English must be unique within this company")
        work.put("pos_company_catalogues", ident, {
            **(stored or {field: value for field, value in company.items() if field != "id"}),
            "products": company["products"], "updated_at": work.now, "updated_by": work.actor["id"],
        })
        work.source("pos_company_price_changes", {"customer_id": ident, "products": changes})
        return company
    return save


def create_company(work, body: CompanyCreate):
    from .ledger import key
    from .invoice_prefixes import available, company_initials, reserve

    name = normalized_name(body.name_en)
    if any(normalized_name(row["name_en"]) == name for row in pos_catalogue.CUSTOMERS):
        raise HTTPException(409, "A company with this name already exists")
    name_key = key(name)
    if work.read("pos_company_names", name_key, required=False):
        raise HTTPException(409, "A company with this name already exists")
    # Protect existing customer records predating the current company catalogue.
    existing_names = work.tx.get(work.db.collection("customers").where("name_en", "==", body.name_en).limit(1))
    if any(existing_names):
        raise HTTPException(409, "A company with this name already exists")

    ident = f"anncy-company-{work.id[:24]}"
    if work.read("customers", ident, required=False) or work.read("pos_company_catalogues", ident, required=False):
        raise HTTPException(409, "Company identifier already exists; reload and retry")
    reserved = {row["prefix"] for row in pos_catalogue.CUSTOMERS} | {"POS"}
    if body.prefix:
        prefix = body.prefix.upper()
        if prefix in reserved:
            raise HTTPException(409, "Prefix is reserved by another company")
    else:
        base = company_initials(body.name_en)
        prefix = next((candidate for number in range(1, 101)
                       if (candidate := base if number == 1 else f"{base}{number}") not in reserved
                       and available(work, candidate, ident)), None)
        if not prefix:
            raise HTTPException(409, "Could not allocate a company prefix; enter a unique prefix")
    prefix = reserve(work, ident, body.name_en, prefix, None)
    products = [{"id": f"{ident}-p{index + 1:03d}", **product.model_dump(), "unit": "piece"}
                for index, product in enumerate(body.products)]
    company = {"name_en": body.name_en, "name_ar": body.name_ar, "prefix": prefix,
               "products": products, "discount_bps": 0, "active": True, "channel_id": pos_catalogue.CHANNEL_ID}
    work.source("pos_company_catalogues", company, ident)
    work.source("customers", {field: value for field, value in company.items() if field != "products"}, ident)
    work.put("pos_company_names", name_key, {"customer_id": ident, "name_en": body.name_en})
    return {"id": ident, **company}
