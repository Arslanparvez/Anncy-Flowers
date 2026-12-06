"""Database-backed customer branches for the stock-free Anncy register."""
from fastapi import HTTPException

from .. import domain as d, pos_catalogue

COLLECTION = "pos_customer_branches"


def customer_branches(customer_id, db):
    if not pos_catalogue.customer(customer_id, db=db):
        raise HTTPException(404, "Customer not found")
    rows = list(db.collection(COLLECTION).where("customer_id", "==", customer_id).limit(1001).stream())
    if len(rows) > 1000:
        raise HTTPException(422, "Customer has more than 1000 branches; contact support")
    branches = [{**row.to_dict(), "id": row.id} for row in rows if row.to_dict().get("active", True)]
    branches.sort(key=lambda row: (row.get("sort_order", 1000000), row.get("name_en", "").casefold(), row["id"]))
    return [_branch_view(row["id"], row) for row in branches]


def _branch_view(ident, row):
    result = {"id": ident, **{field: row.get(field, "") for field in ("customer_id", "name_en", "name_ar")}}
    if "revision" in row:
        result["revision"] = row["revision"]
    return result


def _change_company_branches(work, customer_id):
    if not pos_catalogue.customer(customer_id, db=work.db, transaction=work.tx):
        raise HTTPException(404, "Customer not found")
    # Serialize updates for this company so even an empty directory cannot acquire duplicate names.
    work.read("pos_customer_branch_state", customer_id, required=False)
    work.put("pos_customer_branch_state", customer_id, {"updated_at": work.now})


def _names(work, customer_id, body, branch_id=None):
    name_en = " ".join((body.name_en or body.name_ar).split())
    name_ar = " ".join(body.name_ar.split())
    query = work.db.collection(COLLECTION).where("customer_id", "==", customer_id).limit(1001)
    rows = list(work.tx.get(query))
    if len(rows) >= 1000 and not branch_id:
        raise HTTPException(422, "This company has reached its branch record limit")
    for snapshot in rows:
        row = snapshot.to_dict()
        if (snapshot.id != branch_id and row.get("active", True)
                and " ".join(row.get("name_en", "").split()).casefold() == name_en.casefold()):
            raise HTTPException(409, "This company already has a branch with that name")
    return {"name_en": name_en, "name_ar": name_ar}


def _active_branch(work, customer_id, branch_id, expected_revision):
    branch = work.read(COLLECTION, branch_id, required=False)
    if not branch or branch.get("customer_id") != customer_id or branch.get("active") is False:
        raise HTTPException(404, "Active branch not found for this company")
    if branch.get("revision", 0) != expected_revision:
        raise HTTPException(409, "This branch has changed. Reload the branch list to make another change.")
    return branch


def add_branch(customer_id):
    def run(work, body: d.CustomerBranchName):
        _change_company_branches(work, customer_id)
        ident = f"branch-{work.id[:24]}"
        record = work.source(COLLECTION, {"customer_id": customer_id, **_names(work, customer_id, body),
                                          "active": True, "revision": 0}, ident)
        return _branch_view(ident, record)
    return run


def edit_branch(customer_id, branch_id):
    def run(work, body: d.CustomerBranchEdit):
        _change_company_branches(work, customer_id)
        branch = _active_branch(work, customer_id, branch_id, body.expected_revision)
        updated = {**branch, **_names(work, customer_id, body, branch_id), "revision": body.expected_revision + 1,
                   "updated_at": work.now, "updated_by": work.actor["id"]}
        work.put(COLLECTION, branch_id, updated)
        return _branch_view(branch_id, updated)
    return run


def delete_branch(customer_id, branch_id):
    def run(work, body: d.RecordRevision):
        _change_company_branches(work, customer_id)
        branch = _active_branch(work, customer_id, branch_id, body.expected_revision)
        work.put(COLLECTION, branch_id, {**branch, "active": False, "revision": body.expected_revision + 1,
                                        "updated_at": work.now, "updated_by": work.actor["id"]})
        return {"id": branch_id}
    return run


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
