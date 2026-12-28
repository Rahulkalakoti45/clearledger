"""The AP exception agent: match -> recall -> weigh precedents -> decide -> learn.

invoice ──► matcher (deterministic) ──► exceptions
                                          │
                Hindsight recall ◄────────┤  tags: vendor + exception type, as of today
                                          ▼
                          precedent analysis (recency, similarity, staleness)
                                          ▼
                          policy guardrails ──► AUTO_RESOLVED or ESCALATED
                                          ▼
                    human / confirmed decision ──► Hindsight retain (experience)
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, datetime

from clearledger.agent import fraud
from clearledger.agent.case import AGENT_NAME, CaseFile, ExceptionCase
from clearledger.agent.immunity import Antibody, Signal, approval_signals
from clearledger.agent.policy import Decision, Outcome, PolicyConfig, decide
from clearledger.agent.precedents import (
    MIN_WEIGHT,
    AnalysisConfig,
    analyze,
    build_precedents,
)
from clearledger.domain.books import Books
from clearledger.domain.models import (
    ApException,
    Contract,
    Invoice,
    Resolution,
    Vendor,
)
from clearledger.matching.matcher import match_invoice
from clearledger.memory.base import MemoryStore
from clearledger.memory.records import (
    contract_content,
    contract_document_id,
    end_of_day,
    exception_tag,
    vendor_tag,
)

log = logging.getLogger(__name__)


class ApAgent:
    def __init__(
        self,
        memory: MemoryStore,
        books: Books,
        analysis: AnalysisConfig | None = None,
        policy: PolicyConfig | None = None,
        *,
        fetch_beliefs: bool = False,
    ) -> None:
        self.memory = memory
        self.books = books
        self.analysis = analysis or AnalysisConfig()
        self.policy = policy or PolicyConfig()
        self.fetch_beliefs = fetch_beliefs

    # ---- perceive & decide ----------------------------------------------------------
    def process(self, invoice: Invoice, arrived: date | None = None) -> CaseFile:
        """`arrived`: the latest date known when the bill came in, if later than its own."""
        exceptions = match_invoice(invoice, self.books)
        self.books.record_invoice(invoice)
        contract = self.books.active_contract(invoice.vendor_id, invoice.invoice_date)
        version = contract.version if contract else 0
        case = CaseFile(
            invoice=invoice,
            vendor=self.books.vendor(invoice.vendor_id),
            contract_version=version,
            exceptions=[self._assess(exc, invoice, version) for exc in exceptions],
        )
        newer = self.books.active_contract(
            invoice.vendor_id, max(arrived or invoice.invoice_date, invoice.invoice_date)
        )
        for exc_case in case.exceptions:
            if newer and newer.version != version:
                exc_case.decision = _not_by_old_terms(exc_case.decision, newer)
            decision = exc_case.decision
            if decision.outcome is Outcome.AUTO_RESOLVED and decision.recommended:
                self.resolve(
                    case,
                    exc_case,
                    decision.recommended,
                    by=AGENT_NAME,
                    note=_auto_note(exc_case),
                    on=invoice.invoice_date,
                )
        return case

    def _assess(self, exc: ApException, invoice: Invoice, contract_version: int) -> ExceptionCase:
        vendor = self.books.vendor(exc.vendor_id)
        as_of = end_of_day(invoice.invoice_date)
        memory_error = None
        try:
            hits = self.memory.recall(
                query=f"How were {exc.type.value} exceptions on invoices from {vendor.name} "
                f"resolved, and why?",
                tags=[vendor_tag(vendor.id), exception_tag(exc.type)],
                as_of=as_of,
                max_tokens=8192,  # room for old decisions too: people's set the approved range
            )
        except Exception as err:  # memory outage must not stop AP
            log.warning("recall failed, escalating: %s", err)
            hits, memory_error = [], "Memory is unavailable"
        analysis = analyze(
            exc,
            build_precedents(hits),
            today=invoice.invoice_date,
            current_contract_version=contract_version,
            config=self.analysis,
        )
        decision = decide(exc, analysis, self.policy)
        if memory_error:
            decision = Decision(Outcome.ESCALATED, None, 0.0, [memory_error], ["MEMORY_DOWN"])
        signals: list[Signal] = []
        if decision.outcome is Outcome.AUTO_RESOLVED and decision.recommended is Resolution.APPROVE:
            signals = approval_signals(exc, analysis.precedents, AGENT_NAME)
            for signal in signals:
                if alarm := fraud.recognise(self.memory, signal, invoice.invoice_date):
                    decision = alarm
                    break
        return ExceptionCase(
            exception=exc,
            signals=signals,
            decision=decision,
            precedents=analysis.precedents,
            beliefs=self._beliefs(vendor, as_of) if self.fetch_beliefs else [],
            memory_error=memory_error,
        )

    def _beliefs(self, vendor: Vendor, as_of: datetime) -> list[str]:
        try:
            hits = self.memory.recall(
                query=f"What are {vendor.name}'s billing habits and how does AP treat them?",
                tags=[vendor_tag(vendor.id)],
                as_of=as_of,
                types=("observation",),
                max_tokens=600,
            )
        except Exception:
            return []
        return [h.text for h in hits[:4]]

    # ---- learn ----------------------------------------------------------------------
    def resolve(
        self,
        case: CaseFile,
        exc_case: ExceptionCase,
        resolution: Resolution,
        *,
        by: str,
        note: str,
        on: date,
    ) -> None:
        exc_case.decide(resolution, by, note)
        self.books.set_void(case.invoice.id, case.refused)
        record = case.record_of(exc_case, on)
        try:
            self.memory.retain(
                content=record.content(),
                document_id=record.document_id,
                tags=record.tags(),
                metadata=record.metadata(),
                timestamp=end_of_day(on),
                context="Accounts payable exception resolution",
            )
        except Exception as err:  # the decision stands; learning can retry
            log.warning("retain failed for %s: %s", record.document_id, err)
            exc_case.memory_error = "Not learned yet: memory is unavailable"

    def report_fraud(self, case: CaseFile, *, by: str, on: date) -> list[Antibody]:
        """A human confirms fraud, on a cleared invoice or on one stopped by an alarm."""
        antibodies = fraud.heal_and_learn(self.memory, case, by=by, on=on)
        # Only now that memory holds the lesson: a failed write leaves the case reportable.
        case.fraud_reported_by = by
        for exc_case in case.exceptions:
            exc_case.decide(Resolution.BLOCK, by, "Confirmed fraud")
        self.books.set_void(case.invoice.id, True)
        return antibodies

    def learn_contracts(self, contracts: list[Contract]) -> None:
        """Stored in one request: on day 1 every vendor's contract is new."""
        self.memory.retain_many(
            [
                {
                    "content": contract_content(self.books.vendor(c.vendor_id), c),
                    "document_id": contract_document_id(c),
                    "tags": [vendor_tag(c.vendor_id)],
                    "metadata": {
                        "kind": "contract",
                        "vendor_id": c.vendor_id,
                        "version": str(c.version),
                    },
                    "timestamp": end_of_day(c.effective_from),
                    "context": "Vendor contract terms",
                }
                for c in contracts
            ]
        )

    def ask(self, question: str, vendor_id: str | None = None) -> str:
        tags = [vendor_tag(vendor_id)] if vendor_id else []
        return self.memory.reflect(query=question, tags=tags).text


def _not_by_old_terms(decision: Decision, newer: Contract) -> Decision:
    """An earlier date on the bill must not bring an old contract back without a person."""
    approves = decision.recommended is Resolution.APPROVE
    if decision.outcome is not Outcome.AUTO_RESOLVED or not approves:
        return decision
    reason = (
        f"The bill is dated before the contract of {newer.effective_from:%d-%m-%Y}, "
        "but it arrived after that."
    )
    return replace(
        decision,
        outcome=Outcome.ESCALATED,
        recommended=None,  # the old approvals are exactly what the date would exploit
        reasons=[*decision.reasons, reason],
        flags=[*decision.flags, "BACKDATED"],
    )


def _auto_note(exc_case: ExceptionCase) -> str:
    used = [p for p in exc_case.precedents if not p.stale and p.weight > MIN_WEIGHT][:3]
    cites = ", ".join(f"{p.record.invoice_number} ({p.record.decided_on})" for p in used)
    reason = exc_case.decision.reasons[-1] if exc_case.decision.reasons else ""
    return f"Decided from past cases: {cites}. {reason}".strip()
