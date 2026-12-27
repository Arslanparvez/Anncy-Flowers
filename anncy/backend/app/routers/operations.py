"""MVP business API. Prototype write routers are intentionally not mounted."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Annotated
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response

from .. import domain as d, pos_catalogue
from ..core import admin_only, can_use, current_user, get_db, is_admin
from ..expense_vendors import DEFAULT_VENDORS
from ..services import ledger as l
from ..services.invoice_edits import edit_invoice, edit_permissions
from ..services.reporting import KUWAIT, bounds, cash_sell_month_report
from ..services.xlsx import workbook
from .dashboard import _period_bounds

router = APIRouter(tags=["business operations"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=120)]


@router.post("/invoices", status_code=201)
def invoice(body: d.Sale, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("invoice.create", body, user, idempotency_key, l.sale)


@router.post("/invoices/cash-sell", status_code=201)
def cash_sell(body: d.CashSellItems | d.CashSell, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("invoice.create", body, user, idempotency_key, l.cash_sell)


@router.get("/invoices/cash-sell/monthly-total")
def cash_sell_monthly_total(month: str | None = Query(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
                            include_items: bool = False, user=Depends(current_user)):
    if not can_use(user, pos_catalogue.CHANNEL_ID):
        raise HTTPException(403, "No access to the Cash Sell register")
    try:
        anchor = date.fromisoformat(f"{month}-01") if month else datetime.now(KUWAIT).date()
        first, last = _period_bounds("month", anchor)
        lower, upper = bounds(first, last)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "Select a valid month") from exc
    return {"month": first.isoformat()[:7], **cash_sell_month_report(get_db(), lower, upper, include_items)}


@router.post("/invoices/{invoice_id}/cancel")
def cancel(invoice_id: d.Id, body: d.Cancel, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"invoice.cancel:{invoice_id}", body, user, idempotency_key, l.cancellation(invoice_id))


@router.post("/invoices/{invoice_id}/delete")
def delete_invoice(invoice_id: d.Id, body: d.InvoiceDeletion, idempotency_key: Key, user=Depends(admin_only)):
    return l.execute(f"invoice.delete:{invoice_id}", body, user, idempotency_key, l.delete_invoice(invoice_id))


@router.post("/invoices/{invoice_id}/mark-unpaid")
def mark_unpaid(invoice_id: d.Id, body: d.MarkUnpaid, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"invoice.mark-unpaid:{invoice_id}", body, user, idempotency_key, l.mark_unpaid(invoice_id))


def document(collection, ident):
    snapshot = get_db().collection(collection).document(ident).get()
    if not snapshot.exists:
        raise HTTPException(404, "Record not found")
    return {"id": snapshot.id, **snapshot.to_dict()}


def _visible_invoice(invoice_id, user):
    invoice = document("invoices", invoice_id)
    if not l.can_use(user, invoice["channel_id"], invoice["branch_id"]):
        raise HTTPException(403, "No access to invoice")
    state = document("invoice_state", invoice_id) if invoice.get("schema_version") == 2 else {}
    if state.get("deleted"):
        raise HTTPException(404, "Invoice has been deleted")
    return invoice, state


@router.get("/invoices/{invoice_id}")
def invoice_detail(invoice_id: d.Id, user=Depends(current_user)):
    invoice, state = _visible_invoice(invoice_id, user)
    proof = get_db().collection("invoice_receipts").document(invoice_id).get()
    return {**invoice, **l.invoice_payment_view(invoice, state), "state": state,
            **edit_permissions(invoice, state),
            "deletable": is_admin(user) and l.can_delete_invoice(invoice, state),
            "receipt_proof": proof.to_dict() if proof.exists else None,
            "status": "cancelled" if state.get("cancelled") else invoice.get("status", "active")}


@router.get("/invoices/{invoice_id}/cash-sell-photo/download-url")
def cash_sell_photo_download(invoice_id: d.Id, user=Depends(current_user)):
    from ..integrations.storage import create_download

    invoice, _ = _visible_invoice(invoice_id, user)
    photo_id = invoice.get("cash_sell_photo_file_id")
    if not invoice.get("cash_sell") or not photo_id:
        raise HTTPException(404, "No product photo is attached to this invoice")
    return create_download(photo_id, user, cash_sell_invoice_id=invoice_id)


@router.post("/invoices/{invoice_id}/edit")
def update_invoice(invoice_id: d.Id, body: d.InvoiceEdit, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"invoice.edit:{invoice_id}", body, user, idempotency_key, edit_invoice(invoice_id))


@router.post("/invoices/{invoice_id}/receipt-proof")
def attach_invoice_receipt(invoice_id: d.Id, body: d.InvoiceReceiptProof, idempotency_key: Key,
                           user=Depends(current_user)):
    from ..services.invoice_receipts import attach
    return l.execute(f"invoice.receipt-proof:{invoice_id}", body, user, idempotency_key, attach(invoice_id))


@router.get("/invoices/{invoice_id}/receipt-proof/download-url")
def invoice_receipt_download(invoice_id: d.Id, user=Depends(current_user)):
    from ..services.invoice_receipts import download
    return download(invoice_id, user)


def dated_list(collection, start, end, limit, after, field="created_at", newest_first=False):
    if (end - start).days > 366 or end < start:
        raise HTTPException(422, "Select a valid range of at most 366 days")
    start_value, end_value = start.isoformat(), (end + timedelta(days=1)).isoformat()
    if field != "date":
        kuwait = timezone(timedelta(hours=3))
        start_value = datetime.combine(start, time.min, kuwait).astimezone(timezone.utc)
        end_value = datetime.combine(end + timedelta(days=1), time.min, kuwait).astimezone(timezone.utc)
    direction = "DESCENDING" if newest_first else "ASCENDING"
    query = get_db().collection(collection).where(field, ">=", start_value).where(field, "<", end_value).order_by(field, direction=direction).order_by("__name__", direction=direction)
    if after:
        cursor = get_db().collection(collection).document(after).get()
        if not cursor.exists:
            raise HTTPException(422, "Invalid cursor")
        query = query.start_after(cursor)
    snapshots = list(query.limit(limit + 1).stream())
    records = [{"id": row.id, **row.to_dict()} for row in snapshots[:limit]]
    return {"items": records, "next_cursor": records[-1]["id"] if len(snapshots) > limit else None}


@router.get("/invoices")
def invoices(start: date, end: date, limit: int = Query(100, ge=1, le=200), after: d.Id | None = None, newest_first: bool = False, user=Depends(current_user)):
    result = dated_list("invoices", start, end, limit, after, newest_first=newest_first)
    visible = []
    for record in result["items"]:
        if l.can_use(user, record["channel_id"], record["branch_id"]):
            state = get_db().collection("invoice_state").document(record["id"]).get().to_dict() or {}
            if state.get("deleted"):
                continue
            visible.append({**record, **l.invoice_payment_view(record, state),
                            "status": "cancelled" if state.get("cancelled") else record.get("status", "active")})
    return {**result, "items": visible}


@router.post("/inventory/produce", status_code=201)
def produce(body: d.Produce, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("inventory.produce", body, user, idempotency_key, l.production)


@router.post("/inventory/adjust", status_code=201)
def adjust(body: d.Adjustment, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("inventory.adjust", body, user, idempotency_key, l.adjustment)


@router.post("/inventory/damage", status_code=201)
def damage(body: d.Adjustment, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("inventory.damage", body, user, idempotency_key, lambda work, value: l.adjustment(work, value, damaged=True))


@router.post("/inventory/transfer", status_code=201)
def transfer(body: d.Transfer, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("inventory.transfer", body, user, idempotency_key, l.transfer)


@router.get("/inventory/balances")
def balances(warehouse_id: d.Id, user=Depends(current_user)):
    del user
    # Bounded rather than silently truncated: larger warehouses require paging.
    records = list(get_db().collection("inventory_balances").where("warehouse_id", "==", warehouse_id).limit(1001).stream())
    if len(records) > 1000:
        raise HTTPException(422, "Warehouse exceeds MVP balance page; use complete data export")
    return [{"id": row.id, **row.to_dict()} for row in records]


@router.get("/inventory/moves")
def moves(warehouse_id: d.Id, product_id: d.Id, user=Depends(current_user)):
    del user
    query = get_db().collection("inventory_moves").where("warehouse_id", "==", warehouse_id).where("product_id", "==", product_id).order_by("at", direction="DESCENDING").limit(200)
    return [{"id": row.id, **row.to_dict()} for row in query.stream()]


@router.post("/returns", status_code=201)
def returned(body: d.Return, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("return.create", body, user, idempotency_key, l.returned)


@router.post("/purchases", status_code=201)
def purchase(body: d.Purchase, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("purchase.receive", body, user, idempotency_key, l.purchase)


@router.post("/returns/unlinked", status_code=201)
def unlinked_return(body: d.UnlinkedReturn, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("return.unlinked", body, user, idempotency_key, l.unlinked_return)


@router.post("/supplier-payments", status_code=201)
def supplier_payment(body: d.SupplierPayment, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("supplier.pay", body, user, idempotency_key, l.supplier_payment)


@router.post("/expenses", status_code=201)
def expense(body: d.Expense, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("expense.create", body, user, idempotency_key, l.expense)


@router.post("/expenses/{expense_id}/edit")
def edit_expense(expense_id: d.Id, body: d.ExpenseEdit, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"expense.edit:{expense_id}", body, user, idempotency_key, l.edit_expense(expense_id))


@router.post("/expenses/{expense_id}/delete")
def delete_expense(expense_id: d.Id, body: d.RecordRevision, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"expense.delete:{expense_id}", body, user, idempotency_key, l.delete_expense(expense_id))


@router.get("/expenses/{expense_id}/receipt/download-url")
def expense_receipt(expense_id: d.Id, user=Depends(current_user)):
    from ..integrations.storage import create_download

    file_id = document("expenses", expense_id).get("receipt_file_id")
    if not file_id:
        raise HTTPException(404, "Expense receipt not found")
    return create_download(file_id, user, allow_linked_expense_receipt=True)


@router.get("/expense-vendors")
def expense_vendors(user=Depends(current_user)):
    del user
    snapshots = list(get_db().collection("expense_vendors").limit(1001).stream())
    if len(snapshots) > 1000:
        raise HTTPException(422, "Vendor catalogue exceeds 1000 custom vendors")
    saved = {row.id: row.to_dict() for row in snapshots}
    vendors = {vendor["id"]: dict(vendor) for vendor in DEFAULT_VENDORS}
    vendors.update({ident: {"id": ident, "name": row["name"]} for ident, row in saved.items()})
    default_ids = {vendor["id"] for vendor in DEFAULT_VENDORS}
    active = [vendor for ident, vendor in vendors.items() if saved.get(ident, {}).get("active", True)]
    return [vendor for vendor in active if vendor["id"] in default_ids] + sorted(
        [vendor for vendor in active if vendor["id"] not in default_ids], key=lambda row: row["name"].casefold())


@router.post("/expense-vendors", status_code=201)
def add_expense_vendor(body: d.ExpenseVendor, idempotency_key: Key, user=Depends(current_user)):
    return l.execute("expense-vendor.create", body, user, idempotency_key, l.expense_vendor)


@router.post("/expense-vendors/{vendor_id}/delete")
def delete_expense_vendor(vendor_id: d.Id, body: d.Input, idempotency_key: Key, user=Depends(current_user)):
    return l.execute(f"expense-vendor.delete:{vendor_id}", body, user, idempotency_key, l.delete_expense_vendor(vendor_id))


def _matching_expenses(start, end, vendor_id, category):
    if (end - start).days > 366 or end < start:
        raise HTTPException(422, "Select a valid range of at most 366 days")
    # Reuse the date index: vendor/category filters and totals cover the entire
    # bounded period, including records beyond the displayed page.
    query = (get_db().collection("expenses").where("date", ">=", start.isoformat())
             .where("date", "<", (end + timedelta(days=1)).isoformat())
             .order_by("date").order_by("__name__"))
    snapshots = list(query.limit(10001).stream())
    if len(snapshots) > 10000:
        raise HTTPException(422, "This period exceeds 10000 expenses; select a shorter date range")
    matching = [{"id": row.id, **row.to_dict()} for row in snapshots]
    if vendor_id:
        matching = [row for row in matching if row.get("vendor_id") == vendor_id]
    if category:
        matching = [row for row in matching if row.get("category") == category]
    return matching


def expense_records(start, end, limit, after, vendor_id, category):
    matching = _matching_expenses(start, end, vendor_id, category)
    matching.sort(key=_expense_record_order, reverse=True)
    summary = {"total_fils": sum(row["amount_fils"] for row in matching),
               "count": len(matching), "category_count": len({row["category"] for row in matching})}
    offset = 0
    if after:
        identifiers = [row["id"] for row in matching]
        if after not in identifiers:
            raise HTTPException(422, "Invalid cursor for the selected expense filters")
        offset = identifiers.index(after) + 1
    items = matching[offset:offset + limit]
    return {"items": items, "next_cursor": items[-1]["id"] if offset + limit < len(matching) else None,
            "summary": summary}


def _expense_record_order(row):
    created = row.get("created_at")
    if isinstance(created, str):
        try:
            created = datetime.fromisoformat(created)
        except ValueError:
            created = None
    if not isinstance(created, datetime):
        created = datetime.combine(date.fromisoformat(row["date"]), time.min, KUWAIT)
    elif created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return created, row["id"]


@router.get("/exports/expenses.xlsx")
def export_expenses(start: date, end: date, vendor_id: d.Id | None = None, category: d.ExpenseCategory | None = None,
                    user=Depends(current_user)):
    matching = _matching_expenses(start, end, vendor_id, category)
    rows = [["Date", "Vendor", "Category", "Description", "Invoice / Bill No.", "Payment method", "Amount (KWD)"]]
    total_fils = 0
    for row in matching:
        amount = row["amount_fils"]
        rows.append([row["date"], row.get("vendor_name") or row.get("vendor_id") or "",
                     (row.get("category") or "").replace("_", " ").capitalize(), row.get("description") or "",
                     row.get("bill_id") or "", (row.get("payment_method") or "").replace("_", " ").capitalize(),
                     Decimal(amount).scaleb(-3)])
        total_fils += amount
    rows.append(["Total (KWD)", "", "", "", "", "", Decimal(total_fils).scaleb(-3)])
    file = workbook([("Expenses", rows)], column_widths={"Expenses": (15, 28, 22, 55, 24, 19, 17)}).getvalue()
    filename = f"anncy-expenses-{start}-{end}.xlsx"
    return Response(file, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/records/{kind}")
def records(kind: str, start: date, end: date, limit: int = Query(100, ge=1, le=200), after: d.Id | None = None,
            vendor_id: d.Id | None = None, category: d.ExpenseCategory | None = None, user=Depends(current_user)):
    del user
    collections = {"returns": "returns", "purchases": "purchases", "expenses": "expenses",
                   "supplier-payments": "supplier_payments", "production": "production_batches", "damage": "damaged_stock", "audit": "audit_logs"}
    if kind not in collections:
        raise HTTPException(404, "Unknown record type")
    if kind == "expenses":
        return expense_records(start, end, limit, after, vendor_id, category)
    if vendor_id or category:
        raise HTTPException(422, "Vendor and category filters apply to expenses only")
    return dated_list(collections[kind], start, end, limit, after, "date" if kind in {"expenses", "purchases", "supplier-payments"} else "created_at")
