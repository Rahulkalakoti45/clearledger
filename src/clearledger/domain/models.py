"""Core AP domain: vendors, contracts, purchase orders, receipts, invoices and exceptions.

Everything here is plain data. Business rules live in `matching` (what is wrong with an
invoice) and `agent` (what to do about it).
"""

from __future__ import annotations

import re
from datetime import date
from enum import StrEnum
from unicodedata import category

from pydantic import BaseModel, Field

BUYER_NAME = "Deccan Fresh Foods Pvt Ltd"
BUYER_GSTIN = "36AADCD7712K1Z4"
BUYER_STATE_CODE = "36"  # Telangana


def same_text(name: str) -> str:
    """Names equal apart from capitals and punctuation get the same key.

    "5-ply Carton" is "5 PLY CARTON". "Pipe 1.5" is not "Pipe 15": points inside numbers count.
    """
    text = re.sub(r"(?<!\d)[./]|[./](?!\d)", " ", name.casefold())
    # Marks carry the vowels of Indian scripts, so they are kept with the letters.
    kept = (c if c.isalnum() or c in "./" or category(c)[0] == "M" else " " for c in text)
    return " ".join("".join(kept).split())


class ExceptionType(StrEnum):
    PRICE_VARIANCE = "PRICE_VARIANCE"
    QTY_MISMATCH = "QTY_MISMATCH"
    FREIGHT_CHARGE = "FREIGHT_CHARGE"
    TAX_RATE_MISMATCH = "TAX_RATE_MISMATCH"
    GSTIN_MISMATCH = "GSTIN_MISMATCH"
    DUPLICATE = "DUPLICATE"


class Resolution(StrEnum):
    APPROVE = "APPROVE"  # accept the deviation; invoice moves to the payment-release queue
    HOLD = "HOLD"  # park until something arrives (e.g. the second goods receipt)
    DISPUTE = "DISPUTE"  # send back to the vendor / raise a debit note
    BLOCK = "BLOCK"  # never pay (duplicate, suspected fraud)


class Vendor(BaseModel):
    id: str
    name: str
    gstin: str
    state: str
    category: str

    @property
    def state_code(self) -> str:
        return self.gstin[:2]


class Contract(BaseModel):
    vendor_id: str
    version: int
    effective_from: date
    unit_prices: dict[str, float]
    freight_included: bool = False
    notes: str = ""


class LineItem(BaseModel):
    sku: str
    description: str
    hsn: str
    qty: float
    unit_price: float
    gst_rate: float  # percent, e.g. 18.0

    @property
    def amount(self) -> float:
        return round(self.qty * self.unit_price, 2)


class PurchaseOrder(BaseModel):
    po_number: str
    vendor_id: str
    issued_on: date
    lines: list[LineItem]


class GoodsReceipt(BaseModel):
    grn_number: str
    po_number: str
    received_on: date
    quantities: dict[str, float]


class Invoice(BaseModel):
    id: str = Field(description="Internal, unique id for this received document")
    invoice_number: str = Field(description="The vendor's own invoice number")
    vendor_id: str
    vendor_gstin: str
    po_number: str
    invoice_date: date
    lines: list[LineItem]
    freight: float = 0.0
    cgst: float = 0.0
    sgst: float = 0.0
    igst: float = 0.0

    @property
    def subtotal(self) -> float:
        return round(sum(line.amount for line in self.lines), 2)

    @property
    def tax(self) -> float:
        return round(self.cgst + self.sgst + self.igst, 2)

    @property
    def total(self) -> float:
        return round(self.subtotal + self.freight + self.tax, 2)


class ApException(BaseModel):
    """One reason an invoice cannot be paid straight through."""

    type: ExceptionType
    invoice_id: str
    vendor_id: str
    summary: str
    variance_pct: float = 0.0
    amount_at_risk: float = 0.0
    details: dict[str, str | float] = Field(default_factory=dict)
