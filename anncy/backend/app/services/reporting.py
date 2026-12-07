"""Reconciled source totals in integer fils; business dates are Kuwait dates."""
from datetime import date, datetime, time, timedelta, timezone
from fastapi import HTTPException
from ..core import get_db

KUWAIT = timezone(timedelta(hours=3))


def bounds(start, end):
    if end < start or (end - start).days > 366:
        raise HTTPException(422, "Select a valid date range of at most 366 days")
    return (datetime.combine(start, time.min, KUWAIT).astimezone(timezone.utc),
            datetime.combine(end + timedelta(days=1), time.min, KUWAIT).astimezone(timezone.utc))


def source_query(collection, start, end, field="created_at"):
    lower, upper = bounds(start, end)
    if field == "date":
        lower, upper = start.isoformat(), (end + timedelta(days=1)).isoformat()
    return get_db().collection(collection).where(field, ">=", lower).where(field, "<", upper)


def read_sources(collection, start, end, field="created_at"):
    rows = list(source_query(collection, start, end, field).limit(10001).stream())
    if len(rows) > 10000:
        raise HTTPException(422, "Report exceeds 10000 records; select a shorter period")
    result = [{"id": row.id, **row.to_dict()} for row in rows]
    if any(row.get("schema_version") != 2 for row in result):
        raise HTTPException(409, "Legacy records require migration before financial reporting")
    return result


def cash_sell_month_report(db, lower, upper, include_items):
    query = db.collection("invoices").where("created_at", ">=", lower).where("created_at", "<", upper)
    query = query.order_by("created_at", direction="DESCENDING").order_by("__name__", direction="DESCENDING")
    invoices = {}
    fields = ["cash_sell", "status", "total_fils", "cash_sell_photo_file_id"]
    for snapshot in query.select(fields).stream():
        invoice = snapshot.to_dict()
        if invoice.get("cash_sell") is True and invoice.get("status", "active") == "active":
            invoices[snapshot.id] = invoice
    if invoices:
        states = db.collection("invoice_state")
        refs = [states.document(ident) for ident in invoices]
        for snapshot in db.get_all(refs, field_paths=["cancelled", "deleted"]):
            state = snapshot.to_dict() or {}
            if state.get("cancelled") or state.get("deleted"):
                invoices.pop(snapshot.id)

    report = {}
    if include_items and invoices:
        collection = db.collection("invoices")
        refs = [collection.document(ident) for ident in invoices]
        lines = {snapshot.id: snapshot.to_dict()["lines"]
                 for snapshot in db.get_all(refs, field_paths=["lines"]) if snapshot.exists}
        invoices = {ident: invoice for ident, invoice in invoices.items() if ident in lines}
        report["invoices"] = [{
            "id": ident, "has_photo": bool(invoice.get("cash_sell_photo_file_id")),
            "items": [{"description": line["name_en"], "amount_fils": line["total_fils"]} for line in lines[ident]],
        } for ident, invoice in invoices.items()]
    elif include_items:
        report["invoices"] = []
    return {**report, "total_fils": sum(invoice["total_fils"] for invoice in invoices.values())}


def summarize(invoices, cancellations, returns, expenses, damage):
    def total(records, field):
        return sum(record.get(field, 0) for record in records)
    gross = total(invoices, "subtotal_fils") - total(cancellations, "subtotal_fils")
    discounts = total(invoices, "discount_fils") - total(cancellations, "discount_fils")
    refunds = total(returns, "refund_fils")
    commissions = total(invoices, "commission_fils") - total(cancellations, "commission_fils")
    cogs = total(invoices, "cost_fils") - total(cancellations, "cost_fils") - total([row for row in returns if row["condition"] == "good"], "cost_fils")
    damage_loss = total([row for row in damage if not row.get("from_return")], "cost_fils")
    operating = total(expenses, "amount_fils")
    net = gross - discounts - refunds
    return {"gross_fils": gross, "discounts_fils": discounts, "returns_fils": refunds,
            "good_returns_fils": total([row for row in returns if row["condition"] == "good"], "refund_fils"),
            "damaged_returns_fils": total([row for row in returns if row["condition"] == "damaged"], "refund_fils"),
            "commissions_fils": commissions, "net_sales_fils": net, "net_revenue_fils": net - commissions,
            "cogs_fils": cogs, "expenses_fils": operating, "damage_loss_fils": damage_loss,
            "gross_profit_fils": net - cogs, "net_profit_fils": net - commissions - cogs - operating - damage_loss,
            "invoice_count": len(invoices), "cancelled_count": len(cancellations), "return_count": len(returns),
            "unlinked_return_count": sum(bool(row.get("unlinked")) for row in returns),
            "damaged_count": len(damage)}


def report(start, end, channel_id=None, branch_id=None):
    def in_scope(record):
        return (not channel_id or record.get("channel_id") == channel_id) and (not branch_id or record.get("branch_id") == branch_id)
    invoices = [row for row in read_sources("invoices", start, end) if in_scope(row)]
    cancellations = [row for row in read_sources("cancellations", start, end) if in_scope(row)]
    returns = [row for row in read_sources("returns", start, end, "at") if in_scope(row)]
    # Expenses and warehouse loss are company-wide; do not allocate them to branches arbitrarily.
    scoped = bool(channel_id or branch_id)
    expenses = [] if scoped else read_sources("expenses", start, end, "date")
    damage = [] if scoped else read_sources("damaged_stock", start, end)
    totals = summarize(invoices, cancellations, returns, expenses, damage)
    if scoped:
        for field in ("expenses_fils", "damage_loss_fils", "net_profit_fils"):
            totals[field] = None
    by_group = {}
    for group in ("wholesale", "direct", "online"):
        by_group[group] = summarize(*[[row for row in records if row.get("group") == group] for records in (invoices, cancellations, returns)], [], [])
    by_channel, by_branch = {}, {}
    for field, target in (("channel_id", by_channel), ("branch_id", by_branch)):
        ids = {row[field] for rows in (invoices, cancellations, returns) for row in rows}
        for ident in ids:
            target[ident] = summarize(*[[row for row in rows if row[field] == ident] for rows in (invoices, cancellations, returns)], [], [])
    transactions = []
    for kind, records in (("sale", invoices), ("cancellation", cancellations), ("return", returns), ("expense", expenses), ("damage", damage)):
        for row in records:
            amount = row.get("total_fils", row.get("refund_fils", row.get("amount_fils", row.get("cost_fils", 0))))
            transactions.append({"id": row["id"], "kind": kind, "number": row.get("number", row.get("invoice_number", "")),
                                 "invoice_id": row["id"] if kind == "sale" else row.get("invoice_id"),
                                 "at": row.get("created_at"), "branch_id": row.get("branch_id"),
                                 "amount_fils": -amount if kind in {"return", "cancellation"} else amount})
    return {"start_date": start.isoformat(), "end_date": end.isoformat(), **totals,
            "by_group": by_group, "by_channel": by_channel, "by_branch": by_branch,
            "transactions": transactions, "scope": "branch/channel" if scoped else "company",
            "commission_policy": "Commission retained on returns pending confirmed platform settlement"}


def trend(period, anchor):
    points = []
    if period == "day":
        start = anchor - timedelta(days=6)
        ranges = [(start + timedelta(days=n), start + timedelta(days=n)) for n in range(7)]
    elif period == "week":
        start = anchor - timedelta(days=anchor.weekday(), weeks=6)
        ranges = [(start + timedelta(weeks=n), start + timedelta(weeks=n, days=6)) for n in range(7)]
    else:
        cursor = anchor.replace(day=1)
        for _ in range(11):
            cursor = (cursor - timedelta(days=1)).replace(day=1)
        ranges = []
        for _ in range(12):
            next_month = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
            ranges.append((cursor, next_month - timedelta(days=1)))
            cursor = next_month
    for start, end in ranges:
        total = 0
        for collection, field, sign in (("invoices", "total_fils", 1), ("cancellations", "total_fils", -1), ("returns", "refund_fils", -1)):
            query = source_query(collection, start, end, "at" if collection == "returns" else "created_at").sum(field, alias="amount")
            result = query.get()
            total += int(result[0][0].value or 0) * sign
        points.append({"date": start.isoformat(), "end_date": end.isoformat(), "label": start.strftime("%d %b" if period != "month" else "%b %y"), "sales_fils": total})
    return points
