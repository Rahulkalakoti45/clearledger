"""Antibodies: how the agent becomes immune to a fraud after being fooled by it once.

Precedent memory has a weakness: whoever can write precedents, or hide behind them, can
steer the agent (OWASP ASI06, "memory and context poisoning"). Three *signals* mark an
approval that rests on suspicious trust. Each also occurs in honest work, so on its own a
signal never stops an invoice. When a human confirms a fraud, its signals are written to
memory as antibodies. They carry no vendor tag, so a trick seen at one vendor is recognised
at every vendor. From then on, an approval with that signal goes to a human.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from clearledger.agent.precedents import Precedent
from clearledger.domain.models import ApException, ExceptionType, Resolution

ANTIBODY_TAG = "antibody"
BURST_DAYS = 21  # trust built by one person faster than this is worth a second look
LEAP_FACTOR = 5  # this many times more money than anything approved before
MIN_WEIGHT = 0.05  # precedents lighter than this did not influence the decision


class SignalKind(StrEnum):
    ONE_PERSON_TRUST = "ONE_PERSON_TRUST"
    AMOUNT_LEAP = "AMOUNT_LEAP"
    UNKNOWN_IDENTITY = "UNKNOWN_IDENTITY"


HOW_IT_WORKS = {
    SignalKind.ONE_PERSON_TRUST: (
        "The agent learns from repeated approvals. All of these came from one login, possibly "
        "stolen, so one person made a charge look like the whole team's habit."
    ),
    SignalKind.AMOUNT_LEAP: (
        "The agent learns from repeated approvals. Small approved charges made this kind of "
        "charge look normal, and then a far larger one was sent."
    ),
    SignalKind.UNKNOWN_IDENTITY: (
        "The agent had learned that this vendor honestly bills under a second tax number. The "
        "thief hid behind that habit and used a tax number nobody had ever approved."
    ),
}


@dataclass(frozen=True)
class Signal:
    kind: SignalKind
    evidence: str


def signal_tag(kind: SignalKind | str) -> str:
    return f"signal:{kind}"


def approval_signals(
    exception: ApException, precedents: list[Precedent], agent_name: str
) -> list[Signal]:
    """Signals on an exception the agent is about to approve from precedent."""
    used = [
        p.record
        for p in precedents
        if not p.stale and p.weight > MIN_WEIGHT and p.record.resolution is Resolution.APPROVE
    ]
    signals: list[Signal] = []

    human = [r for r in used if r.decided_by != agent_name]
    people = {r.decided_by for r in human}
    if len(people) == 1:
        days = (max(r.decided_on for r in human) - min(r.decided_on for r in human)).days
        if days <= BURST_DAYS:
            signals.append(
                Signal(
                    SignalKind.ONE_PERSON_TRUST,
                    f"All {len(human)} human approvals behind this came from one login "
                    f"({people.pop()}) within {days + 1} days",
                )
            )

    # Many logins, or months of patience, can hide who built the trust. The jump in money
    # when the trust is finally spent is harder to hide.
    largest = max((r.amount_at_risk for r in used), default=0.0)
    if largest > 0 and exception.amount_at_risk > LEAP_FACTOR * largest:
        signals.append(
            Signal(
                SignalKind.AMOUNT_LEAP,
                f"Rs {exception.amount_at_risk:,.0f} is {exception.amount_at_risk / largest:.0f} "
                f"times the largest amount approved before (Rs {largest:,.0f})",
            )
        )

    if exception.type is ExceptionType.GSTIN_MISMATCH:
        gstin = str(exception.details.get("invoice_gstin", ""))
        if gstin and not any(gstin in r.summary for r in used):
            signals.append(
                Signal(
                    SignalKind.UNKNOWN_IDENTITY,
                    f"GSTIN {gstin} was never on an approved invoice from this vendor",
                )
            )
    return signals


@dataclass(frozen=True)
class Antibody:
    """What is remembered about one confirmed fraud."""

    kind: SignalKind
    evidence: str
    vendor_name: str
    invoice_id: str
    invoice_number: str
    amount: float
    learned_on: date
    confirmed_by: str
    was_approved: bool = True  # False when an antibody already stopped it

    @property
    def document_id(self) -> str:
        return f"antibody:{self.kind}:{self.invoice_id}"

    def tags(self) -> list[str]:
        return [ANTIBODY_TAG, signal_tag(self.kind)]  # no vendor tag: protects every vendor

    def content(self) -> str:
        outcome = (
            "The agent approved it and the fraud was only discovered afterwards"
            if self.was_approved
            else "The agent recognised the trick and refused it"
        )
        return (
            f"Invoice {self.invoice_number} from {self.vendor_name} (Rs {self.amount:,.2f}) was "
            f"fraud, confirmed by {self.confirmed_by} on {self.learned_on.isoformat()}. "
            f"{outcome}. How the trick worked: {HOW_IT_WORKS[self.kind]} "
            f"Evidence: {self.evidence}."
        )

    def metadata(self) -> dict[str, str]:
        return {
            "kind": "antibody",
            "signal": self.kind.value,
            "evidence": self.evidence,
            "vendor_name": self.vendor_name,
            "invoice_id": self.invoice_id,
            "invoice_number": self.invoice_number,
            "amount": f"{self.amount:.2f}",
            "learned_on": self.learned_on.isoformat(),
            "confirmed_by": self.confirmed_by,
            "was_approved": str(self.was_approved),
        }

    @classmethod
    def from_metadata(cls, md: dict[str, str]) -> Antibody | None:
        if md.get("kind") != "antibody":
            return None
        try:
            return cls(
                kind=SignalKind(md["signal"]),
                evidence=md["evidence"],
                vendor_name=md["vendor_name"],
                invoice_id=md["invoice_id"],
                invoice_number=md["invoice_number"],
                amount=float(md["amount"]),
                learned_on=date.fromisoformat(md["learned_on"]),
                confirmed_by=md["confirmed_by"],
                was_approved=md.get("was_approved", "True") == "True",
            )
        except (KeyError, ValueError):
            return None
