"""Expense vendors shared by the entry form and the ledger."""

DEFAULT_VENDORS = (
    {"id": "uni-party", "name": "Uni Party"},
    {"id": "al-khuzami-evet-company", "name": "Al Khuzami Evet Company"},
    {"id": "joy", "name": "Joy"},
)


def normalized_name(name: str) -> str:
    return " ".join(name.split())


def default_vendor(ident: str) -> dict | None:
    return next((dict(vendor) for vendor in DEFAULT_VENDORS if vendor["id"] == ident), None)
