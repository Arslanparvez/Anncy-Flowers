"""Atomic source records, inventory book values and idempotency for all workflows.

Writes are staged until every read and validation completes. The Firestore
transaction retries the complete function. Invoice corrections preserve the
issued number and retain the previous values in a separate revision record.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from fastapi import HTTPException
from firebase_admin import firestore
from google.api_core.exceptions import Aborted, DeadlineExceeded, ServiceUnavailable

from .. import domain as d
from ..core import get_db, can_use, is_admin
from .. import pos_catalogue
from ..expense_vendors import DEFAULT_VENDORS, default_vendor, normalized_name
from .customer_branches import COLLECTION as CUSTOMER_BRANCH_COLLECTION


def key(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


class Work:
    def __init__(self, db, transaction, op_id, actor):
        self.db, self.tx, self.id, self.actor = db, transaction, op_id, actor
        self.reads, self.writes, self.balances = {}, [], {}
        self.now = datetime.now(timezone.utc)

    def ref(self, collection, ident):
        return self.db.collection(collection).document(ident)

    def read(self, collection, ident, required=True, active=False):
        path = (collection, ident)
        if path not in self.reads:
            snapshot = self.ref(*path).get(transaction=self.tx)
            self.reads[path] = snapshot.to_dict() if snapshot.exists else None
        value = self.reads[path]
        if value is None and required:
            raise HTTPException(404, f"{collection} record not found")
        if active and value and value.get("active") is False:
            raise HTTPException(409, f"{collection} record is inactive")
        return value

    def prefetch(self, paths):
        refs = {path: self.ref(*path) for path in paths if path not in self.reads}
        path_by_ref = {ref.path: path for path, ref in refs.items()}
        for snapshot in self.db.get_all(list(refs.values()), transaction=self.tx):
            self.reads[path_by_ref[snapshot.reference.path]] = snapshot.to_dict()

    def put(self, collection, ident, data):
        self.writes.append((self.ref(collection, ident), data))

    def source(self, collection, data, ident=None):
        record = {**data, "schema_version": 2, "actor_uid": self.actor["id"], "created_at": self.now}
        self.put(collection, ident or self.id, record)
        return record

    def warehouse(self, ident):
        return self.read("warehouses", ident, active=True)

    def balance(self, warehouse, product):
        ident = key(warehouse, product)
        if ident not in self.balances:
            current = self.read("inventory_balances", ident, required=False)
            self.balances[ident] = dict(current or {
                "warehouse_id": warehouse, "product_id": product, "qty_milli": 0, "value_fils": 0,
            })
        return ident, self.balances[ident]

    def stock(self, warehouse, product, delta, reason, value=None):
        ident, balance = self.balance(warehouse, product)
        qty, cost = balance["qty_milli"], balance["value_fils"]
        if delta < 0:
            if qty < -delta:
                product_data = self.read("products", product, required=False) or {}
                warehouse_data = self.read("warehouses", warehouse, required=False) or {}
                name = product_data.get("name_en") or product
                location = warehouse_data.get("name_en") or warehouse
                raise HTTPException(409, f"Insufficient stock for {name} in {location}. "
                                    f"Available: {d.quantity_text(qty)}; requested: {d.quantity_text(-delta)}. "
                                    "Record or transfer stock to this warehouse.")
            value = -(cost if qty == -delta else d.rounded_ratio(cost * -delta, qty))
        elif value is None:
            raise ValueError("Incoming stock requires a historical book value")
        if delta == 0:
            raise HTTPException(422, "Movement must change stock")
        balance.update(qty_milli=qty + delta, value_fils=cost + value, updated_at=self.now)
        self.source("inventory_moves", {
            "product_id": product, "warehouse_id": warehouse, "delta_milli": delta,
            "value_delta_fils": value, "reason": reason, "source_id": self.id, "at": self.now,
        }, f"{self.id}-{len(self.writes):03d}")
        return abs(value)

    def flush(self):
        for ident, balance in self.balances.items():
            self.put("inventory_balances", ident, balance)
        if len(self.writes) > 450:
            raise HTTPException(422, "Operation is too large; split it before submitting")
        for ref, data in self.writes:
            self.tx.set(ref, data)


def atomic(db, callback):
    try:
        return firestore.transactional(callback)(db.transaction(max_attempts=8))
    except (Aborted, DeadlineExceeded, ServiceUnavailable) as exc:
        raise HTTPException(503, "Transaction temporarily unavailable; retry with the same idempotency key",
                            headers={"Retry-After": "2"}) from exc
    except ValueError as exc:
        if isinstance(exc.__cause__, Aborted):
            raise HTTPException(503, "Transaction contention; retry with the same idempotency key",
                                headers={"Retry-After": "2"}) from exc
        raise


def execute(action: str, body: d.Input, actor: dict, idempotency_key: str, callback):
    if not idempotency_key or not 8 <= len(idempotency_key) <= 120:
        raise HTTPException(422, "Idempotency-Key must contain 8–120 characters")
    op_id = key(actor["id"], action, idempotency_key)
    payload = body.model_dump(mode="json")
    if isinstance(body, d.CustomerPayment) and payload.get("receipt_file_id") is None:
        payload.pop("receipt_file_id", None)
    if isinstance(body, d.CashSellDetails):
        for field in ("photo_file_id", "customer_name", "customer_contact_number", "customer_address"):
            if not payload[field]:
                payload.pop(field)
    if isinstance(body, d.InvoiceEdit) and body.invoice_date is None:
        payload.pop("invoice_date", None)
    # Preserve pre-SOA request hashes for queued sales retried after an upgrade.
    # Optional new fields only affect the request when a value was supplied.
    if isinstance(body, d.Sale) and body.po_number is None:
        payload.pop("po_number", None)
    if isinstance(body, d.Return):
        for field in ("customer_id", "date"):
            if payload[field] is None:
                payload.pop(field)
    if isinstance(body, d.StandaloneCompanyReturn):
        for field in ("branch_id", "receipt_file_id"):
            if payload[field] is None:
                payload.pop(field)
    digest = key(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    db = get_db()

    def commit(transaction):
        work = Work(db, transaction, op_id, actor)
        previous = work.read("operations", op_id, required=False)
        if previous:
            if previous["request_hash"] != digest:
                raise HTTPException(409, "Idempotency key was used with a different request")
            return previous["result"]
        result = callback(work, body)
        work.source("operations", {"action": action, "request_hash": digest, "result": result})
        work.source("audit_logs", {"action": action, "entity_ref": result.get("id", op_id)})
        work.flush()
        return result

    return atomic(db, commit)


def scoped(work: Work, channel_id, branch_id):
    if not can_use(work.actor, channel_id, branch_id):
        raise HTTPException(403, "No access to this branch/channel")
    channel = work.read("channels", channel_id, active=True)
    branch = work.read("branches", branch_id, active=True)
    if branch["channel_id"] != channel_id:
        raise HTTPException(422, "Branch does not belong to the channel")
    warehouse = branch.get("warehouse_id")
    if not warehouse:
        raise HTTPException(409, "Assign a warehouse to this branch before transacting")
    work.warehouse(warehouse)
    return channel, branch, warehouse


def price(work: Work, product_id, product, customer_id, channel_id):
    customer_price = work.read("price_lists", key("customer", customer_id, product_id), required=False) if customer_id else None
    channel_price = work.read("price_lists", key("channel", channel_id, product_id), required=False)
    for entry in (customer_price, channel_price):
        if entry and entry.get("active", True):
            return entry["price_fils"]
    if "price_fils" not in product:
        raise HTTPException(409, "Legacy product needs integer-fils migration before use")
    return product["price_fils"]


def account(work: Work, customer_id, delta):
    """Transactional projection for credit sales and separately recorded money.

    All pre-feature invoices were paid at checkout and therefore have zero net
    customer receivable. The source statement remains authoritative.
    """
    current = work.read("customer_account_balances", customer_id, required=False) or {"balance_fils": 0}
    balance = current["balance_fils"] + delta
    work.put("customer_account_balances", customer_id, {
        "customer_id": customer_id, "balance_fils": balance, "updated_at": work.now,
    })
    return balance


def invoice_totals(lines, pricing: d.InvoicePricing):
    subtotal = sum(line["gross_fils"] for line in lines)
    discount = (d.rounded_ratio(subtotal * pricing.discount_bps, 10000)
                if pricing.discount_type == "percent" else pricing.discount_fils)
    if discount > subtotal:
        raise HTTPException(422, "Discount cannot exceed subtotal")
    total = subtotal - discount
    if pricing.expected_total_fils is not None and total != pricing.expected_total_fils:
        raise HTTPException(409, "Invoice total changed; review the pending sale")
    for line, share in zip(lines, d.allocate(discount, [line["gross_fils"] for line in lines])):
        line.update(discount_fils=share, total_fils=line["gross_fils"] - share)
    return {"subtotal_fils": subtotal, "discount_fils": discount, "total_fils": total,
            "discount_type": pricing.discount_type, "discount_bps": pricing.discount_bps}


def _invoice_counter_id(customer_id, prefix):
    if prefix == pos_catalogue.CASH_SELL_PREFIX:
        return "cash-sell"
    return f"customer:{customer_id}" if customer_id and prefix != "POS" else "shared-pos"


def _last_retained_invoice_sequence(work, counter_id, sequence, deleting_id=None):
    # Walk only the deleted tail. A missing number can be a manually set start.
    while sequence >= 0:
        query = work.db.collection("invoices").where("sequence", "==", sequence).select(["customer_id", "prefix"])
        ids = []
        for snapshot in work.tx.get(query):
            invoice = snapshot.to_dict()
            if _invoice_counter_id(invoice.get("customer_id"), invoice.get("prefix")) == counter_id:
                ids.append(snapshot.id)
        if not ids:
            break
        state_ids = [ident for ident in ids if ident != deleting_id]
        if state_ids:
            work.prefetch([("invoice_state", ident) for ident in state_ids])
        if any(not (work.read("invoice_state", ident, required=False) or {}).get("deleted") for ident in state_ids):
            break
        sequence -= 1
    return sequence


def _next_invoice_sequence(work, counter_id):
    counter = work.read("invoice_counters", counter_id, required=False) or {}
    sequence = int(counter.get("last_value", 0))
    if counter and not counter.get("tracks_deletions"):
        sequence = _last_retained_invoice_sequence(work, counter_id, sequence)
    return sequence + 1


def sale(work: Work, body: d.Sale):
    simple = body.channel_id == pos_catalogue.CHANNEL_ID
    invoice_header_reference = None
    if simple:
        branch = {}
        if body.branch_id is not None:
            branch = work.read(CUSTOMER_BRANCH_COLLECTION, body.branch_id, required=False)
            if not branch or branch.get("customer_id") != body.customer_id:
                raise HTTPException(422, "Select a branch belonging to the selected customer")
            if branch.get("active") is False:
                raise HTTPException(409, "The selected branch is inactive; select another branch")
        configured = pos_catalogue.customer(body.customer_id, db=work.db, transaction=work.tx)
        if not configured:
            raise HTTPException(422, "Select one of the configured Anncy customers")
        # Persist the selected customer with the invoice, using the existing
        # transactional prefix reservation and company-wide invoice counter.
        from .invoice_prefixes import reserve
        existing = work.read("customers", body.customer_id, required=False)
        invoice_header_reference = ((existing or {}).get("invoice_header_reference")
                                    or pos_catalogue.CUSTOMER_HEADER_REFERENCES.get(body.customer_id))
        prefix = reserve(work, body.customer_id, configured["name_en"],
                         (existing or {}).get("prefix") or configured["prefix"], existing)
        customer = {k: v for k, v in configured.items() if k != "products"}
        customer.update(prefix=prefix, active=True, schema_version=2)
        work.put("customers", body.customer_id, {**(existing or {}), **customer})
        channel = {**pos_catalogue.COMPANY, "group": "direct", "commission_bps": 0}
        warehouse = None
    else:
        if not body.branch_id:
            raise HTTPException(422, "Select a branch for a legacy sales channel")
        channel, branch, warehouse = scoped(work, body.channel_id, body.branch_id)
        customer = work.read("customers", body.customer_id, active=True) if body.customer_id else None
    if channel["group"] == "wholesale" and not customer:
        raise HTTPException(422, "Wholesale invoices require a customer/company")
    prefix = customer.get("prefix") if customer else "POS"
    if customer:
        if not prefix or not isinstance(prefix, str):
            raise HTTPException(409, "Save the customer/company record to generate its invoice prefix before selling")
        reserved = {"customer_id": body.customer_id} if simple else work.read("invoice_prefixes", prefix, required=False)
        if not reserved or reserved.get("customer_id") != body.customer_id:
            raise HTTPException(409, "Customer prefix reservation needs repair; save the customer/company record before selling")
    external_key = key(body.channel_id, body.branch_id, body.external_ref) if body.external_ref else None
    if external_key and work.read("external_orders", external_key, required=False):
        raise HTTPException(409, "This platform order reference is already invoiced")
    counter_id = _invoice_counter_id(body.customer_id, prefix)
    value = _next_invoice_sequence(work, counter_id)
    number = f"{prefix}#{value:02d}" if customer else f"POS-{value:05d}"
    lines = []
    for item in body.items:
        if simple:
            product = next((row for row in configured["products"] if row["id"] == item.product_id), None)
            if not product:
                raise HTTPException(422, "Product is not on this customer's bill catalogue")
            unit = product["sale_price_fils"]
        else:
            product = work.read("products", item.product_id, active=True)
            if product.get("kind") == "raw":
                raise HTTPException(422, "Raw materials must be produced before POS sale")
            channels = product.get("channel_ids") or ([product["channel_id"]] if product.get("channel_id") else [])
            if channels and body.channel_id not in channels:
                raise HTTPException(422, "Product is unavailable in this channel")
            if product.get("branch_ids") and body.branch_id not in product["branch_ids"]:
                raise HTTPException(422, "Product is unavailable at this branch")
            unit = price(work, item.product_id, product, body.customer_id, body.channel_id)
        if item.expected_price_fils is not None and unit != item.expected_price_fils:
            raise HTTPException(409, "Product price changed; review the pending sale")
        # Inventory is suspended for the current register. Preserve the legacy
        # stock path for existing records and the eventual inventory rollout.
        cost = 0 if simple else work.stock(warehouse, item.product_id, -item.qty_milli, "sale")
        lines.append({"product_id": item.product_id, "name_en": product["name_en"],
                      "name_ar": product.get("name_ar", ""), "barcode": product["barcode"],
                      "unit": product.get("unit", "pcs"), "qty_milli": item.qty_milli,
                      "unit_price_fils": unit, "gross_fils": d.rounded_ratio(unit * item.qty_milli, 1000),
                      "cost_fils": cost})
    automatic_discount = configured["discount_bps"] if simple else 0
    pricing = body
    if automatic_discount:
        pricing = body.model_copy(update={"discount_type": "percent", "discount_bps": automatic_discount,
                                          "discount_fils": 0})
    totals = invoice_totals(lines, pricing)
    total = totals["total_fils"]
    if body.payment_method == "on_account":
        account(work, body.customer_id, total)
    commission = d.rounded_ratio(total * int(channel.get("commission_bps", 0)), 10000)
    record = {
        "number": number, "prefix": prefix, "sequence": value, "status": "active",
        "channel_id": body.channel_id, "branch_id": body.branch_id, "customer_id": body.customer_id,
        "warehouse_id": warehouse, "group": channel["group"], "inventory_tracked": not simple,
        "company_name_en": "Anncy Flowers", "company_name_ar": "أنسي للزهور",
        "platform": channel.get("name_en") if channel["group"] == "online" else None,
        "channel_name_en": channel["name_en"], "channel_name_ar": channel.get("name_ar", ""),
        "branch_name_en": branch.get("name_en", ""), "branch_name_ar": branch.get("name_ar", ""),
        "customer_name_en": customer["name_en"] if customer else "",
        "customer_name_ar": customer.get("name_ar", "") if customer else "",
        "lines": lines, **totals,
        "cost_fils": sum(line["cost_fils"] for line in lines), "commission_fils": commission,
        "payment_method": body.payment_method, "po_number": body.po_number, "external_ref": body.external_ref, "local_ref": body.local_ref,
        "tax_enabled": False,
    }
    if invoice_header_reference:
        record["invoice_header_reference"] = invoice_header_reference
    return _write_invoice(work, record, counter_id, external_key)


def cash_sell(work: Work, body: d.CashSell | d.CashSellItems):
    from .invoice_prefixes import reserve

    company = pos_catalogue.COMPANY
    if not can_use(work.actor, company["id"]):
        raise HTTPException(403, "No access to the Cash Sell register")
    if body.photo_file_id:
        photo = work.read("file_metadata", body.photo_file_id, required=False) or {}
        if (photo.get("status") != "ready" or photo.get("purpose") != "cash_sell_photo"
                or photo.get("uploaded_by") != work.actor["id"]
                or photo.get("content_type") not in {"image/jpeg", "image/png", "image/webp"}):
            raise HTTPException(422, "Use your completed upload of a Cash Sell product photo")
        if photo.get("invoice_id"):
            raise HTTPException(409, "This product photo is already attached to an invoice")
        work.put("file_metadata", body.photo_file_id, {**photo, "invoice_id": work.id})
    prefix = reserve(work, pos_catalogue.CASH_SELL_OWNER, "Cash Sell", pos_catalogue.CASH_SELL_PREFIX, None)
    counter_id = _invoice_counter_id(None, prefix)
    value = _next_invoice_sequence(work, counter_id)
    items = body.items if isinstance(body, d.CashSellItems) else [body]
    lines = [{
        "product_id": f"cash-sell-description-{index + 1}" if index else "cash-sell-description",
        "name_en": item.description, "name_ar": "", "barcode": "", "unit": "piece", "qty_milli": 1000,
        "unit_price_fils": item.amount_fils, "gross_fils": item.amount_fils, "total_fils": item.amount_fils,
        "discount_fils": 0, "cost_fils": 0,
    } for index, item in enumerate(items)]
    amount = sum(item.amount_fils for item in items)
    record = {
        "number": f"{prefix}#{value:02d}", "prefix": prefix, "sequence": value, "status": "active", "cash_sell": True,
        "channel_id": company["id"], "branch_id": None, "customer_id": None, "warehouse_id": None,
        "group": "direct", "inventory_tracked": False, "platform": None,
        "company_name_en": company["name_en"], "company_name_ar": company["name_ar"],
        "channel_name_en": company["name_en"], "channel_name_ar": company["name_ar"],
        "branch_name_en": "", "branch_name_ar": "", "customer_name_en": body.customer_name or "Cash Sell",
        "customer_name_ar": body.customer_name or "بيع نقدي",
        "lines": lines, "subtotal_fils": amount, "total_fils": amount, "discount_fils": 0, "discount_bps": 0,
        "discount_type": "none", "cost_fils": 0, "commission_fils": 0, "payment_method": "cash",
        "po_number": None, "external_ref": None, "local_ref": None, "tax_enabled": False,
    }
    if body.photo_file_id:
        record["cash_sell_photo_file_id"] = body.photo_file_id
    if body.customer_contact_number:
        record["customer_contact_number"] = body.customer_contact_number
    if body.customer_address:
        record["customer_address"] = body.customer_address
    return _write_invoice(work, record, counter_id)


def _write_invoice(work, record, counter_id, external_key=None):
    for index, line in enumerate(record["lines"]):
        work.put(f"invoices/{work.id}/lines", f"{index:03d}", line)
    work.source("invoices", record)
    work.put("invoice_state", work.id, {"cancelled": False, "returned": {}, "refund_fils": 0})
    counter = work.read("invoice_counters", counter_id, required=False) or {}
    work.put("invoice_counters", counter_id, {**counter, "last_value": record["sequence"], "tracks_deletions": True})
    if external_key:
        work.put("external_orders", external_key, {"invoice_id": work.id})
    return {"id": work.id, "number": record["number"], "total_fils": record["total_fils"], "channel_id": record["channel_id"],
            "branch_id": record["branch_id"], "channel_name": record["channel_name_en"], "branch_name": record["branch_name_en"]}


def invoice_payment_view(invoice, state):
    """Expose the corrected payment status without changing the issued source."""
    original = invoice.get("payment_method")
    correction = state.get("payment_correction")
    return {"payment_method": "on_account" if correction else original,
            "original_payment_method": original, "payment_correction": correction}


def mark_unpaid(invoice_id):
    def run(work: Work, body: d.MarkUnpaid):
        invoice = work.read("invoices", invoice_id)
        if not can_use(work.actor, invoice.get("channel_id"), invoice.get("branch_id")):
            raise HTTPException(403, "No access to this invoice")
        if (invoice.get("schema_version") != 2 or invoice.get("inventory_tracked") is not False
                or invoice.get("channel_id") != pos_catalogue.CHANNEL_ID
                or not pos_catalogue.customer(invoice.get("customer_id"), db=work.db)):
            raise HTTPException(409, "Only current company invoices support this payment correction")
        state = work.read("invoice_state", invoice_id)
        if state.get("cancelled") or invoice.get("status", "active") != "active":
            raise HTTPException(409, "Only active invoices can be marked unpaid")
        if state.get("payment_correction") or invoice.get("payment_method") not in {"cash", "bank_transfer", "cheque"}:
            raise HTTPException(409, "This invoice is already unpaid or has a payment correction")
        total = invoice.get("total_fils")
        if type(total) is not int or total < 0:
            raise HTTPException(409, "Invoice has an invalid total; review it before correcting payment")
        if body.expected_total_fils is not None and body.expected_total_fils != total:
            raise HTTPException(409, "Invoice total changed; reload the invoice before correcting payment")
        reference = f'REV / POS / {invoice["number"]}'
        correction = {
            "invoice_id": invoice_id, "customer_id": invoice["customer_id"], "number": invoice["number"],
            "total_fils": total, "original_payment_method": invoice["payment_method"],
            "payment_method": "on_account", "reference": reference, "reason": body.reason,
        }
        source = work.source("invoice_payment_corrections", correction)
        projection = {"id": work.id, **source}
        balance = account(work, invoice["customer_id"], total)
        work.put("invoice_state", invoice_id, {**state, "payment_correction": projection})
        return {"id": invoice_id, "number": invoice["number"], "customer_id": invoice["customer_id"],
                "total_fils": total, "payment_method": "on_account", "original_payment_method": invoice["payment_method"],
                "correction_id": work.id, "payment_correction": projection, "balance_fils": balance}
    return run


def _reverse_invoice(work, invoice_id, invoice, state, reason):
    if invoice.get("inventory_tracked", True):
        for line in invoice["lines"]:
            work.stock(invoice["warehouse_id"], line["product_id"], line["qty_milli"], "cancellation", line["cost_fils"])
    payment_method = invoice_payment_view(invoice, state)["payment_method"]
    if payment_method == "on_account":
        account(work, invoice["customer_id"], -invoice["total_fils"])
    work.source("cancellations", {**{k: invoice[k] for k in (
        "number", "channel_id", "branch_id", "group", "subtotal_fils", "discount_fils", "total_fils", "cost_fils", "commission_fils")},
        "invoice_id": invoice_id, "customer_id": invoice.get("customer_id"), "reason": reason,
        "payment_method": payment_method}, invoice_id)


def cancellation(invoice_id):
    def run(work: Work, body: d.Cancel):
        invoice = work.read("invoices", invoice_id)
        if invoice.get("schema_version") != 2:
            raise HTTPException(409, "Legacy invoice requires migration/review")
        state = work.read("invoice_state", invoice_id)
        if not can_use(work.actor, invoice["channel_id"], invoice["branch_id"]):
            raise HTTPException(403, "No access to this invoice")
        if state["cancelled"] or state.get("returned"):
            raise HTTPException(409, "Invoice already cancelled or has returns")
        _reverse_invoice(work, invoice_id, invoice, state, body.reason)
        work.put("invoice_state", invoice_id, {**state, "cancelled": True})
        return {"id": invoice_id, "number": invoice["number"], "status": "cancelled"}
    return run


def can_delete_invoice(invoice, state):
    return (invoice.get("schema_version") == 2 and not state.get("deleted")
            and (bool(state.get("cancelled")) or (invoice.get("status", "active") == "active"
                and not state.get("returned") and not state.get("refund_fils"))))


def _rewind_invoice_counter(work, invoice_id, invoice):
    counter_id = _invoice_counter_id(invoice.get("customer_id"), invoice.get("prefix"))
    counter = work.read("invoice_counters", counter_id, required=False)
    if not counter:
        return
    last_value = int(counter.get("last_value", 0))
    if counter.get("tracks_deletions") and invoice.get("sequence") != last_value:
        return
    sequence = _last_retained_invoice_sequence(work, counter_id, last_value, deleting_id=invoice_id)
    work.put("invoice_counters", counter_id, {**counter, "last_value": sequence, "tracks_deletions": True})


def delete_invoice(invoice_id):
    def run(work: Work, body: d.InvoiceDeletion):
        if not is_admin(work.actor):
            raise HTTPException(403, "Admin access required")
        invoice = work.read("invoices", invoice_id)
        state = work.read("invoice_state", invoice_id, required=False)
        if state is None or not can_delete_invoice(invoice, state):
            raise HTTPException(409, "This invoice has already been deleted or requires review before deletion")
        if body.expected_revision != invoice.get("revision", 0):
            raise HTTPException(409, "This invoice has changed. Reload it before deleting.")
        if not state.get("cancelled"):
            _reverse_invoice(work, invoice_id, invoice, state, body.reason)
        _rewind_invoice_counter(work, invoice_id, invoice)
        work.put("invoice_state", invoice_id, {**state, "cancelled": True, "deleted": True})
        work.source("invoice_deletions", {"invoice_id": invoice_id, "number": invoice["number"],
                    "customer_id": invoice.get("customer_id"), "reason": body.reason}, invoice_id)
        return {"id": invoice_id, "number": invoice["number"], "status": "deleted"}
    return run


def production(work: Work, body: d.Produce):
    work.warehouse(body.warehouse_id)
    product = work.read("products", body.product_id, active=True)
    bom = work.read("boms", body.product_id)
    if product.get("kind") != "finished":
        raise HTTPException(422, "Production output must be a finished product")
    cost = 0
    for component in bom["components"]:
        material = work.read("products", component["material_id"], active=True)
        if material.get("kind") != "raw":
            raise HTTPException(422, "BOM components must be raw materials")
        exact = component["qty_milli"] * body.qty_milli
        if exact % 1000:
            raise HTTPException(422, "Production component quantity exceeds thousandth precision")
        cost += work.stock(body.warehouse_id, component["material_id"], -(exact // 1000), "production_consumption")
    work.stock(body.warehouse_id, body.product_id, body.qty_milli, "production_output", cost)
    work.source("production_batches", {**body.model_dump(), "recipe": bom, "cost_fils": cost})
    return {"id": work.id, "cost_fils": cost}


def adjustment(work: Work, body: d.Adjustment, damaged=False):
    work.warehouse(body.warehouse_id)
    work.read("products", body.product_id, active=True)
    if damaged and body.delta_milli >= 0:
        raise HTTPException(422, "Damage must remove available stock")
    value = d.rounded_ratio(body.unit_cost_fils * max(body.delta_milli, 0), 1000)
    cost = work.stock(body.warehouse_id, body.product_id, body.delta_milli, "damage" if damaged else "adjustment", value)
    work.source("damaged_stock" if damaged else "adjustments", {**body.model_dump(), "cost_fils": cost})
    return {"id": work.id, "cost_fils": cost}


def transfer(work: Work, body: d.Transfer):
    if body.from_warehouse_id == body.to_warehouse_id:
        raise HTTPException(422, "Select different warehouses")
    for warehouse in (body.from_warehouse_id, body.to_warehouse_id):
        work.warehouse(warehouse)
    work.read("products", body.product_id, active=True)
    cost = work.stock(body.from_warehouse_id, body.product_id, -body.qty_milli, "transfer_out")
    work.stock(body.to_warehouse_id, body.product_id, body.qty_milli, "transfer_in", cost)
    work.source("transfers", {**body.model_dump(), "cost_fils": cost})
    return {"id": work.id}


def returned(work: Work, body: d.Return):
    invoice = work.read("invoices", body.invoice_id)
    if invoice.get("schema_version") != 2:
        raise HTTPException(409, "Legacy invoice requires migration/review")
    state = work.read("invoice_state", body.invoice_id)
    simple = invoice.get("inventory_tracked") is False
    if body.customer_id and body.customer_id != invoice.get("customer_id"):
        raise HTTPException(422, "Invoice does not belong to the selected company")
    if simple:
        if body.branch_id is not None:
            raise HTTPException(422, "This invoice does not use branches")
        if not invoice.get("customer_id"):
            raise HTTPException(409, "Invoice has no company account to credit")
        if body.qty_milli % 1000:
            raise HTTPException(422, "Return whole units for this invoice")
        warehouse = None
    else:
        _, _, warehouse = scoped(work, invoice["channel_id"], body.branch_id or invoice["branch_id"])
    if not can_use(work.actor, invoice["channel_id"], invoice["branch_id"]):
        raise HTTPException(403, "No access to original invoice")
    if state["cancelled"]:
        raise HTTPException(409, "Cannot return a cancelled invoice")
    from datetime import timedelta
    today = (work.now + timedelta(hours=3)).date()
    return_date = body.date or today
    if body.date and return_date > today:
        raise HTTPException(422, "Record goods returns on their actual date, not a future date")
    invoice_stamp = invoice["created_at"]
    if isinstance(invoice_stamp, str):
        invoice_stamp = datetime.fromisoformat(invoice_stamp.replace("Z", "+00:00"))
    if invoice_stamp.tzinfo is None:
        invoice_stamp = invoice_stamp.replace(tzinfo=timezone.utc)
    if simple and return_date < (invoice_stamp + timedelta(hours=3)).date():
        raise HTTPException(422, "Return date cannot be before the invoice date")
    line = next((line for line in invoice["lines"] if line["product_id"] == body.product_id), None)
    if not line:
        raise HTTPException(422, "Product is not on the original invoice")
    prior = state.get("returned", {}).get(body.product_id, {"qty_milli": 0, "refund_fils": 0, "cost_fils": 0, "commission_fils": 0})
    qty = prior["qty_milli"] + body.qty_milli
    if qty > line["qty_milli"]:
        raise HTTPException(409, "Return quantity exceeds the unreturned invoice quantity")
    # Cumulative rounding prevents many tiny returns from creating extra fils.
    refund_total = d.rounded_ratio(line["total_fils"] * qty, line["qty_milli"])
    cost_total = d.rounded_ratio(line["cost_fils"] * qty, line["qty_milli"])
    refund, cost = refund_total - prior["refund_fils"], cost_total - prior["cost_fils"]
    if simple or invoice.get("payment_method") == "on_account":
        account(work, invoice["customer_id"], -refund)
    # Commission is conservatively retained until platform settlement confirms a reversal.
    if body.condition == "good" and not simple:
        work.stock(warehouse, body.product_id, body.qty_milli, "return_good", cost)
    number = f'RET-{work.id[:12].upper()}'
    record = {**body.model_dump(mode="json"), "channel_id": invoice["channel_id"], "warehouse_id": warehouse,
              "customer_id": invoice.get("customer_id"),
              "group": invoice["group"], "invoice_number": invoice["number"], "name_en": line["name_en"],
              "name_ar": line.get("name_ar", ""), "barcode": line.get("barcode", ""),
              "number": number, "refund_fils": refund, "cost_fils": cost, "at": work.now}
    if simple:
        record.update(date=return_date.isoformat(), settlement="account_credit", inventory_tracked=False)
    work.source("returns", record)
    if body.condition == "damaged" and not simple:
        # Already removed by sale; do not deduct sellable stock a second time.
        work.source("damaged_stock", {**record, "from_return": True})
    work.put("invoice_state", body.invoice_id, {**state,
        "returned": {**state.get("returned", {}), body.product_id: {
            "qty_milli": qty, "refund_fils": refund_total, "cost_fils": cost_total}},
        "refund_fils": state.get("refund_fils", 0) + refund})
    return {"id": work.id, "number": number, "refund_fils": refund,
            "customer_id": invoice.get("customer_id"), **({"settlement": "account_credit"} if simple else {})}


def company_return(work: Work, body: d.CompanyReturn):
    """Allocate several returned products against the oldest eligible sales."""
    from .return_allocation import candidates, available_line, KUWAIT
    if body.date > work.now.astimezone(KUWAIT).date():
        raise HTTPException(422, "Record goods returns on their actual date, not a future date")

    number = f'RET-{work.id[:12].upper()}'
    allocations = []
    total = 0
    customer_candidates = candidates(work.db, body.customer_id, body.date, actor=work.actor, work=work)

    for line_index, item in enumerate(body.items):
        remaining = item.qty_milli
        item_plan = []
        for candidate in customer_candidates:
            invoice = candidate["invoice"]
            line = next((row for row in invoice.get("lines", []) if row.get("product_id") == item.product_id), None)
            if not line:
                continue
            state = candidate["state"]
            available = available_line(line, state)
            take = min(remaining, available["remaining_milli"])
            if not take:
                continue
            quantity = available["returned_qty_milli"] + take
            refund_total = d.rounded_ratio(line["total_fils"] * quantity, line["qty_milli"])
            refund = refund_total - available["returned_refund_fils"]
            cost = line.get("cost_fils", 0)
            if type(cost) is not int or cost < 0:
                raise HTTPException(409, "Invoice cost needs review before returning goods")
            prior = state.get("returned", {}).get(item.product_id, {})
            cost_total = d.rounded_ratio(cost * quantity, line["qty_milli"])
            prior_cost = prior.get("cost_fils", 0)
            item_plan.append({**candidate, "line": line, "qty_milli": take, "quantity": quantity,
                              "refund_fils": refund, "refund_total": refund_total,
                              "cost_fils": cost_total - prior_cost, "cost_total": cost_total})
            remaining -= take
            if not remaining:
                break
        if remaining:
            raise HTTPException(409, "Return quantity exceeds this company's remaining sold quantity for the selected date")

        for allocation_index, row in enumerate(item_plan):
            invoice, state, line = row["invoice"], row["state"], row["line"]
            ident = f'{work.id}-{line_index:02d}-{allocation_index:03d}'
            record = {"customer_id": body.customer_id, "invoice_id": row["id"], "product_id": item.product_id,
                      "qty_milli": row["qty_milli"], "condition": item.condition, "date": body.date.isoformat(),
                      "reason": body.reason, "channel_id": invoice["channel_id"], "branch_id": None,
                      "warehouse_id": None, "group": invoice["group"], "invoice_number": invoice["number"],
                      "name_en": line["name_en"], "name_ar": line.get("name_ar", ""), "barcode": line.get("barcode", ""),
                      "number": number, "refund_fils": row["refund_fils"], "cost_fils": row["cost_fils"],
                      "settlement": "account_credit", "inventory_tracked": False, "at": work.now,
                      "return_group_id": work.id, "automatic_allocation": True,
                      "invoice_reference": body.invoice_reference}
            work.source("returns", record, ident)
            work.put("invoice_state", row["id"], {**state,
                "returned": {**state.get("returned", {}), item.product_id: {
                    "qty_milli": row["quantity"], "refund_fils": row["refund_total"], "cost_fils": row["cost_total"]}},
                "refund_fils": state.get("refund_fils", 0) + row["refund_fils"]})
            allocations.append({"return_id": ident, "invoice_id": row["id"], "invoice_number": invoice["number"],
                                "qty_milli": row["qty_milli"], "refund_fils": row["refund_fils"],
                                "product_id": item.product_id})
            total += row["refund_fils"]

    if body.expected_refund_fils is not None and total != body.expected_refund_fils:
        raise HTTPException(409, "Return credit changed; refresh the products before recording this return")
    balance = account(work, body.customer_id, -total)
    result = {"id": work.id, "number": number, "customer_id": body.customer_id,
              "product_id": body.items[0].product_id, "qty_milli": sum(row.qty_milli for row in body.items),
              "refund_fils": total, "settlement": "account_credit", "balance_fils": balance,
              "allocations": allocations, "invoice_reference": body.invoice_reference,
              "items": [row.model_dump(mode="json") for row in body.items]}
    work.source("company_returns", {**body.model_dump(mode="json"), **result})
    return result


def edit_standalone_company_return(return_id):
    def run(work: Work, body: d.StandaloneCompanyReturnEdit):
        previous = work.read("company_returns", return_id)
        if not can_use(work.actor, previous.get("channel_id") or pos_catalogue.CHANNEL_ID, previous.get("branch_id")):
            raise HTTPException(403, "No access to this goods return")
        if previous.get("standalone_company_return") is not True:
            raise HTTPException(409, "This goods return is linked to a sale and cannot be edited here")
        if previous.get("customer_id") != body.customer_id:
            raise HTTPException(422, "The company on a recorded goods return cannot change")
        if previous.get("revision", 0) != body.expected_revision:
            raise HTTPException(409, "This goods return has changed. Reload the records before editing again.")
        if body.remove_receipt and body.receipt_file_id:
            raise HTTPException(422, "Choose whether to remove or replace the receipt")
        return standalone_company_return(work, body, return_id=return_id, previous=previous)
    return run


def delete_standalone_company_return(return_id):
    def run(work: Work, body: d.RecordRevision):
        previous = work.read("company_returns", return_id)
        if not can_use(work.actor, previous.get("channel_id") or pos_catalogue.CHANNEL_ID, previous.get("branch_id")):
            raise HTTPException(403, "No access to this goods return")
        if previous.get("standalone_company_return") is not True:
            raise HTTPException(409, "This goods return is linked to a sale and cannot be deleted here")
        if previous.get("revision", 0) != body.expected_revision:
            raise HTTPException(409, "This goods return has changed. Reload the records before deleting it.")

        customer_id, refund = previous.get("customer_id"), previous.get("refund_fils")
        query = work.db.collection("returns").where("return_group_id", "==", return_id).limit(41)
        lines = {snapshot.id: snapshot.to_dict() for snapshot in work.tx.get(query)}
        if (not customer_id or type(refund) is not int or refund < 0 or not 1 <= len(lines) <= 40
                or len(lines) != len(previous.get("items") or [])
                or any(line.get("standalone_company_return") is not True or line.get("invoice_id")
                       or line.get("inventory_tracked") is not False or line.get("warehouse_id") or line.get("settlement") != "account_credit"
                       or line.get("customer_id") != customer_id or line.get("revision", 0) != body.expected_revision
                       or type(line.get("refund_fils")) is not int or line["refund_fils"] < 0 for line in lines.values())
                or sum(line["refund_fils"] for line in lines.values()) != refund):
            raise HTTPException(409, "The goods return and its credit need review before deletion")

        current_balance = work.read("customer_account_balances", customer_id, required=False) or {}
        if type(current_balance.get("balance_fils")) is not int:
            raise HTTPException(409, "The company balance needs review before deletion")
        balance = account(work, customer_id, refund)
        work.source("company_return_deletions", {"return_id": return_id, "before": previous, "lines": lines}, return_id)
        for ident in lines:
            work.tx.delete(work.ref("returns", ident))
        work.tx.delete(work.ref("company_returns", return_id))
        return {"id": return_id, "balance_fils": balance}
    return run


def standalone_company_return(work: Work, body: d.StandaloneCompanyReturn, *, return_id=None, previous=None):
    """Save a standalone return and apply its change to the company credit."""
    from .reporting import KUWAIT

    if body.date > work.now.astimezone(KUWAIT).date():
        raise HTTPException(422, "Record goods returns on their actual date, not a future date")
    channel = pos_catalogue.CHANNEL_ID
    if not can_use(work.actor, channel, body.branch_id):
        raise HTTPException(403, "No access to company returns")

    return_id = return_id or work.id
    original = previous or {}
    old_file_id = original.get("receipt_file_id")
    file_id = body.receipt_file_id or old_file_id
    if isinstance(body, d.StandaloneCompanyReturnEdit) and body.remove_receipt:
        file_id = None
    changes_branch = body.branch_id and body.branch_id != original.get("branch_id")
    paths = [(pos_catalogue.CATALOGUE_COLLECTION, body.customer_id), ("customer_account_balances", body.customer_id)]
    if changes_branch:
        paths.append((CUSTOMER_BRANCH_COLLECTION, body.branch_id))
    if old_file_id != file_id:
        paths.extend(("file_metadata", ident) for ident in (old_file_id, file_id) if ident)
    work.prefetch(paths)

    catalogue = work.read(pos_catalogue.CATALOGUE_COLLECTION, body.customer_id, required=False)
    customer = pos_catalogue.customer_from_catalogue(body.customer_id, catalogue)
    if not customer:
        raise HTTPException(404, "Customer/company not found")
    branch = {}
    if previous and previous.get("branch_id") == body.branch_id:
        branch = {"name_en": previous.get("branch_name_en", ""), "name_ar": previous.get("branch_name_ar", "")}
    elif body.branch_id:
        branch = work.read(CUSTOMER_BRANCH_COLLECTION, body.branch_id, required=False) or {}
        if branch.get("customer_id") != body.customer_id or branch.get("active") is False:
            raise HTTPException(422, "Select an active branch belonging to this company")
    branch_fields = {"branch_id": body.branch_id, "branch_name_en": branch.get("name_en", ""),
                     "branch_name_ar": branch.get("name_ar", "")}
    receipt = None
    if file_id and file_id != old_file_id:
        receipt = work.read("file_metadata", file_id, required=False) or {}
        if (receipt.get("status") != "ready" or receipt.get("purpose") != "goods_return_receipt"
                or receipt.get("uploaded_by") != work.actor["id"]):
            raise HTTPException(422, "Use your completed upload of a goods return receipt")
        if receipt.get("return_group_id"):
            raise HTTPException(409, "This receipt is already attached to another return")
    old_receipt = None
    if old_file_id and old_file_id != file_id:
        old_receipt = work.read("file_metadata", old_file_id, required=False)
        if old_receipt and (old_receipt.get("purpose") != "goods_return_receipt"
                            or old_receipt.get("return_group_id") != return_id):
            raise HTTPException(409, "This receipt link needs review before it can be changed")
    products = {product["id"]: product for product in customer["products"]}
    saved_lines = previous.get("items", []) if previous else []
    saved_products = {line["product_id"]: line for line in saved_lines}
    number = previous["number"] if previous else f'RET-{return_id[:12].upper()}'
    reference = body.invoice_reference or None
    lines = []
    for item in body.items:
        product = saved_products.get(item.product_id) or products.get(item.product_id)
        if product is None:
            raise HTTPException(422, "Select a product from this company's catalogue")
        unit_price = product.get("unit_price_fils", product.get("sale_price_fils"))
        if type(unit_price) is not int or unit_price < 0:
            raise HTTPException(409, "The product's return price needs review")
        credit = d.rounded_ratio(unit_price * item.qty_milli, 1000)
        lines.append({**item.model_dump(mode="json"), "name_en": product["name_en"],
                      "name_ar": product.get("name_ar", ""), "barcode": product.get("barcode", ""),
                      "unit_price_fils": unit_price, "refund_fils": credit})

    total = sum(line["refund_fils"] for line in lines)
    if total > 1_000_000_000:
        raise HTTPException(422, "Return credit exceeds the supported amount")
    if body.expected_refund_fils is not None and body.expected_refund_fils != total:
        raise HTTPException(409, "Company product prices changed. Review the updated return credit.")
    previous_credit = previous["refund_fils"] if previous else 0
    balance = account(work, body.customer_id, previous_credit - total)
    source = {"schema_version": 2, "actor_uid": original.get("actor_uid", work.actor["id"]),
              "created_at": original.get("created_at", work.now)}
    if previous:
        source.update(revision=original.get("revision", 0) + 1, updated_at=work.now)
    for index, line in enumerate(lines):
        work.put("returns", f"{return_id}-{index:02d}", {**source, **line, "customer_id": body.customer_id, "invoice_id": None,
                    "invoice_reference": reference, "number": number, "return_group_id": return_id,
                    "standalone_company_return": True, "date": body.date.isoformat(), "reason": body.reason,
                    "channel_id": channel, "group": "direct", **branch_fields, "warehouse_id": None,
                    "at": source["created_at"], "cost_fils": 0, "inventory_tracked": False, "settlement": "account_credit"})
    for index in range(len(lines), len(saved_lines)):
        work.tx.delete(work.ref("returns", f"{return_id}-{index:02d}"))
    result = {"id": return_id, "number": number, "customer_id": body.customer_id, "invoice_reference": reference,
              "created_at": source["created_at"],
              "qty_milli": sum(item.qty_milli for item in body.items), "items": lines,
              "refund_fils": total, "balance_fils": balance, "settlement": "account_credit", **branch_fields}
    if receipt:
        result["receipt_filename"] = receipt["original_filename"]
        work.put("file_metadata", file_id, {**receipt, "return_group_id": return_id})
    elif file_id and previous and previous.get("receipt_filename"):
        result["receipt_filename"] = previous["receipt_filename"]
    if old_receipt:
        work.put("file_metadata", old_file_id, {**old_receipt, "return_group_id": None})
    if previous:
        result["revision"] = source["revision"]
        work.source("company_return_revisions", {"return_id": return_id, "revision": result["revision"], "before": previous})
    fields = body.model_dump(mode="json", exclude={"expected_revision", "remove_receipt"})
    work.put("company_returns", return_id, {**source, **fields, **result, "receipt_file_id": file_id,
                                            "channel_id": channel, "standalone_company_return": True})
    return result


def unlinked_return(work: Work, body: d.UnlinkedReturn):
    channel, _, warehouse = scoped(work, body.channel_id, body.branch_id)
    product = work.read("products", body.product_id, active=True)
    cost = d.rounded_ratio(body.unit_cost_fils * body.qty_milli, 1000)
    if body.condition == "good":
        work.stock(warehouse, body.product_id, body.qty_milli, "unlinked_return_good", cost)
    record = {**body.model_dump(), "group": channel["group"], "warehouse_id": warehouse,
              "name_en": product["name_en"], "cost_fils": cost, "at": work.now,
              "unlinked": True, "cost_is_manual_estimate": True}
    work.source("returns", record)
    if body.condition == "damaged":
        work.source("damaged_stock", {**record, "from_return": True})
    return {"id": work.id, "refund_fils": body.refund_fils, "unlinked": True}


def purchase(work: Work, body: d.Purchase):
    work.read("suppliers", body.supplier_id, active=True)
    work.warehouse(body.warehouse_id)
    reference_key = key(body.supplier_id, body.supplier_reference)
    if work.read("supplier_references", reference_key, required=False):
        raise HTTPException(409, "Supplier invoice reference is already received")
    balance = work.read("supplier_balances", body.supplier_id, required=False) or {"outstanding_fils": 0}
    lines = []
    for item in body.items:
        product = work.read("products", item.product_id, active=True)
        cost = d.rounded_ratio(item.unit_cost_fils * item.qty_milli, 1000)
        work.stock(body.warehouse_id, item.product_id, item.qty_milli, "purchase", cost)
        lines.append({**item.model_dump(), "name_en": product["name_en"], "total_fils": cost})
    total = sum(line["total_fils"] for line in lines)
    work.source("purchases", {**body.model_dump(mode="json", exclude={"items"}), "lines": lines, "amount_fils": total})
    work.put("supplier_balances", body.supplier_id, {"outstanding_fils": balance["outstanding_fils"] + total})
    work.put("supplier_references", reference_key, {"purchase_id": work.id})
    return {"id": work.id, "amount_fils": total}


def supplier_payment(work: Work, body: d.SupplierPayment):
    work.read("suppliers", body.supplier_id, active=True)
    balance = work.read("supplier_balances", body.supplier_id, required=False) or {"outstanding_fils": 0}
    if body.amount_fils > balance["outstanding_fils"]:
        raise HTTPException(409, "Payment exceeds supplier outstanding balance")
    work.source("supplier_payments", body.model_dump(mode="json"))
    work.put("supplier_balances", body.supplier_id, {"outstanding_fils": balance["outstanding_fils"] - body.amount_fils})
    return {"id": work.id}


def expense_vendor(work: Work, body: d.ExpenseVendor):
    name = normalized_name(body.name)
    default = next((vendor for vendor in DEFAULT_VENDORS if vendor["name"].casefold() == name.casefold()), None)
    ident = default["id"] if default else key("expense-vendor", name.casefold())
    existing = work.read("expense_vendors", ident, required=False)
    if existing and existing.get("active", True):
        return {"id": ident, "name": existing["name"]}
    if default and not existing:
        return dict(default)
    name = (default or existing or {}).get("name", name)
    work.source("expense_vendors", {"name": name, "active": True}, ident)
    return {"id": ident, "name": name}


def delete_expense_vendor(ident):
    def run(work: Work, body):
        vendor = work.read("expense_vendors", ident, required=False) or default_vendor(ident)
        if not vendor:
            raise HTTPException(404, "Vendor not found")
        work.put("expense_vendors", ident, {**vendor, "active": False, "updated_at": work.now})
        return {"id": ident}
    return run


def _expense_fields(work: Work, body: d.Expense, previous=None):
    previous = previous or {}
    vendor_name = ""
    if body.vendor_id:
        if body.vendor_id == previous.get("vendor_id") and previous.get("vendor_name"):
            vendor_name = previous["vendor_name"]
        else:
            vendor = work.read("expense_vendors", body.vendor_id, required=False) or default_vendor(body.vendor_id)
            if not vendor:
                raise HTTPException(404, "Vendor not found")
            if vendor.get("active") is False:
                raise HTTPException(422, "Select an active vendor")
            vendor_name = vendor["name"]
    if body.receipt_file_id and body.receipt_file_id != previous.get("receipt_file_id"):
        file = work.read("file_metadata", body.receipt_file_id)
        if file.get("uploaded_by") != work.actor["id"] or file.get("purpose") != "expense_receipt" or file.get("status") != "ready":
            raise HTTPException(422, "Receipt must be your completed private expense upload")
    return {**body.model_dump(mode="json", exclude={"expected_revision"}), "vendor_name": vendor_name}


def expense(work: Work, body: d.Expense):
    work.source("expenses", _expense_fields(work, body))
    return {"id": work.id}


def edit_expense(expense_id):
    def run(work: Work, body: d.ExpenseEdit):
        previous = work.read("expenses", expense_id)
        revision = previous.get("revision", 0)
        if revision != body.expected_revision:
            raise HTTPException(409, "This expense has changed. Reload the records before editing again.")
        fields = _expense_fields(work, body, previous)
        if "amount" in previous:
            fields["amount"] = body.amount_fils / 1000
        work.put("expenses", expense_id, {**previous, **fields, "revision": revision + 1, "updated_at": work.now})
        work.source("expense_revisions", {"expense_id": expense_id, "revision": revision + 1, "before": previous})
        return {"id": expense_id, "revision": revision + 1}
    return run


def delete_expense(expense_id):
    def run(work: Work, body: d.RecordRevision):
        previous = work.read("expenses", expense_id)
        if previous.get("revision", 0) != body.expected_revision:
            raise HTTPException(409, "This expense has changed. Reload the records before deleting it.")
        work.source("expense_deletions", {"expense_id": expense_id, "before": previous}, expense_id)
        work.tx.delete(work.ref("expenses", expense_id))
        return {"id": expense_id}
    return run


def customer_payment(work: Work, body: d.CustomerPayment):
    if body.receipt_file_id:
        file = work.read("file_metadata", body.receipt_file_id)
        if file.get("uploaded_by") != work.actor["id"] or file.get("purpose") != "payment_receipt" or file.get("status") != "ready":
            raise HTTPException(422, "Payment slip must be your completed private payment upload")
    from datetime import timedelta
    if body.date > (work.now + timedelta(hours=3)).date():
        raise HTTPException(422, "Record customer payments on their actual date, not a future date")
    existing_customer = work.read("customers", body.customer_id, required=False, active=True)
    if existing_customer is None:
        configured = pos_catalogue.customer(body.customer_id, db=work.db)
        if not configured:
            raise HTTPException(404, "Customer/company not found")
        from .invoice_prefixes import reserve
        prefix = reserve(work, body.customer_id, configured["name_en"], configured["prefix"], None)
        work.put("customers", body.customer_id, {k: v for k, v in configured.items() if k != "products"} |
                 {"prefix": prefix, "active": True, "schema_version": 2})
    reference_key = key(body.customer_id, body.kind, body.reference.casefold())
    if work.read("customer_payment_references", reference_key, required=False):
        raise HTTPException(409, "This customer payment reference is already recorded")
    current = work.read("customer_account_balances", body.customer_id, required=False) or {"balance_fils": 0}
    if body.kind == "refund" and body.amount_fils > max(0, -current["balance_fils"]):
        raise HTTPException(409, "Refund exceeds the customer's available credit balance")
    balance = account(work, body.customer_id, body.amount_fils if body.kind == "refund" else -body.amount_fils)
    work.source("customer_payments", body.model_dump(mode="json"))
    work.put("customer_payment_references", reference_key, {"payment_id": work.id})
    return {"id": work.id, "customer_id": body.customer_id, "kind": body.kind,
            "amount_fils": body.amount_fils, "balance_fils": balance, "reference": body.reference}
