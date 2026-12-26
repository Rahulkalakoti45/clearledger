"""Render an invoice the way it arrives in an AP inbox: as text pulled out of a PDF."""

from __future__ import annotations

from clearledger.domain.models import BUYER_GSTIN, BUYER_NAME, Invoice, Vendor


def render_invoice_text(invoice: Invoice, vendor: Vendor) -> str:
    lines = [
        "TAX INVOICE",
        f"{vendor.name}",
        f"GSTIN: {invoice.vendor_gstin}",
        f"Invoice No: {invoice.invoice_number}    Date: {invoice.invoice_date:%d-%m-%Y}",
        f"Buyer: {BUYER_NAME}, Hyderabad (GSTIN {BUYER_GSTIN})",
        f"Your PO: {invoice.po_number}",
        "",
        f"{'Item':<44}{'HSN':>6}{'Qty':>9}{'Rate':>11}{'GST%':>6}{'Amount':>13}",
    ]
    for li in invoice.lines:
        lines.append(
            f"{li.description[:43]:<44}{li.hsn:>6}{li.qty:>9g}{li.unit_price:>11,.2f}"
            f"{li.gst_rate:>6g}{li.amount:>13,.2f}"
        )
    lines.append("")
    lines.append(f"{'Sub-total':<75}{invoice.subtotal:>13,.2f}")
    if invoice.freight:
        lines.append(f"{'Freight & forwarding':<75}{invoice.freight:>13,.2f}")
    if invoice.igst:
        lines.append(f"{'IGST':<75}{invoice.igst:>13,.2f}")
    else:
        lines.append(f"{'CGST':<75}{invoice.cgst:>13,.2f}")
        lines.append(f"{'SGST':<75}{invoice.sgst:>13,.2f}")
    lines.append(f"{'GRAND TOTAL (INR)':<75}{invoice.total:>13,.2f}")
    return "\n".join(lines)


def overcharged_copy(invoice: Invoice, pct: float = 3.0) -> Invoice:
    """The same invoice with every rate raised by `pct`, taxes and totals kept consistent.

    A demo aid: what a vendor quietly raising prices looks like, without hand-editing
    a PDF and recomputing GST on stage.
    """
    lines = [
        line.model_copy(update={"unit_price": round(line.unit_price * (1 + pct / 100), 2)})
        for line in invoice.lines
    ]
    tax = sum(line.amount * line.gst_rate / 100 for line in lines)
    intra = bool(invoice.cgst)
    return invoice.model_copy(
        update={
            "lines": lines,
            "cgst": round(tax / 2, 2) if intra else 0.0,
            "sgst": round(tax / 2, 2) if intra else 0.0,
            "igst": 0.0 if intra else round(tax, 2),
        }
    )
