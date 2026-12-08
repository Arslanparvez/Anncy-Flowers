"""Create company catalogues and update their products through the transaction log."""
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


class CompanyProductRemoval(d.Input):
    product_id: d.Id
    expected_name_en: str = Field(max_length=150)
    expected_name_ar: str = Field(max_length=150)
    expected_price_fils: d.Fils


class CompanyPrices(d.Input):
    products: list[CompanyPriceChange] = Field(default_factory=list, max_length=100)
    additions: list[CompanyProduct] = Field(default_factory=list, max_length=100)
    deletions: list[CompanyProductRemoval] = Field(default_factory=list, max_length=100)

    @model_serializer(mode="wrap")
    def serialize_changes(self, handler):
        data = handler(self)
        # Keep the original request hash for in-flight edits from earlier versions.
        for field in ("additions", "deletions"):
            if not data.get(field):
                data.pop(field, None)
        return data

    @model_validator(mode="after")
    def distinct_products(self):
        if not (self.products or self.additions or self.deletions):
            raise ValueError("Change at least one product before saving")
        changed_ids = [product.product_id for product in (*self.products, *self.deletions)]
        if len(set(changed_ids)) != len(changed_ids):
            raise ValueError("Apply only one change or deletion per product")
        return self


def product_names(product):
    return product["name_en"].strip(), (product.get("name_ar") or "").strip()


def update_prices(ident: str):
    def save(work, body: CompanyPrices):
        company = pos_catalogue.customer(ident, db=work.db, transaction=work.tx)
        if not company:
            raise HTTPException(404, "Company catalogue not found")
        stored = work.read("pos_company_catalogues", ident, required=False)
        products = {product["id"]: product for product in company["products"]}
        removed = []
        for deletion in body.deletions:
            product = products.get(deletion.product_id)
            if (product is None or product["sale_price_fils"] != deletion.expected_price_fils
                    or product_names(product) != (deletion.expected_name_en, deletion.expected_name_ar)):
                raise HTTPException(409, "A product changed. Reload the catalogue before deleting it.")
            removed.append(products.pop(deletion.product_id))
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
                old_en, old_ar = product_names(product)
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
        added = []
        if body.additions and len(products) + len(body.additions) > 100:
            raise HTTPException(422, "A company catalogue supports up to 100 products")
        barcodes = {product.get("barcode") for product in products.values()}
        for index, addition in enumerate(body.additions, start=1):
            if addition.barcode and addition.barcode in barcodes:
                raise HTTPException(422, "Product barcodes must be unique within this company")
            product_id = f"product-{work.id[:24]}-{index:03d}"
            product = {"id": product_id, **addition.model_dump(), "unit": "piece"}
            barcodes.add(addition.barcode)
            renamed.add(normalized_name(addition.name_en))
            products[product_id] = product
            added.append(product)
        if renamed:
            counts = Counter(normalized_name(product["name_en"]) for product in products.values())
            if any(counts[name] > 1 for name in renamed):
                raise HTTPException(422, "Product names in English must be unique within this company")
        company["products"] = list(products.values())
        work.put("pos_company_catalogues", ident, {
            **(stored or {field: value for field, value in company.items() if field != "id"}),
            "products": company["products"], "updated_at": work.now, "updated_by": work.actor["id"],
        })
        audit = {"customer_id": ident, "products": changes}
        if added:
            audit["added_products"] = added
        if removed:
            audit["removed_products"] = removed
        work.source("pos_company_price_changes", audit)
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
