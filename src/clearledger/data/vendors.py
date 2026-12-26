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

from datetime import timedelta

from clearledger.data.world import LONG_AGO, START, Sku, Truth, WorldBuilder
from clearledger.domain.models import ExceptionType, Resolution


def venkateswara(b: WorldBuilder) -> None:
    """V01: Freight billed separately, until contract v2 includes it."""
    r = b.rng
    v01 = b.vendor("V01", "Sri Venkateswara Packaging", "Telangana", "36", "Packaging")
    carton = Sku("CTN-5PLY", "5-ply corrugated carton 400x300x300", "4819", 38.50)
    pouch = Sku("POUCH-1KG", "Laminated stand-up pouch 1kg", "3923", 4.20)
    c01v1 = b.contract(v01, 1, LONG_AGO, [carton, pouch])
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


def godavari(b: WorldBuilder) -> None:
    """V02: Rounds per-litre prices up to the next rupee."""
    r = b.rng
    v02 = b.vendor("V02", "Godavari Agro Oils", "Andhra Pradesh", "37", "Edible oils")
    sun = Sku("OIL-SUN-L", "Refined sunflower oil, bulk (per litre)", "1512", 124.35)
    bran = Sku("OIL-RBO-L", "Rice bran oil, bulk (per litre)", "1512", 138.60)
    c02 = b.contract(v02, 1, LONG_AGO, [sun, bran])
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


def nizam(b: WorldBuilder) -> None:
    """V03: Ships in two lots and invoices after the first."""
    r = b.rng
    v03 = b.vendor("V03", "Nizam Spices & Masala", "Telangana", "36", "Spices")
    chilli = Sku("SPC-CHILLI", "Guntur chilli powder (kg)", "0904", 285.0)
    turmeric = Sku("SPC-TURM", "Nizamabad turmeric powder (kg)", "0910", 162.0)
    coriander = Sku("SPC-CORI", "Coriander powder (kg)", "0909", 118.0)
    c03 = b.contract(v03, 1, LONG_AGO, [chilli, turmeric, coriander])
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


def kaveri(b: WorldBuilder) -> None:
    """V04: Creeping price increases."""
    r = b.rng
    v04 = b.vendor("V04", "Kaveri Steel Containers", "Karnataka", "29", "Steel containers")
    drum = Sku("SS-DRUM-50L", "SS-304 storage drum 50L", "7310", 6450.0)
    c04 = b.contract(v04, 1, LONG_AGO, [drum])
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


def deccan(b: WorldBuilder) -> None:
    """V05: Bills from a Maharashtra branch GSTIN that is not on the vendor master."""
    r = b.rng
    v05 = b.vendor("V05", "Deccan Cold Chain Logistics", "Telangana", "36", "Cold-chain transport")
    branch_gstin = b.gstin("27", v05.name)
    reefer = Sku("REEFER-TRIP", "Reefer truck trip, Hyderabad region", "9967", 18500.0)
    c05 = b.contract(v05, 1, LONG_AGO, [reefer])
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


def hyderabad_labels(b: WorldBuilder) -> None:
    """V06: Occasional wrong GST rate."""
    r = b.rng
    v06 = b.vendor("V06", "Hyderabad Label Printers", "Telangana", "36", "Labels")
    label = Sku("LBL-ROLL", "Printed BOPP label roll (1000 labels)", "4821", 1450.0)
    c06 = b.contract(v06, 1, LONG_AGO, [label])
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


def coastal(b: WorldBuilder) -> None:
    """V07: Resubmits invoices when payment is slow."""
    r = b.rng
    v07 = b.vendor("V07", "Coastal Sugar Mills", "Andhra Pradesh", "37", "Sugar")
    sugar = Sku("SUGAR-S30", "Sugar S-30 (50 kg bag)", "1701", 2140.0)
    c07 = b.contract(v07, 1, LONG_AGO, [sugar])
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


def pragati(b: WorldBuilder) -> None:
    """V08: Courier on small orders is fine, freight on bulk orders is not."""
    r = b.rng
    v08 = b.vendor("V08", "Pragati Office Supplies", "Telangana", "36", "Office supplies")
    paper = Sku("PAPER-A4", "A4 copier paper 75gsm (ream)", "4802", 285.0)
    toner = Sku("TONER-12A", "Toner cartridge 12A", "8443", 2650.0)
    c08 = b.contract(v08, 1, LONG_AGO, [paper, toner])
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


# The order matters: all vendors draw from one random stream.
VENDORS = (
    venkateswara,
    godavari,
    nizam,
    kaveri,
    deccan,
    hyderabad_labels,
    coastal,
    pragati,
)
