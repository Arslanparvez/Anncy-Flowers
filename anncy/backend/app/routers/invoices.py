"""Compatibility imports; active routes and atomic writes live in operations."""
from .operations import router, invoice as create_invoice, cancel
from ..domain import Sale as InvoiceIn
