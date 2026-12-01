from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import products


def product_payload(**overrides):
    payload = {
        "name_en": "Rose bouquet",
        "name_ar": "باقة ورد",
        "barcode": "001234567890",
        "channel_id": "channel-1",
        "branch_ids": [],
        "price": 12.5,
        "cost": 4.25,
        "category": "Bouquets",
        "unit": "pcs",
    }
    payload.update(overrides)
    return payload


def test_product_barcode_is_numeric_and_preserves_leading_zeroes():
    valid = products.ProductIn(**product_payload())
    assert valid.barcode == "001234567890"
    with pytest.raises(ValidationError):
        products.ProductIn(**product_payload(barcode="12A456"))


def test_product_requires_nonnegative_prices_and_branch_list():
    with pytest.raises(ValidationError):
        products.ProductIn(**product_payload(price=-0.001))
    valid = products.ProductIn(**product_payload())
    assert valid.branch_ids == []


def test_product_patch_rejects_non_numeric_barcodes():
    with pytest.raises(ValidationError):
        products.ProductPatch(barcode="flower-42")


class BranchSnapshot:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


class BranchDocument:
    def __init__(self, data):
        self.data = data

    def get(self):
        return BranchSnapshot(self.data)


class BranchCollection:
    def __init__(self, records):
        self.records = records

    def document(self, branch_id):
        return BranchDocument(self.records.get(branch_id))


def test_product_branch_assignments_must_be_active_and_in_same_channel(monkeypatch):
    branches = BranchCollection({
        "branch-a": {"channel_id": "channel-1", "active": True},
        "branch-b": {"channel_id": "channel-2", "active": True},
        "branch-c": {"channel_id": "channel-1", "active": False},
    })
    monkeypatch.setattr(products, "C", lambda collection: branches if collection == "branches" else None)

    products._validate_branch_assignments("channel-1", ["branch-a"])
    with pytest.raises(HTTPException) as wrong_channel:
        products._validate_branch_assignments("channel-1", ["branch-b"])
    assert wrong_channel.value.status_code == 422
    with pytest.raises(HTTPException) as inactive:
        products._validate_branch_assignments("channel-1", ["branch-c"])
    assert inactive.value.status_code == 422
