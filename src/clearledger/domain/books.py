"""The buyer's books: master data plus what has happened so far.

`Books` is the only thing the matcher reads. It is time-aware: every lookup takes an
`as_of` date so a replay never sees the future (a goods receipt that arrives on day 12
is invisible to an invoice matched on day 10).
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date

from clearledger.domain.models import (
    Contract,
    GoodsReceipt,
    Invoice,
    LineItem,
    PurchaseOrder,
    Vendor,
)

# Expected GST rate per HSN/SAC code (percent).
HSN_GST_RATES: dict[str, float] = {
    "4819": 18.0,  # cartons and boxes
    "3923": 18.0,  # plastic pouches
    "1512": 5.0,  # sunflower oil
    "0904": 5.0,  # chilli
    "0910": 5.0,  # turmeric
    "0909": 5.0,  # coriander
    "7310": 18.0,  # steel containers
    "9967": 18.0,  # transport support services (SAC)
    "4821": 18.0,  # printed labels
    "1701": 5.0,  # sugar
    "4802": 18.0,  # paper
    "8443": 18.0,  # toner
}


GST_RATES = {0.0, 0.1, 0.25, 1.5, 3.0, 5.0, 6.0, 7.5, 12.0, 18.0, 28.0, 40.0}  # that exist


# Greek and Cyrillic capitals that look exactly like Latin ones.
_LOOKALIKES = str.maketrans("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧАВЕКМНОРСТУХІЈЅ", "ABEZHIKMNOPTYXABEKMHOPCTYXIJS")


def _invoice_key(invoice: Invoice) -> tuple[str, str]:
    """ "inv 7/26", "#INV-7-26" and one with a look-alike dash are the same number retyped."""
    text = unicodedata.normalize("NFKC", invoice.invoice_number).upper().translate(_LOOKALIKES)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # invisible characters
    return invoice.vendor_id, re.sub(r"[\W_]+", "-", text).strip("-") or text


class Books:
    def __init__(
        self,
        vendors: list[Vendor],
        contracts: list[Contract],
        purchase_orders: list[PurchaseOrder],
        receipts: list[GoodsReceipt],
    ) -> None:
        self.stock(vendors, contracts, purchase_orders, receipts)
        self._seen_invoices: dict[tuple[str, str], Invoice] = {}
        self._void: set[str] = set()

    def stock(
        self,
        vendors: list[Vendor],
        contracts: list[Contract],
        purchase_orders: list[PurchaseOrder],
        receipts: list[GoodsReceipt],
    ) -> None:
        """Set the master data. The invoices seen so far stay."""
        self.vendors = {v.id: v for v in vendors}
        self._contracts: dict[str, list[Contract]] = defaultdict(list)
        for c in sorted(contracts, key=lambda c: c.effective_from):
            self._contracts[c.vendor_id].append(c)
        self.purchase_orders = {po.po_number: po for po in purchase_orders}
        self._receipts: dict[str, list[GoodsReceipt]] = defaultdict(list)
        for r in receipts:
            self._receipts[r.po_number].append(r)

    def vendor(self, vendor_id: str) -> Vendor:
        return self.vendors[vendor_id]

    def active_contract(self, vendor_id: str, as_of: date) -> Contract | None:
        active = [c for c in self._contracts[vendor_id] if c.effective_from <= as_of]
        return active[-1] if active else None

    def contracts_for(self, vendor_id: str) -> list[Contract]:
        return list(self._contracts[vendor_id])

    def ordered_line(self, po_number: str, sku: str) -> LineItem | None:
        po = self.purchase_orders.get(po_number)
        return next((line for line in (po.lines if po else []) if line.sku == sku), None)

    def received_qty(self, po_number: str, sku: str, as_of: date) -> float:
        return sum(
            r.quantities.get(sku, 0.0) for r in self._receipts[po_number] if r.received_on <= as_of
        )

    def previously_seen(self, invoice: Invoice) -> Invoice | None:
        return self._seen_invoices.get(_invoice_key(invoice))

    def billed_qty(self, po_number: str, sku: str, *, excluding: str) -> float:
        """Quantity already billed on this PO by other invoices that still stand."""
        return sum(
            line.qty
            for seen in self._seen_invoices.values()
            if seen.po_number == po_number and seen.id not in self._void | {excluding}
            for line in seen.lines
            if line.sku == sku
        )

    def set_void(self, invoice_id: str, void: bool) -> None:
        """A disputed or blocked invoice is not owed, so a corrected one may replace it."""
        if void:
            self._void.add(invoice_id)
        else:
            self._void.discard(invoice_id)

    def add_order(self, po: PurchaseOrder, receipt: GoodsReceipt) -> None:
        self.purchase_orders[po.po_number] = po
        self._receipts[po.po_number].append(receipt)

    def record_invoice(self, invoice: Invoice) -> None:
        self._seen_invoices.setdefault(_invoice_key(invoice), invoice)
