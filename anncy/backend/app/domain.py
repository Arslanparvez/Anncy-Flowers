"""Fixed-point business inputs and deterministic monetary arithmetic."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal
from datetime import date
from datetime import date as Date

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

Id = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_:.\-]+$")]
Fils = Annotated[StrictInt, Field(ge=0, le=1_000_000_000)]
Quantity = Annotated[StrictInt, Field(gt=0, le=1_000_000)]
Payment = Literal["cash", "bank_transfer", "cheque"]
SalePayment = Literal["cash", "bank_transfer", "cheque", "on_account"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RecordRevision(Input):
    expected_revision: Annotated[StrictInt, Field(ge=0)]


class CustomerBranchName(Input):
    name_en: str = Field(default="", max_length=120)
    name_ar: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def require_name(self):
        if not self.name_en and not self.name_ar:
            raise ValueError("Enter the branch name in English or Arabic")
        return self


class CustomerBranchEdit(CustomerBranchName, RecordRevision):
    pass


class SaleItem(Input):
    product_id: Id
    qty_milli: Quantity = Field(multiple_of=1000)
    expected_price_fils: Fils | None = None


class InvoicePricing(Input):
    items: list[SaleItem] = Field(min_length=1, max_length=40)
    discount_type: Literal["none", "percent", "fixed"] = "none"
    discount_bps: Annotated[StrictInt, Field(ge=0, le=10000)] = 0
    discount_fils: Fils = 0
    expected_total_fils: Fils | None = None
    @model_validator(mode="after")
    def distinct(self):
        if len({line.product_id for line in self.items}) != len(self.items):
            raise ValueError("Combine duplicate product lines")
        if self.discount_type != "percent" and self.discount_bps:
            raise ValueError("Percentage only applies to percent discount")
        if self.discount_type != "fixed" and self.discount_fils:
            raise ValueError("Fixed amount only applies to fixed discount")
        return self


class Sale(InvoicePricing):
    channel_id: Id = "anncy"
    branch_id: Id | None = None
    customer_id: Id | None = None
    payment_method: SalePayment
    po_number: str | None = Field(default=None, max_length=100)
    external_ref: str | None = Field(default=None, max_length=120)
    local_ref: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_account(self):
        if self.payment_method == "on_account" and not self.customer_id:
            raise ValueError("On-account sales require a customer/company")
        return self


class CashSellLine(Input):
    description: str = Field(min_length=1, max_length=500)
    amount_fils: Annotated[StrictInt, Field(gt=0, le=1_000_000_000)]


class CashSellDetails(Input):
    photo_file_id: Id | None = None
    customer_name: str | None = Field(default=None, max_length=120)
    customer_contact_number: str | None = Field(default=None, max_length=40, pattern=r"^\+?[\d ().-]*\d[\d ().-]*$")
    customer_address: str | None = Field(default=None, max_length=500)


class CashSell(CashSellLine, CashSellDetails):
    pass


class CashSellItems(CashSellDetails):
    items: list[CashSellLine] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def check_total(self):
        if sum(item.amount_fils for item in self.items) > 1_000_000_000:
            raise ValueError("Cash Sell invoice total cannot exceed 1,000,000 KWD")
        return self


class InvoiceEdit(Input):
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    invoice_date: Date | None = None
    branch_id: Id | None
    po_number: str | None = Field(max_length=100)
    external_ref: str | None = Field(max_length=120)
    pricing: InvoicePricing | None = None
    cash_details: CashSellItems | None = None
    reason: str = Field(min_length=3, max_length=500)


class Cancel(Input):
    reason: str = Field(min_length=3, max_length=500)


class InvoiceDeletion(Cancel):
    expected_revision: Annotated[StrictInt, Field(ge=0)]


class MarkUnpaid(Input):
    reason: str = Field(min_length=3, max_length=500)
    expected_total_fils: Fils | None = None


class InvoiceReceiptProof(Input):
    file_id: Id
    expected_file_id: Id | None = None


class Produce(Input):
    warehouse_id: Id
    product_id: Id
    qty_milli: Quantity


class Component(Input):
    material_id: Id
    qty_milli: Quantity


class Bom(Input):
    components: list[Component] = Field(min_length=1, max_length=40)


class Adjustment(Input):
    warehouse_id: Id
    product_id: Id
    delta_milli: Annotated[StrictInt, Field(ge=-1_000_000, le=1_000_000)]
    unit_cost_fils: Fils = 0
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def nonzero(self):
        if not self.delta_milli:
            raise ValueError("Adjustment must change quantity")
        return self


class Transfer(Input):
    from_warehouse_id: Id
    to_warehouse_id: Id
    product_id: Id
    qty_milli: Quantity
    reason: str = Field(min_length=3, max_length=500)


class Return(Input):
    invoice_id: Id
    product_id: Id
    branch_id: Id | None = None
    customer_id: Id | None = None
    date: Date | None = None
    qty_milli: Quantity
    condition: Literal["good", "damaged"]
    reason: str = Field(min_length=3, max_length=500)


class CompanyReturnLine(Input):
    product_id: Id
    qty_milli: Quantity = Field(multiple_of=1000)
    condition: Literal["good", "damaged"] = "good"


class CompanyReturn(Input):
    customer_id: Id
    invoice_reference: str = Field(min_length=1, max_length=100)
    date: Date
    reason: str = Field(min_length=3, max_length=500)
    items: list[CompanyReturnLine] = Field(default_factory=list, min_length=1, max_length=40)
    expected_refund_fils: Fils | None = None


class StandaloneCompanyReturn(CompanyReturn):
    invoice_reference: str | None = Field(default=None, max_length=100)
    branch_id: Id | None = None
    receipt_file_id: Id | None = None
    items: list[CompanyReturnLine] = Field(min_length=1, max_length=40)


class StandaloneCompanyReturnEdit(StandaloneCompanyReturn):
    expected_revision: Annotated[StrictInt, Field(ge=0)]
    remove_receipt: bool = False


class UnlinkedReturn(Input):
    channel_id: Id
    branch_id: Id
    product_id: Id
    qty_milli: Quantity
    condition: Literal["good", "damaged"]
    reason: str = Field(min_length=10, max_length=500)
    refund_fils: Fils
    unit_cost_fils: Fils
    invoice_number: str | None = Field(default=None, max_length=100)


class PurchaseItem(Input):
    product_id: Id
    qty_milli: Quantity
    unit_cost_fils: Fils


class Purchase(Input):
    supplier_id: Id
    warehouse_id: Id
    supplier_reference: str = Field(min_length=1, max_length=100)
    date: date
    items: list[PurchaseItem] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def distinct(self):
        if len({line.product_id for line in self.items}) != len(self.items):
            raise ValueError("Combine duplicate product lines")
        return self


class SupplierPayment(Input):
    supplier_id: Id
    amount_fils: Annotated[StrictInt, Field(gt=0, le=1_000_000_000)]
    payment_method: Payment
    date: date
    reference: str = Field(default="", max_length=100)


ExpenseCategory = Literal["salaries", "rent", "transportation", "internet", "maintenance", "packaging", "flower_purchases", "other"]


class ExpenseVendor(Input):
    name: str = Field(min_length=1, max_length=120)


class Expense(Input):
    date: date
    description: str = Field(min_length=1, max_length=500)
    amount_fils: Annotated[StrictInt, Field(gt=0, le=1_000_000_000)]
    category: ExpenseCategory
    payment_method: Payment
    receipt_file_id: Id | None = None
    vendor_id: Id | None = None
    bill_id: str = Field(default="", max_length=120)


class ExpenseEdit(Expense):
    expected_revision: Annotated[StrictInt, Field(ge=0)]


class CustomerPayment(Input):
    receipt_file_id: Id | None = None
    customer_id: Id
    amount_fils: Annotated[StrictInt, Field(gt=0, le=1_000_000_000)]
    kind: Literal["receipt", "refund"] = "receipt"
    payment_method: Payment
    date: date
    reference: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=500)


def rounded_ratio(numerator: int, denominator: int) -> int:
    if denominator <= 0 or numerator < 0:
        raise ValueError("Expected a nonnegative ratio")
    return (2 * numerator + denominator) // (2 * denominator)


def quantity_text(qty_milli: int) -> str:
    whole, fraction = divmod(abs(qty_milli), 1000)
    decimal = str(fraction).zfill(3).rstrip("0")
    return f"{'-' if qty_milli < 0 else ''}{whole}" + (f".{decimal}" if decimal else "")


def kwd_to_fils(value) -> int:
    amount = Decimal(str(value)) * 1000
    if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value():
        raise ValueError("KWD must be nonnegative with at most three decimal places")
    return int(amount)


def allocate(total: int, weights: list[int]) -> list[int]:
    """Largest remainder allocation with stable ties; sums exactly to total."""
    denominator = sum(weights)
    if not denominator:
        if total:
            raise ValueError("Cannot allocate against zero")
        return [0] * len(weights)
    parts = [total * weight // denominator for weight in weights]
    order = sorted(range(len(weights)), key=lambda n: (-(total * weights[n] % denominator), n))
    for n in order[:total - sum(parts)]:
        parts[n] += 1
    return parts
