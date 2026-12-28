"""A company's own vendors, orders, contracts and past bills, read from its tables.

Strict on purpose: a wrong rate here would make wrong decisions later. Every problem is
reported with its sheet and row, and nothing is loaded until there are none.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

from clearledger.data.past_bills import PastBill, read_past_bills
from clearledger.data.tables import Table
from clearledger.data.world import World
from clearledger.domain.books import GST_RATES
from clearledger.domain.models import (
    Contract,
    GoodsReceipt,
    LineItem,
    PurchaseOrder,
    Vendor,
    same_text,
)

MAX_PROBLEMS = 12
MAX_TEXT = 120
GSTIN = re.compile(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]")
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%d-%b-%Y", "%d-%b-%y")  # day first


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    also: tuple[str, ...] = ()  # other headings that mean the same
    required: bool = True


VENDOR = Column("vendor", "Vendor", ("Vendor name", "Supplier", "Supplier name", "Party name"))
ITEM = Column("item", "Item", ("Item name", "Description", "Stock item", "Product", "Particulars"))
PAST_BILLS = "Past bills"
SHEETS: dict[str, tuple[Column, ...]] = {
    "Vendors": (
        VENDOR,
        Column("gstin", "GSTIN", ("GST number", "GST No", "GSTIN/UIN")),
        Column("state", "State", required=False),
    ),
    "Orders": (
        Column("order", "Order number", ("PO number", "PO No", "Order No", "Purchase order")),
        VENDOR,
        Column("date", "Order date", ("PO date", "Date")),
        ITEM,
        Column("hsn", "HSN", ("HSN code", "HSN/SAC"), required=False),
        Column("qty", "Quantity", ("Qty", "Ordered quantity", "Ordered qty")),
        Column("rate", "Rate", ("Price", "Unit price", "Unit rate")),
        Column("gst", "GST %", ("GST", "GST rate", "Tax %", "Tax rate")),
        Column("received", "Received quantity", ("Received qty", "Received"), required=False),
    ),
    "Contracts": (
        VENDOR,
        Column("date", "From date", ("Effective from", "Valid from", "Start date")),
        ITEM,
        Column("rate", "Agreed rate", ("Contract rate", "Rate", "Price", "Agreed price")),
        Column(
            "delivery",
            "Delivery included",
            ("Freight included", "Delivery included (yes/no)"),
            required=False,
        ),
    ),
    PAST_BILLS: (
        Column("bill", "Bill number", ("Bill no", "Invoice number", "Invoice no")),
        VENDOR,
        Column("date", "Bill date", ("Invoice date", "Date")),
        Column("order", "Order number", ("PO number", "PO No", "Order No"), required=False),
        ITEM,
        Column("qty", "Quantity", ("Qty", "Billed quantity")),
        Column("rate", "Rate", ("Price", "Unit price", "Unit rate")),
        Column("gst", "GST %", ("GST", "GST rate", "Tax %", "Tax rate"), required=False),
        Column("delivery", "Delivery charge", ("Freight", "Delivery", "Transport"), required=False),
        Column("gstin", "GSTIN on bill", ("GSTIN", "GST number"), required=False),
        Column("decision", "Decision", ("Status", "What was done")),
        Column("reason", "Reason", ("Remarks", "Note", "Notes"), required=False),
        Column("by", "Decided by", ("Approved by", "Person"), required=False),
    ),
}


class CompanyDataError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        more = len(problems) - MAX_PROBLEMS
        shown = problems[:MAX_PROBLEMS] + ([f"...and {more} more."] if more > 0 else [])
        super().__init__("\n".join(shown))


@dataclass
class Company:
    world: World
    past: list[PastBill] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def read_company(tables: list[Table], known: World | None = None) -> Company:
    """The company's world. With `known`, the tables add to it or update it."""
    problems: list[str] = []
    sheets: dict[str, list[Row]] = defaultdict(list)
    for table in tables:
        for kind, row in _rows_of(table, problems):
            sheets[kind].append(row)
    _stop_on(problems)
    if known is None:
        problems += [
            f"There is no {name[:-1].lower()} list. {_needs(name)}"
            for name in ("Vendors", "Orders")
            # Past bills can be tested without orders; new ones need them.
            if not sheets[name] and not (name == "Orders" and sheets[PAST_BILLS])
        ]
        _stop_on(problems)

    vendors = _vendors(sheets["Vendors"], known)
    find, items = VendorFinder(vendors), Items(known)
    orders, receipts, counted = _orders(sheets["Orders"], find, items, known)
    contracts = _contracts(sheets["Contracts"], find, items, known)
    past = read_past_bills(sheets[PAST_BILLS], find, items, vendors, orders)
    _stop_on(problems)

    world = World(
        vendors=vendors,
        contracts=contracts,
        purchase_orders=orders,
        receipts=receipts,
        invoices=[],
        start=min((po.issued_on for po in orders), default=date.today()),
    )
    return Company(world, past, _notes(world, counted or not sheets["Orders"], past))


def _stop_on(problems: list[str]) -> None:
    if problems:
        raise CompanyDataError(problems)


def _needs(name: str) -> str:
    return "It needs: " + ", ".join(c.label for c in SHEETS[name] if c.required) + "."


def _notes(world: World, counted: bool, past: list[PastBill]) -> list[str]:
    notes = []
    if not counted:
        notes.append("No received quantities given: bills are checked against what was ordered.")
    known = {line.sku for po in world.purchase_orders for line in po.lines}
    known |= {line.sku for bill in past for line in bill.invoice.lines}
    unused = sorted({name for c in world.contracts for name in c.unit_prices} - known)
    if unused:
        names = ", ".join(unused[:3]) + (f" and {len(unused) - 3} more" if len(unused) > 3 else "")
        notes.append(f"In a contract but in no order (is the spelling the same?): {names}.")
    with_contract = {c.vendor_id for c in world.contracts}
    without = sum(v.id not in with_contract for v in world.vendors)
    if without:
        who = "1 vendor has" if without == 1 else f"{without} vendors have"
        notes.append(f"{who} no contract: prices are checked against the order.")
    return notes


# ---- which sheet is which -------------------------------------------------------------------
def _heading(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower().replace("%", "percent"))


def _match(kind: str, headings: list[str]) -> dict[str, int]:
    """Which cell holds which column."""
    found = {}
    for column in SHEETS[kind]:
        names = [_heading(name) for name in (column.label, *column.also)]
        at = next((headings.index(name) for name in names if name in headings), None)
        if at is not None:
            found[column.key] = at
    return found


def _rows_of(table: Table, problems: list[str]) -> list[tuple[str, Row]]:
    if not table.rows:
        return []
    headings = [_heading(cell) for cell in table.rows[0][1]]
    # An order list also has everything a vendor list needs, so the fullest match wins.
    fits = {kind: _match(kind, headings) for kind in SHEETS}

    def missing(kind: str) -> list[str]:
        return [c.label for c in SHEETS[kind] if c.required and c.key not in fits[kind]]

    kind = min(SHEETS, key=lambda k: (len(missing(k)), -len(fits[k])))
    if "bill" in fits[PAST_BILLS]:  # an incomplete bill list must not pass for an order list
        kind = PAST_BILLS
    if missing(kind):
        if len(fits[kind]) >= 2:  # one of ours, incomplete; anything else is not for us
            problems.append(f"{table.name}: this column is missing: {', '.join(missing(kind))}.")
        elif len(table.rows) > 1 and kind.lower() in table.name.lower():
            problems.append(f"{table.name}: the first row must hold the headings. {_needs(kind)}")
        return []
    return [
        (kind, Row(table.name, number, cells, fits[kind], SHEETS[kind], problems))
        for number, cells in table.rows[1:]
    ]


@dataclass
class Row:
    sheet: str
    number: int
    cells: list[str]
    columns: dict[str, int]
    spec: tuple[Column, ...]
    problems: list[str]

    def has(self, key: str) -> bool:
        return key in self.columns

    def problem(self, message: str) -> None:
        self.problems.append(f"{self.sheet}, row {self.number}: {message}")

    def label(self, key: str) -> str:
        return next(c.label for c in self.spec if c.key == key)

    def raw(self, key: str) -> str:
        at = self.columns.get(key)
        return self.cells[at] if at is not None and at < len(self.cells) else ""

    def text(self, key: str) -> str:
        value = " ".join("".join(c if c.isprintable() else " " for c in self.raw(key)).split())
        required = next(c.required for c in self.spec if c.key == key)
        if not value and required:
            self.problem(f"{self.label(key)} is empty.")
        if len(value) > MAX_TEXT:
            self.problem(f"{self.label(key)} is longer than {MAX_TEXT} characters.")
        return value[:MAX_TEXT]

    def number_of(self, key: str, *, most: float, zero_ok: bool = False) -> float:
        value = self.text(key)
        if not value:
            return 0.0
        plain = re.sub(r"^(₹|rs\.?|inr)|[,\s%]", "", value.lower())
        if not re.fullmatch(r"\d{1,12}(\.\d{1,10})?", plain):
            self.problem(f"{self.label(key)} “{value}” is not a number.")
            return 0.0
        amount = float(plain)
        if amount > most or (amount == 0 and not zero_ok):
            limit = f"{'0' if zero_ok else 'above 0'} to {most:,.0f}"
            self.problem(f"{self.label(key)} “{value}” must be {limit}.")
        return amount

    def day(self, key: str) -> date:
        value = self.text(key)
        plain = re.sub(r"[/. ]+", "-", value)
        for pattern in DATE_FORMATS:
            try:
                day = datetime.strptime(plain, pattern).date()
            except ValueError:
                continue
            if 2000 <= day.year <= 2100:
                return day
        if value:
            self.problem(f"{self.label(key)} “{value}” is not a date like 31-12-2026.")
        return date.min

    def yes(self, key: str) -> bool:
        value = self.text(key).lower()
        if value not in ("", "yes", "y", "no", "n", "true", "false"):
            self.problem(f"{self.label(key)} must be yes or no, not “{value}”.")
        return value in ("yes", "y", "true")

    def gst(self) -> float:
        rate = self.number_of("gst", most=100, zero_ok=True)
        # Excel keeps a cell shown as 18% as 0.18.
        as_percent = round(rate * 100, 4)
        if rate not in GST_RATES and as_percent in GST_RATES:
            rate = as_percent
        if rate not in GST_RATES:
            self.problem(f"{rate:g}% is not a GST rate.")
        return rate

    def gstin(self) -> str:
        value = self.text("gstin").upper().replace(" ", "")
        if value and not GSTIN.fullmatch(value):
            self.problem(f"GSTIN “{value}” does not look right. It has 15 letters and digits.")
        return value

    def hsn(self) -> str:
        code = re.sub(r"\D", "", self.text("hsn"))
        return "0" + code if len(code) % 2 else code  # Excel drops the 0 of 0904


# ---- the lists ------------------------------------------------------------------------------
def _vendors(rows: list[Row], known: World | None) -> list[Vendor]:
    vendors = {v.id: v for v in known.vendors} if known else {}
    seen: set[str] = set()
    for row in rows:
        name, gstin = row.text("vendor"), row.gstin()
        if gstin in seen:
            row.problem(f"GSTIN {gstin} is in the list twice.")
        seen.add(gstin)
        # The id comes from the GSTIN, so what was learned stays with the vendor.
        vendors[f"V-{gstin}"] = Vendor(
            id=f"V-{gstin}", name=name, gstin=gstin, state=row.text("state"), category=""
        )
    return list(vendors.values())


class VendorFinder:
    """Orders and contracts may name a vendor or give its GSTIN."""

    def __init__(self, vendors: list[Vendor]) -> None:
        self.by_name: dict[str, list[Vendor]] = defaultdict(list)
        for vendor in vendors:
            self.by_name[same_text(vendor.name)].append(vendor)
            self.by_name[same_text(vendor.gstin)].append(vendor)

    def __call__(self, row: Row) -> str:
        name = row.text("vendor")
        found = self.by_name.get(same_text(name), [])
        if len(found) == 1:
            return found[0].id
        if found:
            row.problem(f"There are {len(found)} vendors called “{name}”. Write the GSTIN here.")
        elif name:
            row.problem(f"“{name}” is not in the vendor list.")
        return ""


class Items:
    """One spelling per item, so that an order, a contract and a bill mean the same thing."""

    def __init__(self, known: World | None) -> None:
        self.spelling: dict[str, str] = {}
        if known:
            ordered = [li.sku for po in known.purchase_orders for li in po.lines]
            for name in ordered + [n for c in known.contracts for n in c.unit_prices]:
                self.spelling.setdefault(same_text(name), name)

    def __call__(self, row: Row) -> str:
        name = row.text("item")
        return self.spelling.setdefault(same_text(name), name)


def _orders(
    rows: list[Row], find: VendorFinder, items: Items, known: World | None
) -> tuple[list[PurchaseOrder], list[GoodsReceipt], bool]:
    old = {po.po_number: po for po in known.purchase_orders} if known else {}
    new: dict[str, PurchaseOrder] = {}
    received: dict[str, dict[str, float]] = {}
    listed: set[tuple[str, str]] = set()
    counted = bool(rows) and all(row.has("received") for row in rows)
    for row in rows:
        number, vendor, issued = row.text("order"), find(row), row.day("date")
        item, qty = items(row), row.number_of("qty", most=1e7)
        line = LineItem(
            sku=item,
            description=item,
            hsn=row.hsn(),
            qty=qty,
            unit_price=row.number_of("rate", most=1e9),
            gst_rate=row.gst(),
        )
        arrived = row.number_of("received", most=1e7, zero_ok=True) if row.has("received") else qty
        po = new.setdefault(
            number, PurchaseOrder(po_number=number, vendor_id=vendor, issued_on=issued, lines=[])
        )
        before = old.get(number)
        if po.vendor_id != vendor or (before and before.vendor_id != vendor):
            row.problem(f"Order {number} belongs to another vendor.")
        if (number, item) in listed:
            row.problem(f"“{item}” is in order {number} twice. Put it on one row.")
        listed.add((number, item))
        po.lines.append(line)
        received.setdefault(number, {})[item] = arrived
    receipts = [r for r in known.receipts if r.po_number not in new] if known else []
    receipts += [
        # The file says what has arrived by now, so it counts for every bill on the order.
        GoodsReceipt(
            grn_number=f"FILE-{number}",
            po_number=number,
            received_on=new[number].issued_on,
            quantities=quantities,
        )
        for number, quantities in received.items()
    ]
    return list((old | new).values()), receipts, counted


def _contracts(
    rows: list[Row], find: VendorFinder, items: Items, known: World | None
) -> list[Contract]:
    history: dict[str, list[Contract]] = defaultdict(list)
    for contract in known.contracts if known else []:
        history[contract.vendor_id].append(contract)
    terms: dict[tuple[str, date], list[Row]] = defaultdict(list)
    for row in rows:
        terms[find(row), row.day("date")].append(row)
    for (vendor, start), group in sorted(terms.items(), key=lambda pair: pair[0]):
        _add_terms(history[vendor], vendor, start, group, items)
    return [contract for contracts in history.values() for contract in contracts]


def _add_terms(
    past: list[Contract], vendor: str, start: date, rows: list[Row], items: Items
) -> None:
    """A new version of the contract. Old ones are never rewritten: decisions refer to them."""
    prices: dict[str, float] = {}
    for row in rows:
        item = items(row)
        if item in prices:
            row.problem(f"“{item}” has two agreed rates from the same date.")
        prices[item] = row.number_of("rate", most=1e9)
    delivery = {row.yes("delivery") for row in rows if row.has("delivery")}
    if len(delivery) > 1:
        rows[0].problem("Delivery included must be the same for all items of one contract.")
    new = Contract(
        vendor_id=vendor,
        version=past[-1].version + 1 if past else 1,
        effective_from=start,
        unit_prices=prices,
        freight_included=True in delivery,
    )
    same_day = next((c for c in past if c.effective_from == start), None)
    if same_day and new.model_copy(update={"version": same_day.version}) == same_day:
        return  # the same file again
    if past and start <= past[-1].effective_from:
        rows[0].problem(
            f"This vendor already has a contract from {past[-1].effective_from:%d-%m-%Y}. "
            "New terms need a later From date."
        )
    past.append(new)
