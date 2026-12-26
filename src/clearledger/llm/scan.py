"""What a scan seems to say, as a form for a person to check.

Nothing read from a picture is decided on directly. An 8 can look like a 3: the totals would
expose that in an amount, but not in a date or a GSTIN. So this fills in what it can, repairs
what our own books make certain, and marks the rest as doubtful.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime
from difflib import get_close_matches
from typing import Any

from clearledger.data.ocr import Scan
from clearledger.domain.books import GST_RATES, Books
from clearledger.domain.models import PurchaseOrder, Vendor, same_text
from clearledger.llm.draft import InvoiceDraft
from clearledger.llm.other_layouts import MAX_LINE, fill_in, item_rows
from clearledger.llm.parser import money, rows

AS_DIGIT = str.maketrans("OQDILSBZG", "000115826")
AS_LETTER = str.maketrans("015826", "OISBZG")
_LABELS = {
    # Codes run to the end of their line, because blur can put gaps inside them. The buyer's
    # own GSTIN is on the page too, but never at the start of a line.
    "vendor_gstin": r"^\W*GST(?:IN|1N|lN)(?:\s*/\s*UIN)?\s*[:;.>]?\s*(.+)$",
    "invoice_number": r"Invoice\s*N[o0]\s*[:;.]*\s*(.+?)(?=\s+(?:Invoice\s+)?Date|$)",
    "invoice_date": r"Dated?\s*[:;.]*\s*(\d{1,2}[-/.](?:\d{1,2}|[a-z]{3})[-/.]\d{2,4})\b",
    "po_number": r"^\W*(?:Your\s*)?P[O0]\s*[:;.]+\s*(.+)$",
}
_TAX = r"(?:Add\s*:?\s*)?(?:Output\s*)?{}(?:[ \t@(]*[\d.]+[ \t]*%\)?)?"
_AMOUNTS = {
    "freight": r"(?:Freight|(?:Delivery|Transport(?:ation)?)\s+charges?)[^\d\n]*",
    "cgst": _TAX.format("CGST"),
    "sgst": _TAX.format("SGST"),
    "igst": _TAX.format("IGST"),
    "grand_total": r"GRAND\s*TOTAL[^\d\n]*",
}
_DATE = re.compile(r"\d{1,2}[-/.](?:\d{1,2}|[a-z]{3})[-/.]\d{2,4}", re.IGNORECASE)
_BOTH_LABELS = re.compile(r"Invoice\s*N[o0]\b.*Dated", re.IGNORECASE)
_BUYER = re.compile(
    r"^\W*(?:Consignee|Buyer|Customer|Bill(?:ed)?\s+to|Ship(?:ped)?\s+to|M/S)\b",
    re.IGNORECASE | re.MULTILINE,
)


def read_form(scan: Scan, books: Books) -> dict[str, Any]:
    """`fields` for the form, and `doubts`: the names of fields a person must look at."""
    fields, doubts = _header(scan)
    order = _parties(scan.text, books, fields, doubts)
    flush = "\n".join(line.strip() for line in scan.text.splitlines())  # totals are often indented
    for name, label in _AMOUNTS.items():
        fields[name] = money(flush, f"(?i:{label})")
    _items(scan.text, order, fields, doubts)
    if not _adds_up(fields):
        doubts.add("amounts")
    if not fields["lines"] and order:  # what was billed for each is for the person to type
        blank = {"qty": "", "unit_price": "", "gst_rate": ""}
        fields["lines"] = [
            {"description": li.description, "hsn": li.hsn} | blank for li in order.lines
        ]
    return {"fields": fields, "doubts": sorted(doubts)}


def _header(scan: Scan) -> tuple[dict[str, Any], set[str]]:
    """Numbers and dates as printed, and which of them were not read clearly."""
    fields: dict[str, Any] = {name: _find(p, scan.text) for name, p in _LABELS.items()}
    fields["vendor_gstin"] = _find(_LABELS["vendor_gstin"], _before_buyer(scan.text))
    dates = {iso_date(d) for d in re.findall(_LABELS["invoice_date"], scan.text, re.IGNORECASE)}
    if together := _number_and_date(scan.text):
        fields["invoice_number"], fields["invoice_date"] = together
        dates.add(iso_date(together[1]))
    doubts = {name for name, value in fields.items() if " " in value or not scan.sure_of(value)}
    for name in ("invoice_number", "vendor_gstin", "po_number"):
        fields[name] = _joined(fields[name])
    if not re.search(r"\d", fields["invoice_number"]):  # the next label, not a number
        fields["invoice_number"] = ""
        doubts.add("invoice_number")
    fields["invoice_date"] = iso_date(fields["invoice_date"])
    if not fields["invoice_date"] or len(dates) > 1:  # the order's date may be printed too
        doubts.add("invoice_date")
    return fields, doubts


def _number_and_date(text: str) -> tuple[str, str] | None:
    """Tally prints both labels on one line and both answers at the end of the next."""
    lines = text.splitlines()
    for labels, answers in zip(lines, lines[1:], strict=False):
        if not _BOTH_LABELS.search(labels[:MAX_LINE]):
            continue
        words = answers[:MAX_LINE].split()
        # From the end, where a speck of dirt may have been read as one more word.
        for at in range(len(words) - 1, max(len(words) - 5, 0), -1):
            if _DATE.fullmatch(words[at]) and re.search(r"\d", words[at - 1]):
                return words[at - 1], words[at]
    return None


def _parties(
    text: str, books: Books, fields: dict[str, Any], doubts: set[str]
) -> PurchaseOrder | None:
    """Settle the vendor and the order against our books. Returns the order."""
    gstin = fix_gstin(fields["vendor_gstin"])
    if len(gstin) != 15:  # its label is not the usual one
        gstin = _printed(text, [v.gstin for v in books.vendors.values()]) or gstin
    fields["vendor_gstin"] = gstin
    orders = books.purchase_orders
    po = _known(fields["po_number"], orders) or _printed(text, orders)
    if po:  # exists in our books, so it was read correctly (or is now corrected)
        fields["po_number"] = po
        doubts.discard("po_number")
    else:
        doubts.add("po_number")
    order = orders.get(po or "")
    vendor = books.vendors.get(order.vendor_id) if order else None
    vendor = vendor or next((v for v in books.vendors.values() if v.gstin == gstin), None)
    vendor = vendor or _named(text, books)
    if not order and (order := _likely_order(text, vendor, books)):
        fields["po_number"] = order.po_number  # stays doubtful: the bill does not say it
        vendor = vendor or books.vendors[order.vendor_id]
    fields["vendor_name"] = vendor.name if vendor else ""
    if vendor and vendor.gstin == gstin:
        doubts.discard("vendor_gstin")
    else:
        # A misread, another branch or a fraud. Suggest the usual GSTIN if it is nearly that,
        # but never settle it here: one changed character is also how a fake would look.
        doubts.add("vendor_gstin")
        if vendor and len(gstin) != 15:
            fields["vendor_gstin"] = _closest(gstin, [vendor.gstin])
    return order


def _items(
    text: str, order: PurchaseOrder | None, fields: dict[str, Any], doubts: set[str]
) -> None:
    read = rows(text)
    if not read or not all(_believable(row, order) for row in read):
        doubts.add("lines")
    read = read or item_rows(text)
    names = [li.description for li in order.lines] if order else []
    fields["lines"] = [
        {k: v for k, v in row.items() if k != "amount"}
        | {"description": _closest(row["description"], names)}
        for row in read
    ]
    if "lines" in doubts:
        fill_in(fields, text)


def form_from(draft: InvoiceDraft) -> dict[str, Any]:
    """The same form when the LLM read the scan. Its identifiers still need a look."""
    fields = draft.model_dump(mode="json")
    return {"fields": fields, "doubts": ["invoice_date", "invoice_number", "vendor_gstin"]}


def fix_gstin(value: str) -> str:
    """A GSTIN has digits and letters in fixed places, which settles O or 0, I or 1."""
    if len(value) == 16:  # "1Z" is often read as "12Z" or "1ZZ"
        value = re.sub(r"(?:2Z|Z2|ZZ)(.)$", r"Z\1", value)
    if len(value) != 15:
        return value
    digits, letters = value.translate(AS_DIGIT), value.translate(AS_LETTER)
    return digits[:2] + letters[2:7] + digits[7:11] + letters[11] + value[12] + "Z" + value[14]


def iso_date(value: str) -> str:
    for pattern in ("%d-%m-%Y", "%d-%b-%Y", "%d-%m-%y", "%d-%b-%y"):
        try:
            return datetime.strptime(re.sub(r"[/.]", "-", value), pattern).date().isoformat()
        except ValueError:
            continue
    return ""


def _joined(code: str) -> str:
    return re.sub(r"\s+", "", code).upper().strip("_|")


def _find(pattern: str, text: str) -> str:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1).strip() if match else ""


def _known(value: str, known: dict[str, Any]) -> str | None:
    """The one purchase order this can be, allowing only for characters that look alike."""
    if value in known:
        return value
    same = [k for k in known if k.translate(AS_DIGIT) == value.upper().translate(AS_DIGIT)]
    return same[0] if len(same) == 1 else None


def _before_buyer(text: str) -> str:
    """The buyer's own GSTIN is on the page too. The seller's comes first."""
    buyer = _BUYER.search(text)
    return text[: buyer.start()] if buyer else text


def _named(text: str, books: Books) -> Vendor | None:
    """The one known vendor whose name is a line's beginning, or signs the bill ("for ...")."""
    lines = [same_text(line).removeprefix("for ") for line in text.splitlines()]
    found = [
        v
        for v in books.vendors.values()
        if len(name := same_text(v.name)) > 3
        and any(f"{li} ".startswith(f"{name} ") for li in lines)
    ]
    return found[0] if len(found) == 1 else None


def _likely_order(text: str, vendor: Vendor | None, books: Books) -> PurchaseOrder | None:
    """The one order this can be: the vendor's only one, or the only one with these items."""
    orders = [
        po for po in books.purchase_orders.values() if vendor is None or po.vendor_id == vendor.id
    ]
    if vendor and len(orders) == 1:
        return orders[0]
    billed = {same_text(row["description"]) for row in item_rows(text)}
    fits = [po for po in orders if billed <= {same_text(li.description) for li in po.lines}]
    return fits[0] if billed and len(fits) == 1 else None


def _printed(text: str, known: Iterable[str]) -> str | None:
    """The one known code that stands somewhere on the page, whatever its label says."""
    words = set(re.findall(r"[^\s,;:()]+", text.upper()))
    found = [code for code in known if code.upper() in words]
    return found[0] if len(found) == 1 else None


def _closest(description: str, names: list[str]) -> str:
    return next(iter(get_close_matches(description, names, n=1, cutoff=0.75)), description)


def _believable(row: dict[str, Any], order: PurchaseOrder | None) -> bool:
    """Quantity times rate is the printed amount, the GST % exists, and the HSN was ordered."""
    if order and row["hsn"] not in {li.hsn for li in order.lines}:
        return False
    amount = row["qty"] * row["unit_price"]
    return abs(amount - row["amount"]) < 0.02 and row["gst_rate"] in GST_RATES


def _adds_up(fields: dict[str, Any]) -> bool:
    lines = sum(li["qty"] * li["unit_price"] for li in fields["lines"])
    extra = sum(fields[k] for k in ("freight", "cgst", "sgst", "igst"))
    total = fields["grand_total"]
    return total > 0 and abs(lines + extra - total) <= max(2.0, 0.001 * total)
