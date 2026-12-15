"""Render an invoice the way it arrives in an AP inbox: as text pulled out of a PDF."""

from __future__ import annotations

from clearledger.domain.models import Invoice, Vendor


def render_invoice_text(invoice: Invoice, vendor: Vendor) -> str:
    lines = [
        "TAX INVOICE",
        f"{vendor.name}",
        f"GSTIN: {invoice.vendor_gstin}",
        f"Invoice No: {invoice.invoice_number}    Date: {invoice.invoice_date:%d-%m-%Y}",
        "Buyer: Deccan Fresh Foods Pvt Ltd, Hyderabad (GSTIN 36AADCD7712K1Z4)",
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
