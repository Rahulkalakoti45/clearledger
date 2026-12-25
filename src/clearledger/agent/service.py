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

from clearledger.agent.immunity import (
    ANTIBODY_TAG,
    BURST_DAYS,
    MIN_WEIGHT,
    Antibody,
    Signal,
    SignalKind,
    approval_signals,
    signal_tag,
)
from clearledger.agent.policy import Decision, Outcome, PolicyConfig, decide
from clearledger.agent.precedents import (
    AnalysisConfig,
    Precedent,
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
    signals: list[Signal] = field(default_factory=list)  # weak on their own, see immunity.py

    @property
    def known_fraud(self) -> bool:
        return "KNOWN_FRAUD" in self.decision.flags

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
    fraud_reported_by: str | None = None

    @property
    def status(self) -> CaseStatus:
        if self.fraud_reported_by:
            return CaseStatus.RESOLVED
        if not self.exceptions:
            return CaseStatus.STRAIGHT_THROUGH
        if any(e.open for e in self.exceptions):
            return CaseStatus.NEEDS_REVIEW
        if all(e.resolved_by == AGENT_NAME for e in self.exceptions):
            return CaseStatus.AUTO_RESOLVED
        return CaseStatus.RESOLVED

    @property
    def cleared(self) -> bool:
        """True when the invoice may go on to payment release."""
        return not self.fraud_reported_by and all(
            e.final is Resolution.APPROVE for e in self.exceptions
        )

    @property
    def refused(self) -> bool:
        return any(e.final in (Resolution.DISPUTE, Resolution.BLOCK) for e in self.exceptions)

    def all_signals(self) -> list[Signal]:
        return [s for e in self.exceptions for s in e.signals]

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
                if alarm := self._alarm(signal, invoice):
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

    def _alarm(self, signal: Signal, invoice: Invoice) -> Decision | None:
        """Escalate if memory holds an antibody for `signal`, from any vendor.

        Only runs when a signal is present, so ordinary invoices cost no extra recall.
        """
        try:
            hits = self.memory.recall(
                query=f"Has a confirmed fraud shown this signal before: {signal.evidence}?",
                tags=[ANTIBODY_TAG, signal_tag(signal.kind)],
                as_of=end_of_day(invoice.invoice_date),
            )
        except Exception as err:  # cannot rule out a known fraud: ask a human
            log.warning("antibody recall failed, escalating: %s", err)
            return Decision(
                Outcome.ESCALATED, None, 0.0, ["Memory is unavailable"], ["MEMORY_DOWN"]
            )
        known = [a for h in hits if (a := Antibody.from_metadata(h.metadata))]
        if not known:
            return None
        first = known[0]
        return Decision(
            Outcome.ESCALATED,
            Resolution.BLOCK,
            1.0,
            [
                signal.evidence + ".",
                f"Same trick as {first.invoice_number} from {first.vendor_name}, confirmed as "
                f"fraud by {first.confirmed_by} on {first.learned_on}.",
            ],
            ["KNOWN_FRAUD"],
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
        exc_case.final, exc_case.resolved_by, exc_case.note = resolution, by, note
        self.books.set_void(case.invoice.id, case.refused)
        record = self._record(case, exc_case, on)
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

    @staticmethod
    def _record(case: CaseFile, exc_case: ExceptionCase, on: date) -> ResolutionRecord:
        return ResolutionRecord(
            invoice_id=case.invoice.id,
            invoice_number=case.invoice.invoice_number,
            vendor_id=case.vendor.id,
            vendor_name=case.vendor.name,
            exception_type=exc_case.exception.type,
            resolution=exc_case.final,
            variance_pct=exc_case.exception.variance_pct,
            amount_at_risk=exc_case.exception.amount_at_risk,
            contract_version=case.contract_version,
            decided_on=on,
            decided_by=exc_case.resolved_by or "",
            note=exc_case.note,
            summary=exc_case.exception.summary,
        )

    def report_fraud(self, case: CaseFile, *, by: str, on: date) -> list[Antibody]:
        """A human confirms fraud (cleared, or caught by an alarm): heal memory, then learn.

        Healing quarantines the approvals the fraud relied on or created. They keep their
        `document_id`, so the store replaces them, and they stop counting as precedents.
        """
        antibodies = []
        was_approved = case.cleared
        writes: dict[str, dict] = {}  # by document_id: stored together, so all or nothing
        for exc_case in case.exceptions:
            # An invoice stopped by an alarm left no approval of its own, but the planted
            # approvals behind it are still in memory and must go too.
            approved = exc_case.final is Resolution.APPROVE
            tainted = [self._record(case, exc_case, on)] if approved else []
            kinds = {s.kind for s in exc_case.signals}
            if kinds & {SignalKind.ONE_PERSON_TRUST, SignalKind.AMOUNT_LEAP}:
                # With a leap alone, only recent approvals are suspect; older ones may be honest.
                one_person = SignalKind.ONE_PERSON_TRUST in kinds
                tainted += [
                    p.record
                    for p in exc_case.precedents
                    if not p.stale
                    and p.weight > MIN_WEIGHT
                    and p.record.resolution is Resolution.APPROVE
                    and (one_person or (on - p.record.decided_on).days <= BURST_DAYS)
                ]
            for record in tainted:
                writes[record.document_id] = _quarantined(record, by=by, on=on)
        for signal in case.all_signals():
            antibody = Antibody(
                kind=signal.kind,
                evidence=signal.evidence,
                vendor_name=case.vendor.name,
                invoice_id=case.invoice.id,
                invoice_number=case.invoice.invoice_number,
                amount=case.invoice.total,
                learned_on=on,
                confirmed_by=by,
                was_approved=was_approved,
            )
            writes[antibody.document_id] = _antibody_memory(antibody)
            antibodies.append(antibody)
        self.memory.retain_many(list(writes.values()))
        # Only now that memory holds the lesson: a failed write leaves the case reportable.
        case.fraud_reported_by = by
        for exc_case in case.exceptions:
            exc_case.final, exc_case.resolved_by = Resolution.BLOCK, by
            exc_case.note = "Confirmed fraud"
        self.books.set_void(case.invoice.id, True)
        return antibodies

    def learn_antibodies(self, antibodies: list[Antibody]) -> None:
        self.memory.retain_many([_antibody_memory(a) for a in antibodies])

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

    def explain_fraud(self, antibody: Antibody) -> str:
        """Memory's own account of a theft. Shown to people; no decision depends on it."""
        return self.memory.reflect(
            query=(
                f"Explain the fraud on invoice {antibody.invoice_number} from "
                f"{antibody.vendor_name} to a shop owner who knows no accounting, in two or three "
                "short sentences, under 60 words in total. Say how the thief fooled the agent. If "
                "you remember frauds at other vendors, say which weakness of the agent they all "
                "used and name those vendors; if not, do not mention other frauds at all. Describe "
                "the trick; never name or blame an employee. State only what you remember, add no "
                "advice, and write plain text without codes."
            ),
            tags=[ANTIBODY_TAG],
        ).text

    def ask(self, question: str, vendor_id: str | None = None) -> str:
        tags = [vendor_tag(vendor_id)] if vendor_id else []
        return self.memory.reflect(query=question, tags=tags).text


def _antibody_memory(antibody: Antibody) -> dict:
    return {
        "content": antibody.content(),
        "document_id": antibody.document_id,
        "tags": antibody.tags(),
        "metadata": antibody.metadata(),
        "timestamp": end_of_day(antibody.learned_on),
        "context": "Confirmed invoice fraud",
    }


def _quarantined(record: ResolutionRecord, *, by: str, on: date) -> dict:
    return {
        "content": (
            f"QUARANTINED on {on.isoformat()} by {by}: the {record.exception_type.value} "
            f"approval on invoice {record.invoice_number} from {record.vendor_name} was part "
            f"of a fraud. It is not a precedent."
        ),
        "document_id": record.document_id,
        "tags": record.tags(),
        "metadata": record.metadata() | {"kind": "quarantined"},
        "timestamp": end_of_day(on),
        "context": "Confirmed invoice fraud",
    }


def _auto_note(exc_case: ExceptionCase) -> str:
    used = [p for p in exc_case.precedents if not p.stale and p.weight > 0.05][:3]
    cites = ", ".join(f"{p.record.invoice_number} ({p.record.decided_on})" for p in used)
    reason = exc_case.decision.reasons[-1] if exc_case.decision.reasons else ""
    return f"Auto-resolved from precedent: {cites}. {reason}".strip()
