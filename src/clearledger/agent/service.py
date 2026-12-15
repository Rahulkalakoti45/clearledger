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
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import StrEnum

from clearledger.agent.policy import Decision, Outcome, PolicyConfig, decide
from clearledger.agent.precedents import (
    AnalysisConfig,
    Precedent,
    analyze,
    build_precedents,
)
from clearledger.domain.books import Books
from clearledger.domain.models import ApException, Contract, Invoice, Resolution, Vendor
from clearledger.matching.matcher import match_invoice
from clearledger.memory.base import MemoryStore
from clearledger.memory.records import (
    ResolutionRecord,
    contract_content,
    contract_document_id,
    exception_tag,
    vendor_tag,
)

log = logging.getLogger(__name__)
AGENT_NAME = "ClearLedger agent"


class CaseStatus(StrEnum):
    STRAIGHT_THROUGH = "STRAIGHT_THROUGH"  # no exceptions at all
    AUTO_RESOLVED = "AUTO_RESOLVED"  # every exception resolved by the agent
    NEEDS_REVIEW = "NEEDS_REVIEW"  # at least one exception waits for a human
    RESOLVED = "RESOLVED"  # a human finished it


@dataclass
class ExceptionCase:
    exception: ApException
    decision: Decision
    precedents: list[Precedent]
    beliefs: list[str] = field(default_factory=list)
    final: Resolution | None = None
    resolved_by: str | None = None
    note: str = ""
    memory_error: str | None = None

    @property
    def open(self) -> bool:
        return self.final is None


@dataclass
class CaseFile:
    invoice: Invoice
    vendor: Vendor
    contract_version: int
    exceptions: list[ExceptionCase]
    read_by: str = "structured"  # how the document was read: structured | llm | parser

    @property
    def status(self) -> CaseStatus:
        if not self.exceptions:
            return CaseStatus.STRAIGHT_THROUGH
        if any(e.open for e in self.exceptions):
            return CaseStatus.NEEDS_REVIEW
        if all(e.resolved_by == AGENT_NAME for e in self.exceptions):
            return CaseStatus.AUTO_RESOLVED
        return CaseStatus.RESOLVED

    def find(self, exception_type: str) -> ExceptionCase:
        for case in self.exceptions:
            if case.exception.type.value == exception_type:
                return case
        raise KeyError(exception_type)


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, time(23, 59))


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
    def process(self, invoice: Invoice) -> CaseFile:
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
        for exc_case in case.exceptions:
            if exc_case.decision.outcome is Outcome.AUTO_RESOLVED:
                self.resolve(
                    case,
                    exc_case,
                    exc_case.decision.recommended,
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
            )
        except Exception as err:  # noqa: BLE001 - memory outage must not stop AP
            log.warning("recall failed, escalating: %s", err)
            hits, memory_error = [], f"Memory unavailable: {err}"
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
        return ExceptionCase(
            exception=exc,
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
        except Exception:  # noqa: BLE001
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
        exc_case.final, exc_case.resolved_by, exc_case.note = resolution, by, note
        record = ResolutionRecord(
            invoice_id=case.invoice.id,
            invoice_number=case.invoice.invoice_number,
            vendor_id=case.vendor.id,
            vendor_name=case.vendor.name,
            exception_type=exc_case.exception.type,
            resolution=resolution,
            variance_pct=exc_case.exception.variance_pct,
            amount_at_risk=exc_case.exception.amount_at_risk,
            contract_version=case.contract_version,
            decided_on=on,
            decided_by=by,
            note=note,
            summary=exc_case.exception.summary,
        )
        try:
            self.memory.retain(
                content=record.content(),
                document_id=record.document_id,
                tags=record.tags(),
                metadata=record.metadata(),
                timestamp=end_of_day(on),
                context="Accounts payable exception resolution",
            )
        except Exception as err:  # noqa: BLE001 - the decision stands; learning can retry
            log.warning("retain failed for %s: %s", record.document_id, err)
            exc_case.memory_error = f"Not yet learned (memory unavailable): {err}"

    def learn_contract(self, contract: Contract) -> None:
        vendor = self.books.vendor(contract.vendor_id)
        self.memory.retain(
            content=contract_content(vendor, contract),
            document_id=contract_document_id(contract),
            tags=[vendor_tag(vendor.id)],
            metadata={"kind": "contract", "vendor_id": vendor.id, "version": str(contract.version)},
            timestamp=end_of_day(contract.effective_from),
            context="Vendor contract terms",
        )

    def ask(self, question: str, vendor_id: str | None = None) -> str:
        tags = [vendor_tag(vendor_id)] if vendor_id else []
        return self.memory.reflect(query=question, tags=tags).text


def _auto_note(exc_case: ExceptionCase) -> str:
    used = [p for p in exc_case.precedents if not p.stale and p.weight > 0.05][:3]
    cites = ", ".join(f"{p.record.invoice_number} ({p.record.decided_on})" for p in used)
    reason = exc_case.decision.reasons[-1] if exc_case.decision.reasons else ""
    return f"Auto-resolved from precedent: {cites}. {reason}".strip()
