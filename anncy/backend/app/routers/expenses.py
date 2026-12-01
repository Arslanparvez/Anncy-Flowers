"""Compatibility imports for the atomic expenses API."""
from .operations import router, expense as add_expense
from ..domain import Expense as ExpenseIn
