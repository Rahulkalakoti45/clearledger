"""An invoice as read from a document: validated, but not yet matched to our master data."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field

from clearledger.domain.books import Books
from clearledger.domain.models import Invoice, LineItem, same_text


class ExtractionError(RuntimeError):
    """The invoice could not be read reliably; a human must key it in."""


Text = Annotated[str, Field(max_length=200)]
Amount = Annotated[float, Field(ge=0, le=1e10, allow_inf_nan=False)]  # NaN passes every check


class DraftLine(BaseModel):
    description: Text
    hsn: Text
    qty: Annotated[float, Field(gt=0, le=1e7, allow_inf_nan=False)]
    unit_price: Amount
    gst_rate: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class InvoiceDraft(BaseModel):
    vendor_name: Text
    vendor_gstin: Text
    invoice_number: Text
    invoice_date: date
    po_number: Text
    lines: list[DraftLine] = Field(min_length=1, max_length=500)
    freight: Amount = 0.0
    cgst: Amount = 0.0
    sgst: Amount = 0.0
    igst: Amount = 0.0
    grand_total: Amount


def check_arithmetic(draft: InvoiceDraft) -> None:
    subtotal = sum(li.qty * li.unit_price for li in draft.lines)
    total = subtotal + draft.freight + draft.cgst + draft.sgst + draft.igst
    if abs(total - draft.grand_total) > max(2.0, 0.001 * draft.grand_total):
        raise ValueError(
            f"lines + freight + tax = {total:.2f} but grand_total is {draft.grand_total:.2f}; "
            "re-read the quantities, rates and tax lines"
        )


def draft_to_invoice(draft: InvoiceDraft, books: Books, invoice_id: str) -> Invoice:
    """Resolve the vendor and SKUs against master data."""
    vendor = next((v for v in books.vendors.values() if v.gstin == draft.vendor_gstin), None)
    vendor = vendor or next(
        (v for v in books.vendors.values() if v.name.lower() == draft.vendor_name.lower()), None
    )
    if vendor is None:
        raise ExtractionError(f"unknown vendor {draft.vendor_name} / {draft.vendor_gstin}")
    po = books.purchase_orders.get(draft.po_number)
    by_desc = {same_text(li.description): li.sku for li in (po.lines if po else [])}
    lines = [
        LineItem(
            sku=by_desc.get(same_text(dl.description), dl.description[:20].upper()),
            description=dl.description,
            hsn=dl.hsn,
            qty=dl.qty,
            unit_price=dl.unit_price,
            gst_rate=dl.gst_rate,
        )
        for dl in draft.lines
    ]
    return Invoice(
        id=invoice_id,
        invoice_number=draft.invoice_number,
        vendor_id=vendor.id,
        vendor_gstin=draft.vendor_gstin,
        po_number=draft.po_number,
        invoice_date=draft.invoice_date,
        lines=lines,
        freight=draft.freight,
        cgst=draft.cgst,
        sgst=draft.sgst,
        igst=draft.igst,
    )
