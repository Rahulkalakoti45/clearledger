"""The synthetic world: what it contains, and the builder that writes it one invoice at a time."""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from clearledger.domain.books import HSN_GST_RATES, Books
from clearledger.domain.models import (
    BUYER_STATE_CODE,
    Contract,
    ExceptionType,
    GoodsReceipt,
    Invoice,
    LineItem,
    PurchaseOrder,
    Resolution,
    Vendor,
)

START = date(2026, 9, 14)
DAYS = 90
LONG_AGO = START - timedelta(days=200)  # first contracts predate the replay
CLERKS = ("Priya Sharma", "Ravi Teja", "Anjali Reddy")


@dataclass(frozen=True)
class Sku:
    code: str
    description: str
    hsn: str
    price: float


@dataclass(frozen=True)
class Truth:
    resolution: Resolution
    note: str
    clerk: str


@dataclass
class World:
    vendors: list[Vendor]
    contracts: list[Contract]
    purchase_orders: list[PurchaseOrder]
    receipts: list[GoodsReceipt]
    invoices: list[Invoice]
    truth: dict[str, Truth] = field(default_factory=dict)
    start: date = START

    def books(self) -> Books:
        return Books(self.vendors, self.contracts, self.purchase_orders, self.receipts)

    def expected(self, invoice_id: str, exception_type: ExceptionType) -> Truth:
        key = f"{invoice_id}:{exception_type.value}"
        return self.truth.get(
            key, Truth(Resolution.DISPUTE, "Unexpected discrepancy - query the vendor.", CLERKS[0])
        )

    def save(self, path: Path) -> None:
        payload = {
            "vendors": [v.model_dump(mode="json") for v in self.vendors],
            "contracts": [c.model_dump(mode="json") for c in self.contracts],
            "purchase_orders": [p.model_dump(mode="json") for p in self.purchase_orders],
            "receipts": [r.model_dump(mode="json") for r in self.receipts],
            "invoices": [i.model_dump(mode="json") for i in self.invoices],
            "truth": {k: [t.resolution.value, t.note, t.clerk] for k, t in self.truth.items()},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=1))


class WorldBuilder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)  # noqa: S311 - a repeatable world, not a secret
        self.vendors: list[Vendor] = []
        self.contracts: list[Contract] = []
        self.pos: list[PurchaseOrder] = []
        self.grns: list[GoodsReceipt] = []
        self.invoices: list[Invoice] = []
        self.truth: dict[str, Truth] = {}
        self._seq = 0

    # ---- master data -------------------------------------------------------------
    def gstin(self, state_code: str, name: str) -> str:
        # GSTIN = state code (2) + PAN (5 letters, 4 digits, 1 letter) + entity + "Z" + check
        letters = "".join(self.rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ") for _ in range(2))
        digits = self.rng.randint(1000, 9999)
        pan = f"AA{letters}{name[0].upper()}{digits}{self.rng.choice('ABCDEFGH')}"
        return f"{state_code}{pan}1Z{self.rng.choice('0123456789ABCDEFGH')}"

    def vendor(self, vid: str, name: str, state: str, state_code: str, category: str) -> Vendor:
        v = Vendor(
            id=vid, name=name, gstin=self.gstin(state_code, name), state=state, category=category
        )
        self.vendors.append(v)
        return v

    def contract(
        self,
        vendor: Vendor,
        version: int,
        effective: date,
        skus: list[Sku],
        freight_included: bool = False,
        notes: str = "",
        uplift: float = 0.0,
    ) -> Contract:
        c = Contract(
            vendor_id=vendor.id,
            version=version,
            effective_from=effective,
            unit_prices={s.code: round(s.price * (1 + uplift), 2) for s in skus},
            freight_included=freight_included,
            notes=notes,
        )
        self.contracts.append(c)
        return c

    # ---- transactions -------------------------------------------------------------
    def invoice(
        self,
        vendor: Vendor,
        day: date,
        number: str,
        contract: Contract,
        items: Sequence[tuple[Sku, float]],
        *,
        price_factor: dict[str, float] | None = None,
        round_up_prices: bool = False,
        freight: float = 0.0,
        first_lot_share: float = 1.0,
        gstin: str | None = None,
        gst_override: float | None = None,
        truths: dict[ExceptionType, Truth] | None = None,
    ) -> Invoice:
        self._seq += 1
        po_number = f"PO-DFF-{26000 + self._seq}"
        po_lines, inv_lines = _lines(items, contract, price_factor, round_up_prices, gst_override)
        issued = day - timedelta(days=self.rng.randint(4, 9))
        self.pos.append(
            PurchaseOrder(
                po_number=po_number, vendor_id=vendor.id, issued_on=issued, lines=po_lines
            )
        )
        first: dict[str, float] = {sku.code: round(qty * first_lot_share) for sku, qty in items}
        self.grns.append(
            GoodsReceipt(
                grn_number=f"GRN-{40000 + self._seq}",
                po_number=po_number,
                received_on=day - timedelta(days=self.rng.randint(0, 2)),
                quantities=first,
            )
        )
        if first_lot_share < 1.0:
            rest = {sku.code: qty - first[sku.code] for sku, qty in items}
            self.grns.append(
                GoodsReceipt(
                    grn_number=f"GRN-{40000 + self._seq}-B",
                    po_number=po_number,
                    received_on=day + timedelta(days=self.rng.randint(2, 5)),
                    quantities=rest,
                )
            )
        billing_gstin = gstin or vendor.gstin
        tax = sum(line.amount * line.gst_rate / 100 for line in inv_lines)
        intra = billing_gstin[:2] == BUYER_STATE_CODE
        inv = Invoice(
            id=f"{vendor.id}-{number.replace('/', '-')}-{self._seq}",
            invoice_number=number,
            vendor_id=vendor.id,
            vendor_gstin=billing_gstin,
            po_number=po_number,
            invoice_date=day,
            lines=inv_lines,
            freight=round(freight, 2),
            cgst=round(tax / 2, 2) if intra else 0.0,
            sgst=round(tax / 2, 2) if intra else 0.0,
            igst=0.0 if intra else round(tax, 2),
        )
        self.invoices.append(inv)
        for etype, t in (truths or {}).items():
            self.truth[f"{inv.id}:{etype.value}"] = t
        return inv

    def resubmit(self, original: Invoice, day: date, truth: Truth) -> None:
        self._seq += 1
        dup = original.model_copy(update={"id": f"{original.id}-R{self._seq}", "invoice_date": day})
        self.invoices.append(dup)
        self.truth[f"{dup.id}:{ExceptionType.DUPLICATE.value}"] = truth

    def clerk(self) -> str:
        return self.rng.choice(CLERKS)

    def days(self, every: int, offset: int):
        for d in range(offset, DAYS, every):
            yield START + timedelta(days=d + self.rng.choice((0, 0, 1)))


def _lines(
    items: Sequence[tuple[Sku, float]],
    contract: Contract,
    price_factor: dict[str, float] | None,
    round_up_prices: bool,
    gst_override: float | None,
) -> tuple[list[LineItem], list[LineItem]]:
    """What was ordered at contract prices, and what the vendor billed for it."""
    ordered, billed = [], []
    for sku, qty in items:
        rate = HSN_GST_RATES[sku.hsn]
        line = LineItem(
            sku=sku.code,
            description=sku.description,
            hsn=sku.hsn,
            qty=qty,
            unit_price=contract.unit_prices[sku.code],
            gst_rate=rate,
        )
        price = line.unit_price * (price_factor or {}).get(sku.code, 1.0)
        if round_up_prices:
            price = float(int(price) + 1)
        ordered.append(line)
        billed.append(
            line.model_copy(
                update={
                    "unit_price": round(price, 2),
                    "gst_rate": rate if gst_override is None else gst_override,
                }
            )
        )
    return ordered, billed
