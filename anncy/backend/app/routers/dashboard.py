"""Legacy read-only report compatibility for inherited fixtures.

Production mounts routers.reporting, which uses integer fils and Kuwait bounds.
Only _period_bounds is shared with that implementation.
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from ..common import C, kwd, rows
from ..core import can_use, has_permission, require_permission

router = APIRouter(tags=["dashboard"])
Period = Literal["day", "week", "month"]


def _period_bounds(period: Period, anchor: date) -> tuple[date, date]:
    """Return inclusive dates for the requested reporting period."""
    if period == "day":
        return anchor, anchor
    if period == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=6)
    start = anchor.replace(day=1)
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, next_month - timedelta(days=1)


def _bounds(period: Period, anchor: date) -> tuple[datetime, datetime]:
    start_day, end_day = _period_bounds(period, anchor)
    start = datetime.combine(start_day, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_day + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return start, end


def _within(user: dict, record: dict) -> bool:
    return can_use(user, record.get("channel_id", ""), record.get("branch_id"))


def _record_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _series(invoices: list[dict], period: Period, anchor: date) -> list[dict]:
    if period == "day":
        start, _ = _period_bounds("week", anchor)
        points = [(start + timedelta(days=i), (start + timedelta(days=i)).strftime("%a")) for i in range(7)]
        bucket = lambda day: day
    elif period == "week":
        this_week, _ = _period_bounds("week", anchor)
        start = this_week - timedelta(weeks=6)
        points = [(start + timedelta(weeks=i), (start + timedelta(weeks=i)).strftime("%b %d")) for i in range(7)]
        bucket = lambda day: day - timedelta(days=day.weekday())
    else:
        start = anchor.replace(day=1)
        for _ in range(11):
            start = (start - timedelta(days=1)).replace(day=1)
        points = []
        cursor = start
        for _ in range(12):
            points.append((cursor, cursor.strftime("%b")))
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        bucket = lambda day: day.replace(day=1)

    totals = {day: 0.0 for day, _ in points}
    for invoice in invoices:
        day = _record_date(invoice.get("created_at"))
        if day is None:
            continue
        key = bucket(day)
        if key in totals:
            totals[key] += float(invoice.get("total", 0))
    return [{"date": day.isoformat(), "label": label, "sales": kwd(totals[day])}
            for day, label in points]


def _reporting_invoices(user: dict, start: datetime, end: datetime) -> list[dict]:
    query = C("invoices").where("created_at", ">=", start).where("created_at", "<", end)
    return [invoice for invoice in rows(query) if _within(user, invoice)]


def _reporting_returns(user: dict, start: datetime, end: datetime) -> list[dict]:
    query = C("returns").where("at", ">=", start).where("at", "<", end)
    return [record for record in rows(query) if _within(user, record)]


@router.get("/dashboard")
def dashboard(
    period: Period = "day",
    day: date | None = None,
    user=Depends(require_permission("dashboard.read")),
):
    anchor = day or datetime.now(timezone.utc).date()
    start, end = _bounds(period, anchor)
    invoices = _reporting_invoices(user, start, end)
    active_invoices = [invoice for invoice in invoices if invoice.get("status") == "active"]

    today = datetime.now(timezone.utc).date()
    if anchor == today and period == "day":
        today_invoices = active_invoices
    else:
        today_start, today_end = _bounds("day", today)
        today_invoices = [invoice for invoice in _reporting_invoices(user, today_start, today_end)
                          if invoice.get("status") == "active"]

    return_rows = _reporting_returns(user, start, end)
    by_channel: dict[str, float] = {}
    for invoice in active_invoices:
        channel_id = invoice.get("channel_id", "")
        by_channel[channel_id] = by_channel.get(channel_id, 0) + float(invoice.get("total", 0))

    expense_query = C("expenses").where("date", ">=", start.date().isoformat()).where("date", "<", end.date().isoformat())
    expense_rows = rows(expense_query)
    if user.get("role") == "employee":
        expense_rows = [row for row in expense_rows if row.get("branch_id") in user.get("branch_ids", [])]
    expenses = sum(float(row.get("amount", 0)) for row in expense_rows) if has_permission(user, "financial_reports.read") else None

    good_returns = sum(float(record.get("value", 0)) for record in return_rows if record.get("condition") == "good")
    damaged_returns = sum(float(record.get("value", 0)) for record in return_rows if record.get("condition") == "damaged")
    gross = sum(float(invoice.get("subtotal", 0)) for invoice in active_invoices)
    total_sales = sum(float(invoice.get("total", 0)) for invoice in active_invoices)

    # One bounded read powers all three requested comparisons (7 days, 7 weeks, 12 months).
    trend_start = anchor.replace(day=1)
    for _ in range(11):
        trend_start = (trend_start - timedelta(days=1)).replace(day=1)
    trend_start = min(trend_start, anchor - timedelta(weeks=6) - timedelta(days=anchor.weekday()))
    trend_start = min(trend_start, anchor - timedelta(days=6))
    trend_start_dt = datetime.combine(trend_start, time.min, tzinfo=timezone.utc)
    trend_invoices = [invoice for invoice in _reporting_invoices(user, trend_start_dt, end)
                      if invoice.get("status") == "active"]

    return {
        "period": period,
        "start_date": start.date().isoformat(),
        "end_date": (end - timedelta(days=1)).date().isoformat(),
        "sales": kwd(total_sales),
        "today_sales": kwd(sum(float(invoice.get("total", 0)) for invoice in today_invoices)),
        "gross": kwd(gross),
        "invoices": len(active_invoices),
        "cancelled": len(invoices) - len(active_invoices),
        "discounts": kwd(sum(float(invoice.get("discount", 0)) for invoice in active_invoices)),
        "returns": kwd(good_returns),
        "damaged": kwd(damaged_returns),
        "commission": kwd(sum(float(invoice.get("commission", 0)) for invoice in active_invoices)) if has_permission(user, "financial_reports.read") else None,
        "net": kwd(total_sales - good_returns),
        "expenses": kwd(expenses) if expenses is not None else None,
        "by_channel": {channel_id: kwd(value) for channel_id, value in by_channel.items()},
        "comparison": {
            "day": _series(trend_invoices, "day", anchor),
            "week": _series(trend_invoices, "week", anchor),
            "month": _series(trend_invoices, "month", anchor),
        },
    }


@router.get("/reports/channels/{channel_id}")
def channel_report(
    channel_id: str,
    period: Period = "day",
    day: date | None = None,
    user=Depends(require_permission("sales.read")),
):
    channel_snapshot = C("channels").document(channel_id).get()
    if not channel_snapshot.exists:
        raise HTTPException(status_code=404, detail="Sales channel not found")
    if not can_use(user, channel_id):
        raise HTTPException(status_code=403, detail="No access to this sales channel")

    anchor = day or datetime.now(timezone.utc).date()
    start, end = _bounds(period, anchor)
    invoices = [invoice for invoice in _reporting_invoices(user, start, end)
                if invoice.get("channel_id") == channel_id]
    active = [invoice for invoice in invoices if invoice.get("status") == "active"]
    returns = [record for record in _reporting_returns(user, start, end)
               if record.get("channel_id") == channel_id]

    channel_data = {"id": channel_id, **(channel_snapshot.to_dict() or {})}
    if not has_permission(user, "financial_reports.read"):
        channel_data.pop("commission_pct", None)

    def report_lines(invoice: dict) -> list[dict]:
        lines = invoice.get("lines", [])
        if has_permission(user, "financial_reports.read"):
            return lines
        return [{key: value for key, value in line.items() if key != "cost"} for line in lines]

    good_returns = sum(float(record.get("value", 0)) for record in returns if record.get("condition") == "good")
    damaged_returns = sum(float(record.get("value", 0)) for record in returns if record.get("condition") == "damaged")
    sales = sum(float(invoice.get("total", 0)) for invoice in active)

    transactions = []
    for invoice in invoices:
        created_at = invoice.get("created_at")
        transactions.append({
            "id": invoice["id"], "kind": "sale", "number": invoice.get("number", "—"),
            "at": created_at.isoformat() if isinstance(created_at, datetime) else None,
            "branch_id": invoice.get("branch_id"),
            "branch_name_en": invoice.get("branch_name_en", ""), "branch_name_ar": invoice.get("branch_name_ar", ""),
            "status": invoice.get("status", "active"),
            "subtotal": kwd(invoice.get("subtotal", 0)), "discount": kwd(invoice.get("discount", 0)),
            "total": kwd(invoice.get("total", 0)), "external_ref": invoice.get("external_ref"),
            "lines": report_lines(invoice),
        })
    for record in returns:
        returned_at = record.get("at")
        transactions.append({
            "id": record["id"], "kind": "return", "number": record.get("invoice_number") or "—",
            "at": returned_at.isoformat() if isinstance(returned_at, datetime) else None,
            "branch_id": record.get("branch_id"), "status": record.get("condition", "good"),
            "subtotal": 0, "discount": 0, "total": -kwd(record.get("value", 0)),
            "product": record.get("name_en", ""), "reason": record.get("reason", ""),
        })
    transactions.sort(key=lambda transaction: transaction.get("at") or "", reverse=True)

    return {
        "channel": channel_data,
        "period": period,
        "start_date": start.date().isoformat(),
        "end_date": (end - timedelta(days=1)).date().isoformat(),
        "sales": kwd(sales),
        "invoices": len(active),
        "discounts": kwd(sum(float(invoice.get("discount", 0)) for invoice in active)),
        "returns": kwd(good_returns),
        "damaged": kwd(damaged_returns),
        "net": kwd(sales - good_returns),
        "transactions": transactions,
    }
