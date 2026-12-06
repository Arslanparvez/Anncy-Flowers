"""Generate and reserve company prefixes in the customer-save transaction."""
import re
import unicodedata

from fastapi import HTTPException

from ..pos_catalogue import CASH_SELL_OWNER, CASH_SELL_PREFIX
from .ledger import Work


def company_initials(name: str) -> str:
    latin = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()
    words = re.findall(r"[A-Z][A-Z0-9]*", latin)
    if not words:
        return "CUST"
    return ("".join(word[0] for word in words) if len(words) > 1 else words[0][:3])[:8]


def available(work: Work, prefix: str, customer_id: str) -> bool:
    if prefix == "POS" or (prefix == CASH_SELL_PREFIX and customer_id != CASH_SELL_OWNER):
        return False
    reservation = work.read("invoice_prefixes", prefix, required=False)
    if reservation and reservation.get("customer_id") != customer_id:
        return False
    # Protect legacy customers whose prefixes predate reservation documents.
    query = work.db.collection("customers").where("prefix", "==", prefix).limit(2)
    return all(row.id == customer_id for row in work.tx.get(query))


def reserve(work: Work, customer_id: str, name: str, requested: str | None, existing: dict | None) -> str:
    prefix = requested or (existing or {}).get("prefix")
    if prefix:
        prefix = prefix.upper()
        if not available(work, prefix, customer_id):
            if prefix == CASH_SELL_PREFIX and customer_id != CASH_SELL_OWNER:
                raise HTTPException(409, "CS is reserved for Cash Sell invoices")
            detail = "POS is reserved for walk-in sales without a customer/company" if prefix == "POS" else "Prefix is reserved by another company"
            raise HTTPException(409, detail)
    else:
        base = company_initials(name)
        allocation = work.read("invoice_prefix_allocations", base, required=False) or {}
        first = allocation.get("last_suffix", 0) + 1
        # The cursor avoids scanning all earlier reservations for common initials.
        # Explicit or legacy prefixes may occupy upcoming candidates, so check each.
        for suffix in range(first, first + 100):
            digits = str(suffix)
            candidate = base if suffix == 1 else base[:12 - len(digits)] + digits
            if len(digits) >= 12:
                break
            if available(work, candidate, customer_id):
                prefix = candidate
                work.put("invoice_prefix_allocations", base, {"last_suffix": suffix})
                break
        if not prefix:
            raise HTTPException(409, "Could not allocate a company prefix; retry or use a more specific company name")
    work.put("invoice_prefixes", prefix, {"customer_id": customer_id})
    return prefix
