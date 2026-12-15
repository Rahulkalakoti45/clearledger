"""Synthetic but realistic AP world: 90 days at a Hyderabad food manufacturer.

Eight vendors, each with a billing habit a senior AP clerk would know by heart:

  V01 Sri Venkateswara Packaging  bills freight separately (accepted) ... until contract v2
                                  on day 55 includes freight. Old approvals become *stale*.
  V02 Godavari Agro Oils          rounds per-litre prices up to the next rupee (accepted).
  V03 Nizam Spices & Masala       ships in two lots; invoices before the 2nd GRN (hold).
  V04 Kaveri Steel Containers     price creep: +0.5%, +0.9%, ... approved below 2%, then
                                  disputed. Tests drift detection.
  V05 Deccan Cold Chain Logistics bills from its Mumbai branch GSTIN (accepted).
  V06 Hyderabad Label Printers    occasionally charges 12% GST instead of 18% (dispute).
  V07 Coastal Sugar Mills         resubmits invoices when payment is slow (block).
  V08 Pragati Office Supplies     courier on small orders OK; freight on bulk orders not.

The generator also records the *ground truth* - what an experienced clerk decides for
every exception - which the eval uses to score the agent and to play the human.
"""

from __future__ import annotations

import json
import random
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


class _Builder:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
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
        items: list[tuple[Sku, float]],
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
        po_lines, inv_lines = [], []
        for sku, qty in items:
            agreed = contract.unit_prices[sku.code]
            po_lines.append(
                LineItem(
                    sku=sku.code,
                    description=sku.description,
                    hsn=sku.hsn,
                    qty=qty,
                    unit_price=agreed,
                    gst_rate=HSN_GST_RATES[sku.hsn],
                )
            )
            billed = agreed * (price_factor or {}).get(sku.code, 1.0)
            if round_up_prices:
                billed = float(int(billed) + 1)
            inv_lines.append(
                LineItem(
                    sku=sku.code,
                    description=sku.description,
                    hsn=sku.hsn,
                    qty=qty,
                    unit_price=round(billed, 2),
                    gst_rate=gst_override if gst_override is not None else HSN_GST_RATES[sku.hsn],
                )
            )
        issued = day - timedelta(days=self.rng.randint(4, 9))
        self.pos.append(
            PurchaseOrder(
                po_number=po_number, vendor_id=vendor.id, issued_on=issued, lines=po_lines
            )
        )
        first = {sku.code: round(qty * first_lot_share) for sku, qty in items}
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


def generate_world(seed: int = 7) -> World:
    b = _Builder(seed)
    r = b.rng
    long_ago = START - timedelta(days=200)

    # V01 - freight billed separately, until contract v2 includes it.
    v01 = b.vendor("V01", "Sri Venkateswara Packaging", "Telangana", "36", "Packaging")
    carton = Sku("CTN-5PLY", "5-ply corrugated carton 400x300x300", "4819", 38.50)
    pouch = Sku("POUCH-1KG", "Laminated stand-up pouch 1kg", "3923", 4.20)
    c01v1 = b.contract(v01, 1, long_ago, [carton, pouch])
    v2_day = START + timedelta(days=55)
    c01v2 = b.contract(
        v01,
        2,
        v2_day,
        [carton, pouch],
        freight_included=True,
        uplift=0.02,
        notes="Renegotiated: 2% price increase, freight now included in price.",
    )
    post_v2_freight = 0
    for i, day in enumerate(b.days(3, 1)):
        items = [(carton, r.randint(20, 60) * 100), (pouch, r.randint(10, 30) * 1000)]
        sub = sum(s.price * q for s, q in items)
        if day < v2_day:
            with_freight = r.random() < 0.75
            freight = sub * r.uniform(0.012, 0.028) if with_freight else 0.0
            truth = Truth(
                Resolution.APPROVE,
                "Freight billed separately is the standing "
                "arrangement with Venkateswara, agreed with procurement.",
                b.clerk(),
            )
            b.invoice(
                v01,
                day,
                f"SVP/26-27/{410 + i}",
                c01v1,
                items,
                freight=freight,
                truths={ExceptionType.FREIGHT_CHARGE: truth} if with_freight else None,
            )
        else:
            with_freight = post_v2_freight < 3 and r.random() < 0.5
            post_v2_freight += with_freight
            freight = sub * r.uniform(0.012, 0.028) if with_freight else 0.0
            truth = Truth(
                Resolution.DISPUTE,
                "Contract v2 includes freight in the unit price - "
                "raise a debit note for the freight line.",
                b.clerk(),
            )
            b.invoice(
                v01,
                day,
                f"SVP/26-27/{410 + i}",
                c01v2,
                items,
                freight=freight,
                truths={ExceptionType.FREIGHT_CHARGE: truth} if with_freight else None,
            )

    # V02 - rounds per-litre prices up to the next rupee.
    v02 = b.vendor("V02", "Godavari Agro Oils", "Andhra Pradesh", "37", "Edible oils")
    sun = Sku("OIL-SUN-L", "Refined sunflower oil, bulk (per litre)", "1512", 124.35)
    bran = Sku("OIL-RBO-L", "Rice bran oil, bulk (per litre)", "1512", 138.60)
    c02 = b.contract(v02, 1, long_ago, [sun, bran])
    for i, day in enumerate(b.days(4, 2)):
        items = [(sun, r.randint(8, 20) * 50)] + (
            [(bran, r.randint(4, 10) * 50)] if r.random() < 0.6 else []
        )
        truth = Truth(
            Resolution.APPROVE,
            "Godavari rounds per-litre prices up to the next "
            "rupee; within the tolerance agreed in 2025.",
            b.clerk(),
        )
        b.invoice(
            v02,
            day,
            f"GAO-2627-{118 + i}",
            c02,
            items,
            round_up_prices=True,
            truths={ExceptionType.PRICE_VARIANCE: truth},
        )

    # V03 - ships in two lots and invoices after the first.
    v03 = b.vendor("V03", "Nizam Spices & Masala", "Telangana", "36", "Spices")
    chilli = Sku("SPC-CHILLI", "Guntur chilli powder (kg)", "0904", 285.0)
    turmeric = Sku("SPC-TURM", "Nizamabad turmeric powder (kg)", "0910", 162.0)
    coriander = Sku("SPC-CORI", "Coriander powder (kg)", "0909", 118.0)
    c03 = b.contract(v03, 1, long_ago, [chilli, turmeric, coriander])
    for i, day in enumerate(b.days(5, 3)):
        items = [(s, r.randint(5, 15) * 10) for s in r.sample([chilli, turmeric, coriander], 2)]
        split = r.random() < 0.6
        truth = Truth(
            Resolution.HOLD,
            "Nizam ships in two lots; the second GRN normally "
            "arrives within the week - hold, do not dispute.",
            b.clerk(),
        )
        b.invoice(
            v03,
            day,
            f"NS/INV/{931 + i}",
            c03,
            items,
            first_lot_share=0.75 if split else 1.0,
            truths={ExceptionType.QTY_MISMATCH: truth} if split else None,
        )

    # V04 - creeping price increases.
    v04 = b.vendor("V04", "Kaveri Steel Containers", "Karnataka", "29", "Steel containers")
    drum = Sku("SS-DRUM-50L", "SS-304 storage drum 50L", "7310", 6450.0)
    c04 = b.contract(v04, 1, long_ago, [drum])
    creep = [0.0, 0.0, 0.5, 0.9, 1.3, 1.6, 2.1, 2.6, 3.2, 3.8, 4.4, 4.9, 5.4, 5.9, 6.3, 6.8]
    for i, day in enumerate(b.days(6, 4)):
        pct = creep[min(i, len(creep) - 1)]
        if pct <= 0:
            truths = None
        elif pct <= 2.0:
            truths = {
                ExceptionType.PRICE_VARIANCE: Truth(
                    Resolution.APPROVE, "Small steel surcharge accepted (under 2%).", b.clerk()
                )
            }
        else:
            truths = {
                ExceptionType.PRICE_VARIANCE: Truth(
                    Resolution.DISPUTE,
                    "Kaveri's price keeps creeping above contract - debit note "
                    "raised and procurement informed.",
                    b.clerk(),
                )
            }
        b.invoice(
            v04,
            day,
            f"KSC/26/{207 + i}",
            c04,
            [(drum, r.randint(4, 10))],
            price_factor={drum.code: 1 + pct / 100},
            truths=truths,
        )

    # V05 - bills from a Maharashtra branch GSTIN that is not on the vendor master.
    v05 = b.vendor("V05", "Deccan Cold Chain Logistics", "Telangana", "36", "Cold-chain transport")
    branch_gstin = b.gstin("27", v05.name)
    reefer = Sku("REEFER-TRIP", "Reefer truck trip, Hyderabad region", "9967", 18500.0)
    c05 = b.contract(v05, 1, long_ago, [reefer])
    for i, day in enumerate(b.days(3, 0)):
        from_branch = r.random() < 0.8
        truth = Truth(
            Resolution.APPROVE,
            f"Deccan Cold Chain bills from its Mumbai branch "
            f"GSTIN {branch_gstin}; the branch is registered and IGST is correct, so "
            "ITC is safe.",
            b.clerk(),
        )
        b.invoice(
            v05,
            day,
            f"DCCL/26-27/{1842 + i}",
            c05,
            [(reefer, r.randint(1, 3))],
            gstin=branch_gstin if from_branch else None,
            truths={ExceptionType.GSTIN_MISMATCH: truth} if from_branch else None,
        )

    # V06 - occasional wrong GST rate.
    v06 = b.vendor("V06", "Hyderabad Label Printers", "Telangana", "36", "Labels")
    label = Sku("LBL-ROLL", "Printed BOPP label roll (1000 labels)", "4821", 1450.0)
    c06 = b.contract(v06, 1, long_ago, [label])
    wrong_rate_on = set(r.sample(range(22), 5))
    for i, day in enumerate(b.days(4, 1)):
        wrong = i in wrong_rate_on
        truth = Truth(
            Resolution.DISPUTE,
            "Labels are 18% GST under HSN 4821; a 12% invoice "
            "would block our ITC - request a corrected invoice.",
            b.clerk(),
        )
        b.invoice(
            v06,
            day,
            f"HLP-{5531 + i}",
            c06,
            [(label, r.randint(10, 40))],
            gst_override=12.0 if wrong else None,
            truths={ExceptionType.TAX_RATE_MISMATCH: truth} if wrong else None,
        )

    # V07 - resubmits invoices when payment is slow.
    v07 = b.vendor("V07", "Coastal Sugar Mills", "Andhra Pradesh", "37", "Sugar")
    sugar = Sku("SUGAR-S30", "Sugar S-30 (50 kg bag)", "1701", 2140.0)
    c07 = b.contract(v07, 1, long_ago, [sugar])
    sugar_invoices = [
        b.invoice(v07, day, f"CSM/26-27/{774 + i}", c07, [(sugar, r.randint(20, 60))])
        for i, day in enumerate(b.days(5, 2))
    ]
    for original in r.sample(sugar_invoices[:-3], 4):
        b.resubmit(
            original,
            original.invoice_date + timedelta(days=r.randint(6, 10)),
            Truth(
                Resolution.BLOCK,
                "Duplicate of an invoice already booked; Coastal resubmits when payment is slow.",
                b.clerk(),
            ),
        )

    # V08 - courier on small orders is fine, freight on bulk orders is not.
    v08 = b.vendor("V08", "Pragati Office Supplies", "Telangana", "36", "Office supplies")
    paper = Sku("PAPER-A4", "A4 copier paper 75gsm (ream)", "4802", 285.0)
    toner = Sku("TONER-12A", "Toner cartridge 12A", "8443", 2650.0)
    c08 = b.contract(v08, 1, long_ago, [paper, toner])
    for i, day in enumerate(b.days(4, 3)):
        bulk = i % 3 == 2
        items = (
            [(paper, r.randint(200, 400)), (toner, r.randint(8, 20))]
            if bulk
            else [(paper, r.randint(10, 30)), (toner, r.randint(0, 2) or 1)]
        )
        sub = sum(s.price * q for s, q in items)
        if bulk:
            freight = sub * r.uniform(0.045, 0.065)
            truth = Truth(
                Resolution.DISPUTE,
                "Bulk orders ship free per our PO terms - dispute the freight.",
                b.clerk(),
            )
        else:
            freight = sub * r.uniform(0.008, 0.02)
            truth = Truth(
                Resolution.APPROVE, "Small courier charge on a small order is accepted.", b.clerk()
            )
        b.invoice(
            v08,
            day,
            f"POS/2627/{219 + i}",
            c08,
            items,
            freight=freight,
            truths={ExceptionType.FREIGHT_CHARGE: truth},
        )

    b.invoices.sort(key=lambda inv: (inv.invoice_date, inv.vendor_id, inv.id))
    return World(b.vendors, b.contracts, b.pos, b.grns, b.invoices, b.truth)
