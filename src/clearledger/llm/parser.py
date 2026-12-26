"""Read the invoice layout our vendors use, without an LLM."""

from __future__ import annotations

import re
from datetime import datetime

from clearledger.llm.draft import DraftLine, ExtractionError, InvoiceDraft, check_arithmetic

_NUM = r"(\d[\d,]*\.?\d*)"
_GAP = r"[ \t]+"  # never a newline: crossing lines made this quadratic on blank input


def parse_known_layout(text: str) -> InvoiceDraft:
    """Parser for the layout our vendors use. Raises ExtractionError if it does not fit."""
    try:
        return _parse_known_layout(text)
    except (ValueError, IndexError) as err:  # impossible date, totals that do not add up...
        raise ExtractionError(f"the document does not read cleanly: {err}") from err


def _parse_known_layout(text: str) -> InvoiceDraft:
    def find(pattern: str) -> str:
        m = re.search(pattern, text)
        if not m:
            raise ExtractionError(f"field not found: {pattern}")
        return m.group(1).strip()

    lines = [DraftLine.model_validate(row) for row in rows(text)]
    if not lines:
        raise ExtractionError("no line items found")
    vendor_name = text.splitlines()[1].strip()
    draft = InvoiceDraft(
        vendor_name=vendor_name,
        vendor_gstin=find(r"GSTIN:\s*(\w{15})"),
        invoice_number=find(r"Invoice No:\s*(\S+)"),
        invoice_date=datetime.strptime(find(r"Date:\s*(\d{2}-\d{2}-\d{4})"), "%d-%m-%Y").date(),
        po_number=find(r"Your PO:\s*(\S+)"),
        lines=lines,
        freight=money(text, "Freight & forwarding"),
        cgst=money(text, "CGST"),
        sgst=money(text, "SGST"),
        igst=money(text, "IGST"),
        grand_total=money(text, r"GRAND TOTAL \(INR\)"),
    )
    check_arithmetic(draft)
    return draft


def money(text: str, label: str) -> float:
    """The amount at the end of the line that starts with `label`; 0 if there is none."""
    m = re.search(rf"^{label}[ \t]+{_NUM}[ \t]*$", text, re.MULTILINE)
    return _number(m.group(1)) if m else 0.0


def rows(text: str) -> list[dict]:
    """Rows of description, HSN, quantity, rate, GST % and amount, as printed and unchecked."""
    row = re.compile(
        rf"^(.{{1,44}}?){_GAP}(\d{{4}}){_GAP}{_NUM}{_GAP}{_NUM}{_GAP}{_NUM}{_GAP}{_NUM}[ \t]*$",
        re.MULTILINE,
    )
    return [
        {
            "description": m.group(1).strip(),
            "hsn": m.group(2),
            "qty": _number(m.group(3)),
            "unit_price": _number(m.group(4)),
            "gst_rate": _number(m.group(5)),
            "amount": _number(m.group(6)),
        }
        for m in row.finditer(text)
    ]


def _number(text: str) -> float:
    return float(text.replace(",", ""))
