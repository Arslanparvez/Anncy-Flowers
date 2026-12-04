"""Database-backed customer branches for the stock-free Anncy register."""
from fastapi import HTTPException

from .. import pos_catalogue

COLLECTION = "pos_customer_branches"


def customer_branches(customer_id, db):
    if not pos_catalogue.customer(customer_id, db=db):
        raise HTTPException(404, "Customer not found")
    rows = list(db.collection(COLLECTION).where("customer_id", "==", customer_id).limit(1001).stream())
    if len(rows) > 1000:
        raise HTTPException(422, "Customer has more than 1000 branches; contact support")
    branches = [{**row.to_dict(), "id": row.id} for row in rows if row.to_dict().get("active", True)]
    branches.sort(key=lambda row: (row.get("sort_order", 1000000), row.get("name_en", "").casefold(), row["id"]))
    return [{field: row.get(field, "") for field in ("id", "customer_id", "name_en", "name_ar")}
            for row in branches]


def seed_customer_branches(db, *, apply=False):
    """Insert missing seed records atomically; retain saved names and active flags."""
    from . import ledger

    def seed(transaction):
        missing = []
        counts = {}
        for customer_id, branches in pos_catalogue.CUSTOMER_BRANCHES.items():
            counts[customer_id] = len(branches)
            for order, branch in enumerate(branches):
                ref = db.collection(COLLECTION).document(branch["id"])
                snapshot = ref.get(transaction=transaction)
                if snapshot.exists:
                    if snapshot.to_dict().get("customer_id") != customer_id:
                        raise HTTPException(409, f"Branch {branch['id']} belongs to another customer")
                    continue
                missing.append((ref, {**branch, "customer_id": customer_id, "active": True,
                                      "sort_order": order, "schema_version": 2}))
        if apply:
            for ref, data in missing:
                transaction.set(ref, data)
        return {"applied": apply, "created": len(missing) if apply else 0,
                "missing": len(missing), "existing": sum(counts.values()) - len(missing),
                "customers": counts}

    return ledger.atomic(db, seed) if apply else seed(None)
