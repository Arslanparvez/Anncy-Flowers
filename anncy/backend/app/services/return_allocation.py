"""Return availability and cumulative credit against immutable company sales."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from .. import domain as d, pos_catalogue
from ..core import can_use

SOURCE_LIMIT = 10000
KUWAIT = timezone(timedelta(hours=3))


def stamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            value = None
    if not isinstance(value, datetime):
        raise HTTPException(409, "Invoice has no valid timestamp; review it before returning goods")
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def candidates(db, customer_id, on_date, actor=None, work=None):
    if not pos_catalogue.customer(customer_id, db=db):
        raise HTTPException(404, "Customer/company not found")
    query = db.collection("invoices").where("customer_id", "==", customer_id).limit(SOURCE_LIMIT + 1)
    snapshots = list(work.tx.get(query) if work else query.stream())
    if len(snapshots) > SOURCE_LIMIT:
        raise HTTPException(422, "Company has more than 10000 invoices; a complete return review is required")
    result = []
    for snapshot in snapshots:
        invoice = snapshot.to_dict() or {}
        if (invoice.get("schema_version") != 2 or invoice.get("inventory_tracked") is not False
                or invoice.get("channel_id") != pos_catalogue.CHANNEL_ID
                or invoice.get("status", "active") != "active"):
            continue
        if actor and not can_use(actor, invoice.get("channel_id"), invoice.get("branch_id")):
            continue
        created = stamp(invoice.get("created_at"))
        if created.astimezone(KUWAIT).date() > on_date:
            continue
        if work:
            work.reads[("invoices", snapshot.id)] = invoice
            state = work.read("invoice_state", snapshot.id)
        else:
            state_snapshot = db.collection("invoice_state").document(snapshot.id).get()
            if not state_snapshot.exists:
                raise HTTPException(409, "Invoice has no return state; review it before returning goods")
            state = state_snapshot.to_dict()
        if state.get("cancelled"):
            continue
        result.append({"id": snapshot.id, "invoice": invoice, "state": state, "stamp": created})
    result.sort(key=lambda row: (row["stamp"], row["id"]))
    return result


def available_line(line, state):
    prior = state.get("returned", {}).get(line["product_id"], {})
    quantity = line.get("qty_milli")
    total = line.get("total_fils")
    returned_quantity, returned_refund = prior.get("qty_milli", 0), prior.get("refund_fils", 0)
    if (type(quantity) is not int or quantity <= 0 or quantity % 1000 or type(total) is not int or total < 0
            or type(returned_quantity) is not int or returned_quantity < 0 or returned_quantity % 1000
            or returned_quantity > quantity or type(returned_refund) is not int or returned_refund < 0
            or returned_refund > total):
        raise HTTPException(409, "Invoice quantities or return credit need review before returning goods")
    if returned_refund != d.rounded_ratio(total * returned_quantity, quantity):
        raise HTTPException(409, "Invoice return credit is inconsistent; review it before returning goods")
    return {"qty_milli": quantity, "total_fils": total,
            "returned_qty_milli": returned_quantity, "returned_refund_fils": returned_refund,
            "remaining_milli": quantity - returned_quantity}


def availability(db, customer_id, on_date, actor=None):
    today = datetime.now(KUWAIT).date()
    if on_date > today:
        raise HTTPException(422, "Return date cannot be in the future")
    products = {}
    for candidate in candidates(db, customer_id, on_date, actor=actor):
        invoice = candidate["invoice"]
        for line in invoice.get("lines", []):
            available = available_line(line, candidate["state"])
            product = products.setdefault(line["product_id"], {
                "product_id": line["product_id"], "name_en": line["name_en"],
                "name_ar": line.get("name_ar", ""), "barcode": line.get("barcode", ""),
                "qty_milli": 0, "remaining_milli": 0, "allocations": [],
            })
            product["qty_milli"] += available["qty_milli"]
            product["remaining_milli"] += available["remaining_milli"]
            if available["remaining_milli"]:
                product["allocations"].append({"invoice_id": candidate["id"], "invoice_number": invoice["number"], **available})
    return {"customer_id": customer_id, "date": on_date.isoformat(),
            "items": [row for row in products.values() if row["remaining_milli"]]}
