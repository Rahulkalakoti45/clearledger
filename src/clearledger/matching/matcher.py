"""Deterministic three-way match (PO / goods receipt / invoice) plus Indian GST checks.

No LLM here on purpose: detecting *that* something is wrong must be exact and auditable.
Memory and judgement only come in when deciding *what to do* about it.
"""

from __future__ import annotations

from collections import defaultdict

from clearledger.domain.books import HSN_GST_RATES, Books
from clearledger.domain.models import ApException, ExceptionType, Invoice, LineItem

PRICE_TOLERANCE_PCT = 0.05  # below this a price difference is noise
TAX_TOLERANCE_RS = 1.0
FREIGHT_GST_PCT = 18.0


def match_invoice(invoice: Invoice, books: Books) -> list[ApException]:
    """Return every exception on `invoice`. An empty list means it can be paid straight through."""
    duplicate = _check_duplicate(invoice, books)
    if duplicate:
        # Nothing else matters for a duplicate: it must never be paid twice.
        return [duplicate]
    checks = (_check_price, _check_quantity, _check_freight, _check_tax, _check_gstin)
    return [exc for check in checks if (exc := check(invoice, books)) is not None]


def _exception(invoice: Invoice, type_: ExceptionType, summary: str, **kw) -> ApException:
    return ApException(
        type=type_, invoice_id=invoice.id, vendor_id=invoice.vendor_id, summary=summary, **kw
    )


def _check_duplicate(invoice: Invoice, books: Books) -> ApException | None:
    original = books.previously_seen(invoice)
    if original is None or original.id == invoice.id:
        return None
    return _exception(
        invoice,
        ExceptionType.DUPLICATE,
        f"Invoice {invoice.invoice_number} was already received on {original.invoice_date}",
        amount_at_risk=invoice.total,
        details={"original_invoice_id": original.id},
    )


def _check_price(invoice: Invoice, books: Books) -> ApException | None:
    contract = books.active_contract(invoice.vendor_id, invoice.invoice_date)
    prices = contract.unit_prices if contract else {}
    over, base, worst_sku = 0.0, 0.0, ""
    worst_pct = 0.0
    for line in invoice.lines:
        ordered = books.ordered_line(invoice.po_number, line.sku)
        # Nothing in the contract about this item: then the order is what was agreed.
        agreed = prices.get(line.sku) or (ordered.unit_price if ordered else 0.0)
        if not agreed:
            continue
        pct = (line.unit_price - agreed) / agreed * 100
        if pct > PRICE_TOLERANCE_PCT:
            over += (line.unit_price - agreed) * line.qty
            base += agreed * line.qty
            if pct > worst_pct:
                worst_pct, worst_sku = pct, line.sku
    if over <= 0:
        return None
    variance = round(over / base * 100, 2)
    source = f"contract v{contract.version}" if contract else "order"
    return _exception(
        invoice,
        ExceptionType.PRICE_VARIANCE,
        f"Billed {variance}% above {source} prices (worst: {worst_sku})",
        variance_pct=variance,
        amount_at_risk=round(over, 2),
        details={
            "contract_version": contract.version if contract else 0,
            "worst_sku": worst_sku,
            "worst_pct": round(worst_pct, 2),
        },
    )


def _check_quantity(invoice: Invoice, books: Books) -> ApException | None:
    excess_value, billed_value, problems = 0.0, 0.0, []
    billed_here: dict[str, float] = defaultdict(float)  # one SKU may span several lines
    for line in invoice.lines:
        received = books.received_qty(invoice.po_number, line.sku, invoice.invoice_date)
        earlier = books.billed_qty(invoice.po_number, line.sku, excluding=invoice.id)
        available = max(received - earlier - billed_here[line.sku], 0.0)
        billed_here[line.sku] += line.qty
        billed_value += line.amount
        if line.qty > available:
            excess_value += (line.qty - available) * line.unit_price
            already = f", {earlier:g} already billed" if earlier else ""
            problems.append(f"{line.sku} billed {line.qty:g}, received {received:g}{already}")
    if not problems:
        return None
    return _exception(
        invoice,
        ExceptionType.QTY_MISMATCH,
        "Billed more than received: " + "; ".join(problems),
        variance_pct=round(excess_value / billed_value * 100, 2) if billed_value else 0.0,
        amount_at_risk=round(excess_value, 2),
    )


def _check_freight(invoice: Invoice, books: Books) -> ApException | None:
    if invoice.freight <= 0:
        return None
    contract = books.active_contract(invoice.vendor_id, invoice.invoice_date)
    pct = round(invoice.freight / invoice.subtotal * 100, 2)
    included = bool(contract and contract.freight_included)
    note = " although the contract includes freight" if included else " (not on the PO)"
    return _exception(
        invoice,
        ExceptionType.FREIGHT_CHARGE,
        f"Freight of Rs {invoice.freight:,.0f} ({pct}%) billed{note}",
        variance_pct=pct,
        amount_at_risk=invoice.freight,
        details={
            "contract_version": contract.version if contract else 0,
            "freight_included": str(included),
        },
    )


def _check_tax(invoice: Invoice, books: Books) -> ApException | None:
    return _check_tax_rate(invoice, books) or _check_tax_amount(invoice)


def _expected_rate(line: LineItem, invoice: Invoice, books: Books) -> float:
    """The rate for what was ordered. The invoice's own HSN is used only if it is not on the PO."""
    ordered = books.ordered_line(invoice.po_number, line.sku)
    return ordered.gst_rate if ordered else HSN_GST_RATES.get(line.hsn, line.gst_rate)


def _check_tax_rate(invoice: Invoice, books: Books) -> ApException | None:
    expected = {i: _expected_rate(li, invoice, books) for i, li in enumerate(invoice.lines)}
    wrong = [i for i, li in enumerate(invoice.lines) if li.gst_rate != expected[i]]
    if not wrong:
        return None
    expected_tax = sum(invoice.lines[i].amount * expected[i] / 100 for i in wrong)
    billed_tax = sum(invoice.lines[i].amount * invoice.lines[i].gst_rate / 100 for i in wrong)
    if abs(expected_tax - billed_tax) < TAX_TOLERANCE_RS:
        return None
    line = invoice.lines[wrong[0]]
    return _exception(
        invoice,
        ExceptionType.TAX_RATE_MISMATCH,
        f"GST {line.gst_rate:g}% billed on HSN {line.hsn}; expected {expected[wrong[0]]:g}%",
        variance_pct=round(abs(expected_tax - billed_tax) / invoice.subtotal * 100, 2),
        amount_at_risk=round(abs(expected_tax - billed_tax), 2),
        details={"hsn": line.hsn},
    )


def _check_tax_amount(invoice: Invoice) -> ApException | None:
    """The rates may be right while the CGST/SGST/IGST amounts are not."""
    due = sum(line.amount * line.gst_rate / 100 for line in invoice.lines)
    # Some vendors also charge GST on freight.
    most = due + invoice.freight * FREIGHT_GST_PCT / 100
    if due - TAX_TOLERANCE_RS <= invoice.tax <= most + TAX_TOLERANCE_RS:
        return None
    off = abs(invoice.tax - due)
    return _exception(
        invoice,
        ExceptionType.TAX_RATE_MISMATCH,
        f"GST of Rs {invoice.tax:,.2f} billed; the lines come to Rs {due:,.2f}",
        variance_pct=round(off / invoice.subtotal * 100, 2) if invoice.subtotal else 0.0,
        amount_at_risk=round(off, 2),
    )


def _check_gstin(invoice: Invoice, books: Books) -> ApException | None:
    vendor = books.vendor(invoice.vendor_id)
    if invoice.vendor_gstin == vendor.gstin:
        return None
    return _exception(
        invoice,
        ExceptionType.GSTIN_MISMATCH,
        f"Invoice GSTIN {invoice.vendor_gstin} (state {invoice.vendor_gstin[:2]}) differs from "
        f"vendor master {vendor.gstin} (state {vendor.state_code}); input tax credit at risk",
        amount_at_risk=invoice.tax,
        details={"invoice_gstin": invoice.vendor_gstin, "master_gstin": vendor.gstin},
    )
