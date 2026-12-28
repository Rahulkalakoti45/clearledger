"""What would the agent have done with bills a company has already dealt with?

The agent starts empty and only suggests ("shadow mode"). After each bill it learns what the
company's people really decided, as it would at work. Runs on the offline memory: no bill leaves
the computer, and the desk is not touched.

What people decided is not taken for the truth. Where the agent differs, a person has to look.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from clearledger.agent.case import CaseFile, ExceptionCase
from clearledger.agent.policy import Outcome
from clearledger.agent.service import ApAgent
from clearledger.data.past_bills import PastBill
from clearledger.data.world import World
from clearledger.domain.books import Books
from clearledger.domain.models import (
    ExceptionType,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    Resolution,
)
from clearledger.eval.replay import MINUTES_PER_AUTO_REVIEW, MINUTES_PER_MANUAL_EXCEPTION
from clearledger.memory.local_store import LocalMemory
from clearledger.memory.records import ResolutionRecord


@dataclass
class PastProblem:
    """One problem on one bill: what the agent would have done, and what people did."""

    bill: PastBill
    case: CaseFile
    found: ExceptionCase

    @property
    def alone(self) -> bool:
        return self.found.decision.outcome is Outcome.AUTO_RESOLVED

    @property
    def same(self) -> bool:
        return self.found.decision.recommended is self.bill.decision

    @property
    def worth_a_look(self) -> bool:
        """It was paid although a check that needs no memory says too much was asked."""
        exc = self.found.exception
        extra_delivery = (
            exc.type is ExceptionType.FREIGHT_CHARGE
            and exc.details.get("freight_included") == "True"
        )
        return self.bill.decision is Resolution.APPROVE and (
            extra_delivery
            or exc.type
            in (
                ExceptionType.DUPLICATE,
                ExceptionType.PRICE_VARIANCE,
                ExceptionType.QTY_MISMATCH,
                ExceptionType.TAX_RATE_MISMATCH,
            )
        )


@dataclass
class PastResult:
    bills: list[PastBill]
    problems: list[PastProblem] = field(default_factory=list)
    unclear: list[CaseFile] = field(default_factory=list)  # which problem was the decision about?
    unseen: list[PastBill] = field(default_factory=list)  # people objected, the checks did not
    lessons: list[ResolutionRecord] = field(default_factory=list)

    @property
    def clean(self) -> int:
        touched = {p.case.invoice.id for p in self.problems} | {c.invoice.id for c in self.unclear}
        return len(self.bills) - len(touched) - len(self.unseen)

    @property
    def last_day(self) -> date:
        return self.bills[-1].invoice.invoice_date

    @property
    def minutes(self) -> tuple[float, float]:
        """Time on problems without the agent, and with it."""
        alone = sum(p.alone for p in self.problems)
        asked = len(self.problems) - alone
        with_agent = alone * MINUTES_PER_AUTO_REVIEW + asked * MINUTES_PER_MANUAL_EXCEPTION
        return len(self.problems) * MINUTES_PER_MANUAL_EXCEPTION, with_agent


def try_on_past_bills(world: World, bills: list[PastBill]) -> PastResult:
    result = PastResult(bills)
    agent = ApAgent(LocalMemory(), _books(world, bills), shadow=True)
    for bill in bills:
        case = agent.process(_with_order(bill), arrived=bill.invoice.invoice_date)
        if not case.exceptions:
            if bill.decision is not Resolution.APPROVE:
                result.unseen.append(bill)
            agent.books.set_void(case.invoice.id, bill.refused)
            continue
        if len(case.exceptions) > 1 and bill.decision is not Resolution.APPROVE:
            # One decision, several problems. Guessing which one it meant would teach nonsense.
            result.unclear.append(case)
            agent.books.set_void(case.invoice.id, bill.refused)
            continue
        for found in case.exceptions:
            result.problems.append(PastProblem(bill, case, found))
            found.precedents = []  # not shown, and with many bills they fill the memory
            if found.exception.type is ExceptionType.DUPLICATE:
                continue  # a hard rule: nothing to learn, whatever was done
            agent.resolve(
                case,
                found,
                bill.decision,
                by=bill.by,
                note=bill.reason or "No reason was written down.",
                on=bill.invoice.invoice_date,
            )
            result.lessons.append(case.record_of(found, bill.invoice.invoice_date))
    return result


def _with_order(bill: PastBill) -> Invoice:
    """A bill without an order is measured against itself: only its price against a contract,
    its delivery charge, its GSTIN and whether it is a duplicate can be checked."""
    if bill.invoice.po_number:
        return bill.invoice
    return bill.invoice.model_copy(update={"po_number": f"none:{bill.invoice.id}"})


def _books(world: World, bills: list[PastBill]) -> Books:
    books = world.books()
    for bill in bills:
        if bill.invoice.po_number:
            continue
        invoice = _with_order(bill)
        came: dict[str, float] = {}
        for line in invoice.lines:
            came[line.sku] = came.get(line.sku, 0.0) + line.qty
        number, on = invoice.po_number, invoice.invoice_date
        books.add_order(
            PurchaseOrder(
                po_number=number, vendor_id=invoice.vendor_id, issued_on=on, lines=invoice.lines
            ),
            GoodsReceipt(grn_number=number, po_number=number, received_on=on, quantities=came),
        )
    return books
