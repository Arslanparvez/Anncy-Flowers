from datetime import date, datetime
from io import BytesIO
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from ..core import current_user, get_db
from ..domain import Id
from ..services.reporting import report, trend, KUWAIT
from .dashboard import _period_bounds
from .operations import document

router = APIRouter(tags=["source financial reports"])


@router.get("/reports/financial")
def financial(start: date, end: date, channel_id: Id | None = None, branch_id: Id | None = None, user=Depends(current_user)):
    del user
    result = report(start, end, channel_id, branch_id)
    # Outstanding is a current projection, not a historical period-end balance.
    outstanding = list(get_db().collection("supplier_balances").limit(1001).stream())
    if len(outstanding) <= 1000 and not channel_id and not branch_id:
        result["current_supplier_outstanding_fils"] = sum((row.to_dict() or {}).get("outstanding_fils", 0) for row in outstanding)
    return result


@router.get("/dashboard")
def dashboard(period: Literal["day", "week", "month"] = "day", day: date | None = None, user=Depends(current_user)):
    del user
    anchor = day or datetime.now(KUWAIT).date()
    start, end = _period_bounds(period, anchor)
    return {**report(start, end), "period": period}


@router.get("/reports/comparison")
def comparison(period: Literal["day", "week", "month"] = "day", day: date | None = None, user=Depends(current_user)):
    del user
    return trend(period, day or datetime.now(KUWAIT).date())


@router.get("/reports/branches/{ident}")
def branch(ident: Id, period: Literal["day", "week", "month"] = "day", day: date | None = None, user=Depends(current_user)):
    del user
    data = document("branches", ident)
    start, end = _period_bounds(period, day or datetime.now(KUWAIT).date())
    return {**report(start, end, branch_id=ident), "branch": data, "period": period}


@router.get("/reports/channels/{ident}")
def channel(ident: Id, period: Literal["day", "week", "month"] = "day", day: date | None = None, user=Depends(current_user)):
    del user
    data = document("channels", ident)
    start, end = _period_bounds(period, day or datetime.now(KUWAIT).date())
    return {**report(start, end, channel_id=ident), "channel": data, "period": period}


@router.get("/exports/report.xlsx")
def excel(start: date, end: date, user=Depends(current_user)):
    del user
    from ..services.xlsx import workbook
    data = report(start, end)
    sheet = [["ANNCY FLOWERS", start.isoformat(), end.isoformat()], ["Metric", "KWD", "Integer fils (source)"]]
    for field, value in data.items():
        if field.endswith("_fils") and value is not None:
            sheet.append([field.removesuffix("_fils").replace("_", " "), f"{Decimal(value) / 1000:.3f}", value])
    tx = [["Kind", "ID", "Invoice", "UTC timestamp", "Integer fils"]]
    for row in data["transactions"]:
        tx.append([row["kind"], row["id"], row["number"], str(row["at"]), row["amount_fils"]])
    stream = workbook([("Financial report", sheet), ("Source transactions", tx)])
    return StreamingResponse(stream, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": 'attachment; filename="anncy-report.xlsx"', "Cache-Control": "no-store"})
