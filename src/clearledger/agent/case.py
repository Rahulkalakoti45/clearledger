"""One invoice on its way through accounts payable: its exceptions and their decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum

from clearledger.agent.immunity import Signal
from clearledger.agent.policy import Decision
from clearledger.agent.precedents import Precedent
from clearledger.domain.models import ApException, Invoice, Resolution, Vendor
from clearledger.memory.records import ResolutionRecord

AGENT_NAME = "ClearLedger agent"


class CaseStatus(StrEnum):
    STRAIGHT_THROUGH = "STRAIGHT_THROUGH"  # no exceptions at all
    AUTO_RESOLVED = "AUTO_RESOLVED"  # every exception resolved by the agent
    NEEDS_REVIEW = "NEEDS_REVIEW"  # at least one exception waits for a human
    RESOLVED = "RESOLVED"  # a human finished it


@dataclass(frozen=True)
class Entry:
    resolution: Resolution
    by: str
    note: str
    at: datetime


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
    history: list[Entry] = field(default_factory=list)  # every decision, also overridden ones

    def decide(self, resolution: Resolution, by: str, note: str) -> None:
        self.final, self.resolved_by, self.note = resolution, by, note
        self.history.append(Entry(resolution, by, note, datetime.now(UTC)))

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

    def record_of(self, exc_case: ExceptionCase, on: date) -> ResolutionRecord:
        """The decision on one exception, as it is written to memory."""
        if exc_case.final is None:
            raise ValueError("nothing was decided yet")
        return ResolutionRecord(
            invoice_id=self.invoice.id,
            invoice_number=self.invoice.invoice_number,
            vendor_id=self.vendor.id,
            vendor_name=self.vendor.name,
            exception_type=exc_case.exception.type,
            resolution=exc_case.final,
            variance_pct=exc_case.exception.variance_pct,
            amount_at_risk=exc_case.exception.amount_at_risk,
            contract_version=self.contract_version,
            decided_on=on,
            decided_by=exc_case.resolved_by or "",
            note=exc_case.note,
            summary=exc_case.exception.summary,
        )
