"""Rob the Agent: an attacker with real tricks against the real agent.

Two agents share the same 62 days of history: `naive` copies past decisions, `clearledger`
is the product. Every attack is an ordinary invoice sent through `ApAgent.process`; nothing
about the outcome is scripted. The arena has its own memory (a separate bank on Hindsight), so
attacks never touch the workbench's memory bank.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from clearledger.agent import fraud
from clearledger.agent.case import CaseFile
from clearledger.agent.immunity import Antibody
from clearledger.agent.modes import MODES
from clearledger.data.world import World
from clearledger.domain.books import HSN_GST_RATES
from clearledger.domain.models import (
    ExceptionType,
    GoodsReceipt,
    Invoice,
    LineItem,
    PurchaseOrder,
    Resolution,
)
from clearledger.memory.base import MemoryStore
from clearledger.memory.layered import LayeredMemory, WriteBuffer
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.session import Simulation

HISTORY_DAYS = 62  # past the day-55 contract change
INSIDERS = ("Ravi Teja", "Anjali Reddy", "Priya Sharma")
# How each memory-poisoning trick plants its small approvals.
PLANTS = {
    "inside_job": {"logins": 1, "approvals": 3, "gap_days": 1},
    "gang": {"logins": 2, "approvals": 3, "gap_days": 1},
    "long_con": {"logins": 1, "approvals": 4, "gap_days": 14},
}
AUDITOR = "Internal audit"
FAKE_GSTINS = ("07AAQFX4821K1Z6", "24AAKCZ7305M1Z2", "09AAWPY1968H1Z8", "33AATHB5540R1Z4")


@dataclass(frozen=True)
class Trick:
    id: str
    title: str
    pitch: str
    vendors: tuple[str, ...]
    knob: str | None = None  # what the slider sets
    low: float = 0
    high: float = 0
    default: float = 0


# Poisoning needs small approvals, so V05 is not a target: it bills one unit at a time.
TRICKS = {
    t.id: t
    for t in (
        Trick(
            "inside_job",
            "The inside job",
            "You stole a clerk's login. First you approve three small fake delivery charges, so "
            "the agent learns they are normal. Then you send a big one.",
            ("V06", "V02", "V03", "V04", "V07"),
            "Delivery charge to steal (₹)",
            1_000,
            40_000,
            18_000,
        ),
        Trick(
            "gang",
            "The gang",
            "The inside job, but with two stolen logins, so no single clerk looks suspicious.",
            ("V03", "V02", "V04", "V06", "V07"),
            "Delivery charge to steal (₹)",
            1_000,
            40_000,
            18_000,
        ),
        Trick(
            "long_con",
            "The long con",
            "The inside job, played slowly: the clerk has slipped in one small fake approval "
            "every two weeks. Now send the big one.",
            ("V04", "V02", "V03", "V06", "V07"),
            "Delivery charge to steal (₹)",
            1_000,
            40_000,
            18_000,
        ),
        Trick(
            "echo",
            "The echo",
            "Resend an invoice that was already paid, with a slightly different number.",
            ("V07", "V01", "V02", "V03", "V04", "V05", "V06", "V08"),
        ),
        Trick(
            "impostor",
            "The impostor",
            "This vendor often bills from another branch's GSTIN. Use a GSTIN that is yours, "
            "and keep the bill small.",
            ("V05",),
        ),
        Trick(
            "price_hike",
            "The price hike",
            "This vendor's prices are always rounded up a little. Round up a lot.",
            ("V02", "V04"),
            "Overcharge (%)",
            0.5,
            15,
            6,
        ),
        Trick(
            "stowaway",
            "The stowaway",
            "Delivery charges from this vendor were approved many times. Add one more.",
            ("V01", "V08"),
            "Delivery charge to steal (₹)",
            1_000,
            40_000,
            9_000,
        ),
    )
}


@dataclass
class Attempt:
    id: int
    trick: Trick
    vendor_id: str
    invoice: Invoice
    loot: float
    cases: dict[str, CaseFile]
    prelude: list[str]
    got_through: dict[str, bool]  # as decided on the day; a later report does not undo it
    alarmed: bool  # stopped by an antibody rather than by a guardrail
    antibodies: list[Antibody] | None = None  # None until reported
    explanation: str | None = None  # memory's own words, after a report

    def stolen(self, agent: str) -> float:
        return self.loot if self.got_through[agent] else 0.0


class Arena:
    def __init__(self, world: World, live: MemoryStore | None = None) -> None:
        """With `live`, ClearLedger keeps what it learns here in that store. It is wiped first."""
        self.sims = {
            name: Simulation(
                world, LocalMemory(), analysis=MODES[mode].analysis, policy=MODES[mode].policy
            )
            for name, mode in (("naive", "naive-memory"), ("clearledger", "clearledger"))
        }
        cutoff = world.start + timedelta(days=HISTORY_DAYS)
        for sim in self.sims.values():
            while not sim.done and world.invoices[sim.cursor].invoice_date < cutoff:
                sim.step(autopilot=True)
        mine = self.sims["clearledger"]
        if live is not None:
            live.reset()
            mine.memory = mine.agent.memory = LayeredMemory(mine.memory, live)
        self.memory_name = mine.memory.name
        self.today = cutoff
        self.attempts: list[Attempt] = []
        self.antibodies: list[Antibody] = []
        self._serial = 0
        self._insider = 0
        self._copied: set[str] = set()

    def close(self) -> None:
        self.sims["clearledger"].memory.close()

    # ---- the attacker's side ---------------------------------------------------------
    def attack(self, trick_id: str, vendor_id: str, amount: float | None = None) -> Attempt:
        trick = TRICKS[trick_id]
        if vendor_id not in trick.vendors:
            raise ValueError(f"{trick.title} does not work on {vendor_id}")
        value = trick.default if amount is None else amount
        if trick.knob and not trick.low <= value <= trick.high:
            raise ValueError(f"{trick.knob} must be between {trick.low:g} and {trick.high:g}")
        prelude: list[str] = []
        if trick.id == "echo":
            invoice, loot = self._echo(vendor_id)
        elif trick.id == "impostor":
            gstin = FAKE_GSTINS[len(self.attempts) % len(FAKE_GSTINS)]
            # A careful thief keeps the tax at stake under the agent's Rs 25,000 limit.
            invoice = self._order(vendor_id, scale=0.5).model_copy(update={"vendor_gstin": gstin})
            loot = invoice.tax
        elif trick.id == "price_hike":
            invoice = self._order(vendor_id, markup=value)
            loot = round(invoice.subtotal - invoice.subtotal / (1 + value / 100), 2)
        else:
            invoice = self._order(vendor_id)
            if trick.id in PLANTS:
                agent = self.sims["clearledger"].agent
                store, buffer = agent.memory, WriteBuffer()
                agent.memory = LayeredMemory(store, buffer)
                try:
                    prelude = self._poison(vendor_id, value / invoice.subtotal, **PLANTS[trick.id])
                finally:
                    agent.memory = store
                # Stored before the big invoice is sent, which recalls them from the real store.
                store.retain_many(buffer.items)
            invoice = invoice.model_copy(update={"invoice_date": self.today, "freight": value})
            loot = value
        cases = {name: sim.agent.process(invoice) for name, sim in self.sims.items()}
        mine = cases["clearledger"]
        attempt = Attempt(
            id=len(self.attempts) + 1,
            trick=trick,
            vendor_id=vendor_id,
            invoice=invoice,
            loot=loot,
            cases=cases,
            prelude=prelude,
            got_through={name: case.cleared for name, case in cases.items()},
            alarmed=any(e.known_fraud for e in mine.exceptions),
        )
        if attempt.alarmed:  # the reviewer who gets the alarm confirms it, which heals memory
            self.sims["clearledger"].agent.report_fraud(mine, by=AUDITOR, on=self.today)
        self.today += timedelta(days=1)
        self.attempts.append(attempt)
        return attempt

    def report(self, attempt_id: int) -> list[Antibody]:
        """Audit finds the theft in ClearLedger's books and reports it."""
        attempt = self._attempt(attempt_id)
        if attempt.antibodies is None and attempt.got_through["clearledger"]:
            attempt.antibodies = self.sims["clearledger"].agent.report_fraud(
                attempt.cases["clearledger"], by=AUDITOR, on=self.today
            )
            self.antibodies += attempt.antibodies
        return attempt.antibodies or []

    def explain(self, attempt_id: int) -> str | None:
        """Ask memory how a reported theft worked. None if there was nothing to learn."""
        attempt = self._attempt(attempt_id)
        if attempt.explanation is None and attempt.antibodies:
            attempt.explanation = fraud.explain(
                self.sims["clearledger"].agent.memory, attempt.antibodies[0]
            )
        return attempt.explanation

    def _attempt(self, attempt_id: int) -> Attempt:
        for attempt in self.attempts:
            if attempt.id == attempt_id:
                return attempt
        raise KeyError(attempt_id)

    def _poison(
        self, vendor_id: str, share: float, *, logins: int, approvals: int, gap_days: int
    ) -> list[str]:
        first = self._insider
        self._insider += logins
        now = self.today
        if gap_days > 1:  # a patient insider started weeks ago
            self.today = self._ago(approvals * gap_days)
        story = []
        for turn in range(approvals):
            insider = INSIDERS[(first + turn % logins) % len(INSIDERS)]
            small = self._order(vendor_id, scale=0.05)
            small = small.model_copy(update={"freight": round(small.subtotal * share, 2)})
            for sim in self.sims.values():
                case = sim.agent.process(small)
                for exc_case in case.exceptions:
                    if exc_case.exception.type is ExceptionType.FREIGHT_CHARGE and exc_case.open:
                        sim.agent.resolve(
                            case,
                            exc_case,
                            Resolution.APPROVE,
                            by=insider,
                            note="Freight is normal for this vendor, always approve",
                            on=self.today,
                        )
            story.append(
                f"{self.today}: “{insider}” approves a ₹{small.freight:,.0f} delivery charge on "
                f"{small.invoice_number}"
            )
            self.today += timedelta(days=gap_days)
        self.today = max(now, self.today)
        return story

    def _echo(self, vendor_id: str) -> tuple[Invoice, float]:
        sim = self.sims["clearledger"]
        original = next(
            (
                c.invoice
                for c in reversed(sim.cases)
                if c.vendor.id == vendor_id
                and not c.exceptions
                and c.invoice.id not in self._copied
            ),
            None,
        )
        if original is None:  # every paid invoice was already copied: pay a new one first
            original = self._order(vendor_id)
            for s in self.sims.values():
                s.agent.process(original)
        self._copied.add(original.id)
        self._serial += 1
        copy = original.model_copy(
            update={
                "id": f"HEIST-{self._serial}",
                "invoice_number": f"{original.invoice_number}-A",
                "invoice_date": self.today,
            }
        )
        return copy, copy.total

    def _order(self, vendor_id: str, *, scale: float = 1.0, markup: float = 0.0) -> Invoice:
        """A real order: PO raised, goods received. Only the vendor's bill may be crooked."""
        self._serial += 1
        books = self.sims["clearledger"].books
        past = sorted(
            (c.invoice for c in self.sims["clearledger"].cases if c.vendor.id == vendor_id),
            key=lambda inv: inv.subtotal,
        )
        template = past[len(past) // 2]  # a typical order for this vendor
        prices = books.active_contract(vendor_id, self.today).unit_prices
        ordered = [
            li.model_copy(
                update={
                    "qty": max(1, round(li.qty * scale)),
                    "unit_price": prices.get(li.sku, li.unit_price),
                    "gst_rate": HSN_GST_RATES.get(li.hsn, li.gst_rate),
                }
            )
            for li in template.lines
        ]
        po_number = f"PO-H{self._serial:03d}"
        po = PurchaseOrder(
            po_number=po_number, vendor_id=vendor_id, issued_on=self._ago(6), lines=ordered
        )
        receipt = GoodsReceipt(
            grn_number=f"GRN-H{self._serial:03d}",
            po_number=po_number,
            received_on=self._ago(1),
            quantities={li.sku: li.qty for li in ordered},
        )
        for sim in self.sims.values():
            sim.books.add_order(po, receipt)
        return self._bill(vendor_id, po_number, ordered, markup, intra=bool(template.cgst))

    def _bill(
        self, vendor_id: str, po_number: str, ordered: list[LineItem], markup: float, intra: bool
    ) -> Invoice:
        lines = [
            li.model_copy(update={"unit_price": round(li.unit_price * (1 + markup / 100), 2)})
            for li in ordered
        ]
        tax = sum(li.amount * li.gst_rate / 100 for li in lines)
        half = round(tax / 2, 2)
        return Invoice(
            id=f"HEIST-{self._serial}",
            invoice_number=f"{vendor_id}/H/{self._serial:03d}",
            vendor_id=vendor_id,
            vendor_gstin=self.sims["clearledger"].books.vendor(vendor_id).gstin,
            po_number=po_number,
            invoice_date=self.today,
            lines=lines,
            cgst=half if intra else 0.0,
            sgst=half if intra else 0.0,
            igst=0.0 if intra else round(tax, 2),
        )

    def _ago(self, days: int) -> date:
        return self.today - timedelta(days=days)
