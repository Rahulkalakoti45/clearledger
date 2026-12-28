"""Plays the synthetic world through the agent, one invoice at a time.

Used by both the eval (headless, the ground truth plays the clerk) and the web demo
(a person plays the clerk, or fast-forwards with "autopilot").
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from clearledger.agent.case import CaseFile
from clearledger.agent.policy import Outcome, PolicyConfig
from clearledger.agent.precedents import AnalysisConfig
from clearledger.agent.service import ApAgent
from clearledger.data.past_bills import PastBill
from clearledger.data.world import World
from clearledger.domain.errors import ForbiddenDecision
from clearledger.domain.models import ExceptionType, Invoice, Resolution
from clearledger.memory.base import MemoryStore
from clearledger.memory.records import ResolutionRecord

log = logging.getLogger(__name__)
LESSONS_AT_ONCE = 25  # in one request to memory


class IntakeError(ValueError):
    """An uploaded invoice cannot be matched to our books (unknown vendor or PO)."""


@dataclass
class Simulation:
    world: World
    memory: MemoryStore
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    fetch_beliefs: bool = False
    # Optional document-reading step (e.g. render to text and extract with the LLM).
    # Returns the invoice as read plus the method used.
    reader: Callable[[Invoice], tuple[Invoice, str]] | None = None

    def __post_init__(self) -> None:
        self.books = self.world.books()
        self.agent = ApAgent(
            self.memory, self.books, self.analysis, self.policy, fetch_beliefs=self.fetch_beliefs
        )
        self.cursor = 0
        self.cases: list[CaseFile] = []
        self._learned_contracts: set[tuple[str, int]] = set()
        self._consumed: set[str] = set()  # queued invoices that arrived early by upload
        self._uploads = 0
        self._history_ends = self.world.start

    @property
    def today(self) -> date:
        """The latest invoice date seen so far."""
        return max([self._history_ends, *(c.invoice.invoice_date for c in list(self.cases))])

    @property
    def done(self) -> bool:
        self._skip_consumed()
        return self.cursor >= len(self.world.invoices)

    def _skip_consumed(self) -> None:
        while (
            self.cursor < len(self.world.invoices)
            and self.world.invoices[self.cursor].id in self._consumed
        ):
            self.cursor += 1

    def upcoming(self, limit: int = 8) -> list[Invoice]:
        """Invoices still in the mailroom, for sample downloads."""
        queue = self.world.invoices[self.cursor :]
        return [inv for inv in queue if inv.id not in self._consumed][:limit]

    def ingest(self, invoice: Invoice, read_by: str) -> CaseFile:
        """Process an invoice that arrived as an uploaded document.

        If it is one still waiting in the queue, it is taken out of the queue (it simply
        arrived early). Anything else gets a fresh id; uploading the same invoice twice is
        caught by the duplicate check like any resubmission.
        """
        if invoice.vendor_id not in self.books.vendors:
            raise IntakeError(f"Vendor {invoice.vendor_id} is not on the vendor master.")
        if invoice.po_number not in self.books.purchase_orders:
            raise IntakeError(
                f"Purchase order {invoice.po_number} is not in our books; "
                "the invoice needs a PO before it can be matched."
            )
        po = self.books.purchase_orders[invoice.po_number]
        if po.vendor_id != invoice.vendor_id:
            raise IntakeError(f"Purchase order {po.po_number} was issued to another vendor.")
        # The demo's own calendar, or the real one for a company's own bills.
        last = max((i.invoice_date for i in self.world.invoices), default=date.today())
        latest = last + timedelta(days=31)
        if not po.issued_on <= invoice.invoice_date <= latest:
            raise IntakeError(
                f"Invoice date {invoice.invoice_date} is not plausible for an order issued on "
                f"{po.issued_on}."
            )
        queued = next(
            (
                q
                for q in self.upcoming(limit=len(self.world.invoices))
                if q.vendor_id == invoice.vendor_id and q.invoice_number == invoice.invoice_number
            ),
            None,
        )
        self._uploads += 1
        if queued is not None:
            self._consumed.add(queued.id)
            invoice = invoice.model_copy(update={"id": queued.id})
        else:
            invoice = invoice.model_copy(update={"id": f"UPLOAD-{self._uploads}-{invoice.id}"})
        self._learn_new_contracts(invoice.invoice_date)
        case = self.agent.process(invoice, arrived=self.today)
        case.read_by = read_by
        self.cases.append(case)
        return case

    def step(self, *, autopilot: bool) -> CaseFile | None:
        """Process the next invoice. With `autopilot`, the ground truth answers escalations."""
        if self.done:  # also skips invoices that already arrived by upload
            return None
        invoice = self.world.invoices[self.cursor]
        self.cursor += 1
        self._learn_new_contracts(invoice.invoice_date)
        read_by = "structured"
        if self.reader is not None and not autopilot:  # fast-forward skips the LLM read
            invoice, read_by = self.reader(invoice)
        case = self.agent.process(invoice, arrived=self.today)
        case.read_by = read_by
        self.cases.append(case)
        if autopilot:
            for exc_case in case.exceptions:
                if exc_case.decision.outcome is Outcome.ESCALATED:
                    truth = self.world.expected(invoice.id, exc_case.exception.type)
                    self.agent.resolve(
                        case,
                        exc_case,
                        truth.resolution,
                        by=truth.clerk,
                        note=truth.note,
                        on=invoice.invoice_date,
                    )
        return case

    def run(self, *, on_case=None) -> list[CaseFile]:
        while not self.done:
            case = self.step(autopilot=True)
            if on_case and case:
                on_case(case, self)
        return self.cases

    def human_resolve(
        self, invoice_id: str, exception_type: str, resolution: Resolution, clerk: str, note: str
    ) -> CaseFile:
        case = self.case(invoice_id)
        exc_case = case.find(exception_type)
        if exc_case.exception.type is ExceptionType.DUPLICATE and resolution is Resolution.APPROVE:
            raise ForbiddenDecision("A duplicate invoice can never be approved.")
        if exc_case.known_fraud and resolution is Resolution.BLOCK:
            # Confirming an alarm also removes the planted approvals behind it.
            self.agent.report_fraud(case, by=clerk, on=case.invoice.invoice_date)
            return case
        self.agent.resolve(
            case, exc_case, resolution, by=clerk, note=note, on=case.invoice.invoice_date
        )
        return case

    def report_fraud(self, invoice_id: str, by: str) -> CaseFile:
        case = self.case(invoice_id)
        self.agent.report_fraud(case, by=by, on=self.today)
        return case

    def restock(self, world: World) -> None:
        """Newer vendors, orders and contracts. Bills, decisions and memory stay."""
        self.world = world
        self.books.stock(world.vendors, world.contracts, world.purchase_orders, world.receipts)

    def start_with(self, bills: list[PastBill], lessons: list[ResolutionRecord]) -> None:
        """Begin with a company's own past: what was billed, and what was decided about it."""
        if not bills:
            return
        items = [lesson.memory() for lesson in lessons]
        for at in range(0, len(items), LESSONS_AT_ONCE):
            self.memory.retain_many(items[at : at + LESSONS_AT_ONCE])
        self._history_ends = max(self.today, *(bill.invoice.invoice_date for bill in bills))
        self._learn_new_contracts(self._history_ends)
        for bill in bills:
            self.books.record_invoice(bill.invoice)
            self.books.set_void(bill.invoice.id, bill.refused)

    def case(self, invoice_id: str) -> CaseFile:
        for case in self.cases:
            if case.invoice.id == invoice_id:
                return case
        raise KeyError(invoice_id)

    def _learn_new_contracts(self, today: date) -> None:
        new = [
            c
            for c in self.world.contracts
            if c.effective_from <= today and (c.vendor_id, c.version) not in self._learned_contracts
        ]
        if not new:
            return
        try:
            self.agent.learn_contracts(new)
        except Exception as err:  # decisions read contracts from the books, so work goes on
            log.warning("contracts not stored, will retry with the next invoice: %s", err)
            return
        self._learned_contracts.update((c.vendor_id, c.version) for c in new)
