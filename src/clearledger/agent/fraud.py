"""What the agent does about fraud: recognise a known trick, heal memory, learn, explain.

`immunity.py` defines the signals and antibodies; this module moves them in and out of memory.
"""

from __future__ import annotations

import logging
from datetime import date

from clearledger.agent.case import CaseFile, ExceptionCase
from clearledger.agent.immunity import (
    ANTIBODY_TAG,
    BURST_DAYS,
    Antibody,
    Signal,
    SignalKind,
    signal_tag,
)
from clearledger.agent.policy import Decision, Outcome
from clearledger.agent.precedents import MIN_WEIGHT
from clearledger.domain.models import Resolution
from clearledger.memory.base import MemoryStore
from clearledger.memory.records import ResolutionRecord, end_of_day

log = logging.getLogger(__name__)


def recognise(memory: MemoryStore, signal: Signal, on: date) -> Decision | None:
    """Escalate if memory holds an antibody for `signal`, from any vendor.

    Only runs when a signal is present, so ordinary invoices cost no extra recall.
    """
    try:
        hits = memory.recall(
            query=f"Has a confirmed fraud shown this signal before: {signal.evidence}?",
            tags=[ANTIBODY_TAG, signal_tag(signal.kind)],
            as_of=end_of_day(on),
        )
    except Exception as err:  # cannot rule out a known fraud: ask a human
        log.warning("antibody recall failed, escalating: %s", err)
        return Decision(Outcome.ESCALATED, None, 0.0, ["Memory is unavailable"], ["MEMORY_DOWN"])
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


def heal_and_learn(memory: MemoryStore, case: CaseFile, *, by: str, on: date) -> list[Antibody]:
    """Quarantine the approvals behind a confirmed fraud and store its antibodies.

    Quarantined approvals keep their `document_id`, so the store replaces them and they stop
    counting as precedents. Everything is one write: all of it is stored, or none.
    """
    writes: dict[str, dict] = {}
    for exc_case in case.exceptions:
        for record in _tainted(case, exc_case, on):
            writes[record.document_id] = _quarantined(record, by=by, on=on)
    antibodies = [
        Antibody(
            kind=signal.kind,
            evidence=signal.evidence,
            vendor_name=case.vendor.name,
            invoice_id=case.invoice.id,
            invoice_number=case.invoice.invoice_number,
            amount=case.invoice.total,
            learned_on=on,
            confirmed_by=by,
            was_approved=case.cleared,
        )
        for signal in case.all_signals()
    ]
    writes |= {a.document_id: _antibody_memory(a) for a in antibodies}
    memory.retain_many(list(writes.values()))
    return antibodies


def learn(memory: MemoryStore, antibodies: list[Antibody]) -> None:
    memory.retain_many([_antibody_memory(a) for a in antibodies])


def explain(memory: MemoryStore, antibody: Antibody) -> str:
    """Memory's own account of a theft. Shown to people; no decision depends on it."""
    return memory.reflect(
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


def _tainted(case: CaseFile, exc_case: ExceptionCase, on: date) -> list[ResolutionRecord]:
    """The approvals a fraud created or relied on."""
    # An invoice stopped by an alarm left no approval of its own, but the planted approvals
    # behind it are still in memory and must go too.
    approved = exc_case.final is Resolution.APPROVE
    tainted = [case.record_of(exc_case, on)] if approved else []
    kinds = {s.kind for s in exc_case.signals}
    if not kinds & {SignalKind.ONE_PERSON_TRUST, SignalKind.AMOUNT_LEAP}:
        return tainted
    # With a leap alone, only recent approvals are suspect; older ones may be honest.
    one_person = SignalKind.ONE_PERSON_TRUST in kinds
    return tainted + [
        p.record
        for p in exc_case.precedents
        if not p.stale
        and p.weight > MIN_WEIGHT
        and p.record.resolution is Resolution.APPROVE
        and (one_person or (on - p.record.decided_on).days <= BURST_DAYS)
    ]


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
