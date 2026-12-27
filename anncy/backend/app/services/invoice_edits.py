"""Apply audited corrections to invoices from the current register."""
from datetime import datetime, timezone

from fastapi import HTTPException

from .. import domain as d, pos_catalogue
from ..core import can_use
from . import ledger
from .customer_branches import COLLECTION as BRANCHES
from .reporting import KUWAIT


def edit_permissions(invoice, state):
    editable = (invoice.get("schema_version") == 2 and invoice.get("inventory_tracked") is False
                and invoice.get("channel_id") == pos_catalogue.CHANNEL_ID and (bool(invoice.get("customer_id")) or invoice.get("cash_sell") is True)
                and invoice.get("status", "active") == "active" and not state.get("cancelled"))
    pricing = (editable and invoice.get("payment_method") == "on_account"
               and all(line.get("qty_milli", 0) % 1000 == 0 for line in invoice.get("lines", []))
               and not state.get("returned") and not state.get("refund_fils") and not state.get("payment_correction"))
    return {"editable": editable, "pricing_editable": pricing}


def _branch_fields(work, invoice, branch_id):
    if branch_id == invoice.get("branch_id"):
        return {}
    if not can_use(work.actor, invoice["channel_id"], branch_id):
        raise HTTPException(403, "No access to the selected branch")
    branch = work.read(BRANCHES, branch_id, required=False) if branch_id else None
    if branch_id and (not branch or branch.get("customer_id") != invoice["customer_id"] or branch.get("active") is False):
        raise HTTPException(422, "Select an active branch belonging to this customer")
    return {"branch_id": branch_id, "branch_name_en": (branch or {}).get("name_en", ""),
            "branch_name_ar": (branch or {}).get("name_ar", "")}


def _date_fields(work, invoice_id, invoice, state, selected_date):
    if selected_date is None:
        return {}
    created_at = invoice.get("created_at")
    if not isinstance(created_at, datetime):
        raise HTTPException(409, "Invoice has no valid timestamp; review it before changing the date")
    local = (created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)).astimezone(KUWAIT)
    if selected_date == local.date():
        return {}
    if selected_date > work.now.astimezone(KUWAIT).date():
        raise HTTPException(422, "Invoice date cannot be in the future")
    if selected_date > local.date():
        correction = state.get("payment_correction")
        if correction and selected_date > correction["created_at"].astimezone(KUWAIT).date():
            raise HTTPException(422, "Invoice date cannot be after its payment correction")
        if state.get("returned"):
            query = work.db.collection("returns").where("invoice_id", "==", invoice_id)
            for snapshot in work.tx.get(query):
                record = snapshot.to_dict()
                return_date = record.get("date") or record["created_at"].astimezone(KUWAIT).date().isoformat()
                if selected_date.isoformat() > return_date:
                    raise HTTPException(422, "Invoice date cannot be after a linked goods return")
    try:
        stamp = datetime.combine(selected_date, local.time(), KUWAIT).astimezone(timezone.utc)
    except OverflowError as exc:
        raise HTTPException(422, "Invoice date is outside the supported range") from exc
    return {"created_at": stamp, "original_created_at": invoice.get("original_created_at", created_at)}


def _pricing_fields(work, invoice, pricing):
    original = {line["product_id"]: line for line in invoice["lines"]}
    added = {item.product_id for item in pricing.items} - original.keys()
    catalogue = (pos_catalogue.customer(invoice["customer_id"], db=work.db, transaction=work.tx) or {}) if added else {}
    products = {row["id"]: row for row in catalogue.get("products", [])}
    lines = []
    for item in pricing.items:
        if item.product_id in original:
            line = dict(original[item.product_id])
        else:
            product = products.get(item.product_id)
            if not product:
                raise HTTPException(422, "Product is not on this customer's bill catalogue")
            line = {"product_id": item.product_id, "name_en": product["name_en"],
                    "name_ar": product.get("name_ar", ""), "barcode": product.get("barcode", ""),
                    "unit": product.get("unit", "pcs"), "unit_price_fils": product["sale_price_fils"], "cost_fils": 0}
        unit = line["unit_price_fils"]
        if item.expected_price_fils is not None and item.expected_price_fils != unit:
            raise HTTPException(409, "Product price changed. Reload the invoice editor and review the price.")
        line.update(qty_milli=item.qty_milli, gross_fils=d.rounded_ratio(unit * item.qty_milli, 1000))
        lines.append(line)
    return {"lines": lines, **ledger.invoice_totals(lines, pricing)}


def _order_key(channel_id, branch_id, reference):
    return ledger.key(channel_id, branch_id, reference) if reference else None


def edit_invoice(invoice_id):
    def run(work: ledger.Work, body: d.InvoiceEdit):
        invoice = work.read("invoices", invoice_id)
        if not can_use(work.actor, invoice["channel_id"], invoice.get("branch_id")):
            raise HTTPException(403, "No access to this invoice")
        state = work.read("invoice_state", invoice_id, required=False)
        if state is None and invoice.get("schema_version") == 2:
            raise HTTPException(409, "Invoice state is missing. Review the invoice before editing.")
        state = state or {}
        permissions = edit_permissions(invoice, state)
        if not permissions["editable"]:
            raise HTTPException(409, "Only active invoices from the current register can be edited")
        revision = invoice.get("revision", 0)
        if revision != body.expected_revision:
            raise HTTPException(409, "This invoice has changed. Reload it before editing again.")
        if invoice.get("cash_sell") and (body.branch_id or body.pricing):
            raise HTTPException(422, "Cash Sell invoices cannot use company branches or product pricing")
        changes = {**_branch_fields(work, invoice, body.branch_id),
                   **_date_fields(work, invoice_id, invoice, state, body.invoice_date), "po_number": body.po_number or None,
                   "external_ref": body.external_ref or None}
        if body.pricing is not None:
            if not permissions["pricing_editable"]:
                raise HTTPException(409, "Products and discounts can only be edited on unpaid invoices without returns or payment corrections")
            changes.update(_pricing_fields(work, invoice, body.pricing))
        if body.cash_details is not None:
            if not invoice.get("cash_sell") or state.get("returned") or state.get("refund_fils") or state.get("payment_correction"):
                raise HTTPException(409, "Cash Sell details cannot be edited on this invoice")
            details = body.cash_details
            if details.photo_file_id is not None:
                raise HTTPException(422, "Photo changes are not supported by this editor")
            lines = [{
                "product_id": f"cash-sell-description-{index + 1}" if index else "cash-sell-description",
                "name_en": item.description, "name_ar": "", "barcode": "", "unit": "piece", "qty_milli": 1000,
                "unit_price_fils": item.amount_fils, "gross_fils": item.amount_fils, "total_fils": item.amount_fils,
                "discount_fils": 0, "cost_fils": 0,
            } for index, item in enumerate(details.items)]
            total = sum(item.amount_fils for item in details.items)
            changes.update(lines=lines, subtotal_fils=total, total_fils=total,
                           customer_name_en=details.customer_name or "Cash Sell",
                           customer_name_ar=details.customer_name or "Cash Sell",
                           customer_contact_number=details.customer_contact_number,
                           customer_address=details.customer_address)
        before = {field: invoice.get(field) for field in changes}
        if before == changes:
            raise HTTPException(422, "Change at least one invoice field before saving")

        channel = invoice["channel_id"]
        old_key = _order_key(channel, invoice.get("branch_id"), invoice.get("external_ref"))
        new_key = _order_key(channel, body.branch_id, changes["external_ref"])
        remove_reservation = False
        if old_key != new_key:
            existing = work.read("external_orders", new_key, required=False) if new_key else None
            if existing and existing["invoice_id"] != invoice_id:
                raise HTTPException(409, "This order reference is already invoiced")
            old = work.read("external_orders", old_key, required=False) if old_key else None
            remove_reservation = bool(old and old["invoice_id"] == invoice_id)
            if new_key:
                work.put("external_orders", new_key, {"invoice_id": invoice_id})

        if "lines" in changes:
            delta = changes["total_fils"] - invoice["total_fils"]
            if delta and not invoice.get("cash_sell"):
                ledger.account(work, invoice["customer_id"], delta)
            subcollection = f"invoices/{invoice_id}/lines"
            for index, line in enumerate(changes["lines"]):
                work.put(subcollection, f"{index:03d}", line)
            for index in range(len(changes["lines"]), len(invoice["lines"])):
                work.tx.delete(work.ref(subcollection, f"{index:03d}"))
        if remove_reservation:
            work.tx.delete(work.ref("external_orders", old_key))
        work.put("invoices", invoice_id, {**invoice, **changes, "revision": revision + 1, "updated_at": work.now})
        work.source("invoice_revisions", {"invoice_id": invoice_id, "number": invoice["number"],
                    "revision": revision + 1, "reason": body.reason, "before": before, "after": changes})
        return {"id": invoice_id, "number": invoice["number"], "revision": revision + 1}
    return run
