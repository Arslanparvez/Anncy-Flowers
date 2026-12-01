from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.demo_store import MemoryDB, atomic
from app.services import ledger as l
from scripts.approved_opening_stock import ACTION, ACTOR, PLAN, REQUEST_KEY, record


def prepared(monkeypatch):
    db = MemoryDB()
    db.collection("warehouses").document(PLAN.warehouse_id).set({"name_en": "Bhiwandi", "active": True})
    for line in PLAN.items:
        db.collection("products").document(line.product_id).set({"name_en": line.product_name, "cost_fils": line.unit_cost_fils, "unit": str(line.qty_milli // 1000), "active": True})
    monkeypatch.setattr(l, "get_db", lambda: db)
    monkeypatch.setattr(l, "atomic", atomic)
    return db


def test_approved_opening_is_atomic_audited_and_retry_safe(monkeypatch):
    db = prepared(monkeypatch)
    result = l.execute(ACTION, PLAN, ACTOR, REQUEST_KEY, record)
    before = deepcopy(db.data)
    assert l.execute(ACTION, PLAN, ACTOR, REQUEST_KEY, record) == result
    assert db.data == before
    for line in PLAN.items:
        balance = db.data["inventory_balances/" + l.key(PLAN.warehouse_id, line.product_id)]
        assert balance["qty_milli"] == line.qty_milli
        assert balance["value_fils"] == line.qty_milli * line.unit_cost_fils // 1000
    assert len(list(db.collection("inventory_moves").stream())) == 2
    assert len(list(db.collection("adjustments").stream())) == 2
    assert db.data["audit_logs/" + result["id"]]["actor_uid"] == "maintenance:codex"
    assert all(row.to_dict()["cost_is_manual_estimate"] for row in db.collection("adjustments").stream())


def test_existing_stock_or_changed_cost_blocks_entire_opening_batch(monkeypatch):
    db = prepared(monkeypatch)
    second = PLAN.items[1]
    db.collection("inventory_balances").document(l.key(PLAN.warehouse_id, second.product_id)).set({"qty_milli": 1, "value_fils": 0})
    before = deepcopy(db.data)
    with pytest.raises(HTTPException, match="inventory already exists"):
        l.execute(ACTION, PLAN, ACTOR, REQUEST_KEY, record)
    assert db.data == before
    db.data.pop("inventory_balances/" + l.key(PLAN.warehouse_id, second.product_id))
    db.collection("products").document(second.product_id).update({"cost_fils": second.unit_cost_fils + 1})
    before = deepcopy(db.data)
    with pytest.raises(HTTPException, match="reference cost changed"):
        l.execute(ACTION, PLAN, ACTOR, REQUEST_KEY, record)
    assert db.data == before
