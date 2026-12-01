"""Legacy read-only compatibility; active financial routes are in reporting.py."""
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from ..common import C, kwd
from ..core import can_use, has_permission, require_permission
from .dashboard import _bounds, _reporting_invoices, _reporting_returns

router = APIRouter(tags=["branch reports"])
Period = Literal["day", "week", "month"]


def _without_costs(value):
    """Remove cost fields recursively from report details for non-financial users."""
    if isinstance(value, dict):
        return {key: _without_costs(item) for key, item in value.items() if key.lower() != "cost"}
    if isinstance(value, list):
        return [_without_costs(item) for item in value]
    return value


@router.get("/reports/branches/{branch_id}")
def branch_report(
    branch_id: str,
    period: Period = "day",
    day: date | None = None,
    user=Depends(require_permission("sales.read")),
):
    branch_snapshot = C("branches").document(branch_id).get()
    if not branch_snapshot.exists:
        raise HTTPException(status_code=404, detail="Branch not found")
    branch = branch_snapshot.to_dict() or {}
    channel_id = branch.get("channel_id")
    if not channel_id:
        raise HTTPException(status_code=404, detail="Branch sales channel not found")
    channel_snapshot = C("channels").document(channel_id).get()
    if not channel_snapshot.exists:
        raise HTTPException(status_code=404, detail="Branch sales channel not found")
    if not can_use(user, channel_id, branch_id):
        raise HTTPException(status_code=403, detail="No access to this branch")

    anchor = day or datetime.now(timezone.utc).date()
    start, end = _bounds(period, anchor)
    # Shared dashboard queries apply channel/branch authorization before data is exposed;
    # the explicit branch predicate narrows the report to the selected location.
    invoices = [record for record in _reporting_invoices(user, start, end)
                if record.get("branch_id") == branch_id and record.get("channel_id") == channel_id]
    returns = [record for record in _reporting_returns(user, start, end)
               if record.get("branch_id") == branch_id and record.get("channel_id") == channel_id]
    active = [record for record in invoices if record.get("status") == "active"]

    financial = has_permission(user, "financial_reports.read")
    transactions = []
    for invoice in invoices:
        created_at = invoice.get("created_at")
        transaction = {
            "id": invoice["id"],
            "kind": "sale",
            "number": invoice.get("number", "—"),
            "at": created_at.isoformat() if isinstance(created_at, datetime) else None,
            "branch_id": branch_id,
            "status": invoice.get("status", "active"),
            "subtotal": kwd(invoice.get("subtotal", 0)),
            "discount": kwd(invoice.get("discount", 0)),
            "total": kwd(invoice.get("total", 0)),
            "external_ref": invoice.get("external_ref"),
            "lines": invoice.get("lines", []),
        }
        transactions.append(transaction if financial else _without_costs(transaction))

    for record in returns:
        returned_at = record.get("at")
        transactions.append({
            "id": record["id"],
            "kind": "return",
            "number": record.get("invoice_number") or "—",
            "at": returned_at.isoformat() if isinstance(returned_at, datetime) else None,
            "branch_id": branch_id,
            "status": record.get("condition", "good"),
            "subtotal": 0,
            "discount": 0,
            "total": -kwd(record.get("value", 0)),
            "product": record.get("name_en", ""),
            "reason": record.get("reason", ""),
        })
    transactions.sort(key=lambda transaction: transaction.get("at") or "")

    sales = sum(float(invoice.get("total", 0)) for invoice in active)
    good_returns = sum(float(record.get("value", 0)) for record in returns
                       if record.get("condition") == "good")
    damaged_returns = sum(float(record.get("value", 0)) for record in returns
                          if record.get("condition") == "damaged")
    return {
        "branch": {"id": branch_id, **branch},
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
