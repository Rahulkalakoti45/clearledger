"""Bills a company has already dealt with, and what its people decided about each one."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from typing import TYPE_CHECKING

from clearledger.domain.models import Invoice, LineItem, PurchaseOrder, Resolution, Vendor
from clearledger.memory.records import AGENT_NAME

if TYPE_CHECKING:
    from clearledger.data.company import Row

MAX_BILLS = 2_000
TEAM = "Your team"
DECISIONS = {
    Resolution.APPROVE: ("paid", "approved", "approve", "accepted", "accept", "ok", "pay"),
    Resolution.HOLD: ("held", "hold", "on hold", "waiting", "pending"),
    Resolution.DISPUTE: ("disputed", "dispute", "rejected", "reject", "returned", "debit note"),
    Resolution.BLOCK: ("blocked", "block", "duplicate", "fraud"),
}
WORDS = {word: decision for decision, words in DECISIONS.items() for word in words}


@dataclass(frozen=True)
class PastBill:
    invoice: Invoice
    decision: Resolution
    reason: str
    by: str

    @property
    def refused(self) -> bool:
        """Not owed, so a corrected bill may take its place."""
        return self.decision in (Resolution.DISPUTE, Resolution.BLOCK)


def read_past_bills(
    rows: list[Row],
    find: Callable[[Row], str],
    items: Callable[[Row], str],
    vendors: list[Vendor],
    orders: list[PurchaseOrder],
) -> list[PastBill]:
    """Oldest first, because the agent has to learn in the order things happened."""
    by_id, by_number = {v.id: v for v in vendors}, {po.po_number: po for po in orders}
    copies: dict[tuple[str, str], int] = {}
    bills = []
    for group in _bills(rows):
        first = group[0]
        vendor, order = by_id.get(find(first)), _order(first, by_number)
        number, on = first.text("bill"), first.day("date")
        if order and vendor and order.vendor_id != vendor.id:
            first.problem(f"Order {order.po_number} belongs to another vendor.")
        if order and on != date.min and on < order.issued_on:
            first.problem(f"The bill is dated before its order {order.po_number}.")
        lines = [_line(row, items(row), order) for row in group]
        tax = round(sum(line.amount * line.gst_rate / 100 for line in lines), 2)
        decision, freight = _decision(group), _delivery(group)
        if vendor is None:  # already reported
            continue
        copy = copies[vendor.id, number] = copies.get((vendor.id, number), 0) + 1
        invoice = Invoice(
            # The same file loaded again gives the same ids, so nothing is remembered twice.
            id=f"PAST-{vendor.id}-{number}-{copy}",
            invoice_number=number,
            vendor_id=vendor.id,
            vendor_gstin=first.gstin() or vendor.gstin,
            po_number=order.po_number if order else "",
            invoice_date=on,
            lines=lines,
            freight=freight,
            igst=tax,
        )
        by = _first(group, "by")
        if not by or by.casefold() == AGENT_NAME.casefold():
            by = TEAM
        bills.append(PastBill(invoice, decision, _first(group, "reason"), by))
    if len(bills) > MAX_BILLS:
        rows[0].problem(f"There are {len(bills):,} bills. The limit is {MAX_BILLS:,} at a time.")
    return sorted(bills, key=lambda bill: bill.invoice.invoice_date)


def _bills(rows: list[Row]) -> list[list[Row]]:
    """Rows next to each other with the same number are one bill. A bill that is listed twice
    stays two bills: it may have been paid twice."""

    def key(row: Row) -> tuple[str, ...]:
        return row.sheet, row.raw("vendor"), row.raw("bill"), row.raw("date")

    bills = []
    for _, together in groupby(rows, key):
        group = list(together)
        half = len(group) // 2
        goods = [tuple(row.raw(k) for k in ("order", "item", "qty", "rate")) for row in group]
        if half and goods[:half] == goods[half:]:
            bills += [group[:half], group[half:]]
        else:
            bills.append(group)
    return bills


def _order(row: Row, orders: dict[str, PurchaseOrder]) -> PurchaseOrder | None:
    number = row.text("order")
    if number and number not in orders:
        row.problem(f"Order {number} is not in the order list. Leave it empty if there is none.")
    return orders.get(number)


def _line(row: Row, item: str, order: PurchaseOrder | None) -> LineItem:
    ordered = next((li for li in (order.lines if order else []) if li.sku == item), None)
    as_ordered = ordered.gst_rate if ordered else 0.0
    return LineItem(
        sku=item,
        description=item,
        hsn=ordered.hsn if ordered else "",
        qty=row.number_of("qty", most=1e7),
        unit_price=row.number_of("rate", most=1e9),
        gst_rate=row.gst() if row.raw("gst") else as_ordered,
    )


def _first(group: list[Row], key: str) -> str:
    return next((text for row in group if (text := row.text(key))), "")


def _delivery(group: list[Row]) -> float:
    """One charge per bill, written on its first row or repeated on all of them."""
    charges = {row.number_of("delivery", most=1e9, zero_ok=True) for row in group} - {0.0}
    if len(charges) > 1:
        group[0].problem("The delivery charge must be the same on every row of one bill.")
    return max(charges, default=0.0)


def _decision(group: list[Row]) -> Resolution:
    said = {" ".join(row.raw("decision").casefold().split()) for row in group} - {""}
    known = {WORDS[word] for word in said if word in WORDS}
    unknown = sorted(said - WORDS.keys())
    if len(known) == 1 and not unknown:
        return known.pop()
    if not said:
        group[0].problem("Decision is empty. Write paid, held, disputed or blocked.")
    elif unknown:
        group[0].problem(
            f"Decision “{unknown[0][:40]}” is not known. Write paid, held, disputed or blocked."
        )
    else:
        group[0].problem("The rows of one bill have different decisions.")
    return Resolution.HOLD
