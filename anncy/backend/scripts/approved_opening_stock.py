"""One approved opening-stock batch; preview by default, --apply commits once.

Run from backend: .venv/Scripts/python.exe scripts/approved_opening_stock.py
The fixed approval and idempotency key prevent an interrupted run adding twice.
Valuation uses the existing product reference costs, explicitly marked estimated.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from app import domain as d
from app.config import settings
from app.core import get_db
from app.services import ledger as l

ACTOR = {"id": "maintenance:codex", "name": "Codex assisted maintenance", "active": True, "access_mode": "mvp"}
ACTION = "inventory.opening.confirmed"
REQUEST_KEY = "approved-opening-2026-11-18-root-stem-rose"


class OpeningLine(d.Input):
    product_id: d.Id
    product_name: str
    qty_milli: d.Quantity
    unit_cost_fils: d.Fils


class OpeningBatch(d.Input):
    warehouse_id: d.Id
    approval_reference: str
    valuation_basis: str
    items: list[OpeningLine]


PLAN = OpeningBatch(
    warehouse_id="4fe2526580cd4d1580f7877d3a240fb1",
    approval_reference="User confirmed: record 500 Root Stem and 200 Rose in Bhiwandi; received 2026-11-18",
    valuation_basis="Estimated opening book cost from existing product reference cost; not a supplier receipt",
    items=[
        OpeningLine(product_id="aJd5vVIL2o8T6twvp4Dv", product_name="Root Stem", qty_milli=500000, unit_cost_fils=100000),
        OpeningLine(product_id="n5mElJ3hDAyCxjMw4EC3", product_name="Rose", qty_milli=200000, unit_cost_fils=250000),
    ],
)


def record(work: l.Work, body: OpeningBatch):
    warehouse = work.warehouse(body.warehouse_id)
    if warehouse.get("name_en") != "Bhiwandi":
        raise HTTPException(409, "Warehouse identity changed; review the opening stock")
    for line in body.items:
        product = work.read("products", line.product_id, active=True)
        if product.get("name_en") != line.product_name or product.get("cost_fils") != line.unit_cost_fils:
            raise HTTPException(409, f"{line.product_name}: product identity/reference cost changed; review before applying")
        if work.read("inventory_balances", l.key(body.warehouse_id, line.product_id), required=False) is not None:
            raise HTTPException(409, f"{line.product_name}: inventory already exists; opening stock was not added")
    for index, line in enumerate(body.items):
        cost = d.rounded_ratio(line.qty_milli * line.unit_cost_fils, 1000)
        work.stock(body.warehouse_id, line.product_id, line.qty_milli, "approved_opening_stock", cost)
        work.source("adjustments", {
            "warehouse_id": body.warehouse_id, "product_id": line.product_id,
            "delta_milli": line.qty_milli, "unit_cost_fils": line.unit_cost_fils, "cost_fils": cost,
            "reason": body.approval_reference, "cost_is_manual_estimate": True,
            "valuation_basis": body.valuation_basis, "batch_id": work.id,
        }, f"{work.id}-{index:02d}")
    work.source("opening_stock_batches", body.model_dump(mode="json"))
    return {"id": work.id, "warehouse": "Bhiwandi", "quantities": {line.product_name: line.qty_milli // 1000 for line in body.items}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if settings.firebase_project_id != "anncy-flowers":
        raise SystemExit("Expected the approved anncy-flowers Firebase project")
    db = get_db()
    op_id = l.key(ACTOR["id"], ACTION, REQUEST_KEY)
    prior = db.collection("operations").document(op_id).get(timeout=15, retry=None)
    if prior.exists:
        print(json.dumps({"already_recorded": True, "result": prior.to_dict()["result"]}))
        return
    for line in PLAN.items:
        balance = db.collection("inventory_balances").document(l.key(PLAN.warehouse_id, line.product_id)).get(timeout=15, retry=None)
        moves = list(db.collection("inventory_moves").where("product_id", "==", line.product_id).limit(1).get(timeout=15, retry=None))
        if balance.exists or moves:
            raise SystemExit(f"{line.product_name}: existing inventory activity requires review; no opening batch was recorded")
    if not args.apply:
        print(json.dumps({"preview_only": True, "plan": PLAN.model_dump(mode="json")}, indent=2))
        return
    result = l.execute(ACTION, PLAN, ACTOR, REQUEST_KEY, record)
    verified = {}
    for line in PLAN.items:
        balance = db.collection("inventory_balances").document(l.key(PLAN.warehouse_id, line.product_id)).get(timeout=15, retry=None).to_dict()
        verified[line.product_name] = balance["qty_milli"] // 1000
    print(json.dumps({"recorded": result, "verified_current_quantities": verified}))


if __name__ == "__main__":
    main()
