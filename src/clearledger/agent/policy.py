"""Guardrails: when is the agent allowed to resolve an exception on its own?

Autonomy is earned per vendor and per exception type, from evidence in memory. Anything
uncertain, novel, expensive, contradictory or drifting goes to a human, with the agent's
suggestion attached. Payments are never released by the agent; an auto-resolved exception
only clears the invoice for the normal payment-release approval.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum

from clearledger.agent.precedents import PrecedentAnalysis
from clearledger.domain.models import ApException, ExceptionType, Resolution


class Outcome(StrEnum):
    AUTO_RESOLVED = "AUTO_RESOLVED"
    ESCALATED = "ESCALATED"


@dataclass(frozen=True)
class PolicyConfig:
    min_evidence: float = 2.0  # sum of precedent weights needed before acting alone
    min_agreement: float = 0.85  # share of weight behind the leading resolution
    max_amount_at_risk: float = 25_000.0  # rupees; above this a human always decides
    range_tolerance_pct: float = 0.35  # how far past the approved range is still "seen before"
    max_price_rise_pct: float = 2.0  # above the agreed price of any item, a human always decides
    detect_drift: bool = True  # ablation switch


@dataclass
class Decision:
    outcome: Outcome
    recommended: Resolution | None
    confidence: float
    reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)


def decide(exception: ApException, analysis: PrecedentAnalysis, config: PolicyConfig) -> Decision:
    if exception.type is ExceptionType.DUPLICATE:
        return Decision(
            outcome=Outcome.AUTO_RESOLVED,
            recommended=Resolution.BLOCK,
            confidence=1.0,
            reasons=["Hard rule: an invoice number already received is never paid twice."],
        )

    leading, share = analysis.leading
    evidence = analysis.total_weight
    confidence = round(share * min(1.0, evidence / config.min_evidence), 3)
    reasons: list[str] = []
    flags: list[str] = []

    stale = [p for p in analysis.precedents if p.stale]
    if stale:
        flags.append("STALE_PRECEDENTS")
        reasons.append(
            f"Ignored {len(stale)} past decision(s) made under an older contract: "
            + stale[0].stale_reason
            + "."
        )

    if leading is None:
        reasons.append("No past decision covers this problem at this vendor.")
        return Decision(Outcome.ESCALATED, None, 0.0, reasons, flags + ["NOVEL"])

    reasons.append(_what_the_past_says(analysis, leading))
    escalate = False

    if evidence < config.min_evidence:
        reasons.append("That is too little recent experience to decide alone.")
        flags.append("LOW_EVIDENCE")
        escalate = True
    if share < config.min_agreement:
        reasons.append("Past decisions on similar cases disagree.")
        flags.append("CONFLICTING_PRECEDENTS")
        escalate = True
    if leading is Resolution.APPROVE:
        for flag, reason in _against_approving(exception, analysis, config):
            flags.append(flag)
            reasons.append(reason)
            escalate = True
    if exception.amount_at_risk > config.max_amount_at_risk:
        reasons.append(
            f"Rs {exception.amount_at_risk:,.0f} at risk exceeds the "
            f"Rs {config.max_amount_at_risk:,.0f} autonomy limit."
        )
        flags.append("ABOVE_LIMIT")
        escalate = True

    outcome = Outcome.ESCALATED if escalate else Outcome.AUTO_RESOLVED
    return Decision(outcome, leading, confidence, reasons, flags)


def _what_the_past_says(analysis: PrecedentAnalysis, leading: Resolution) -> str:
    counted = analysis.counted
    agreeing = sum(p.record.resolution is leading for p in counted)
    if not counted:
        return "Past decisions are too old or too different to rely on."
    if len(counted) == 1:
        return f"One similar past decision says {leading.value.lower()}."
    return f"{agreeing} of {len(counted)} similar past decisions say {leading.value.lower()}."


def _against_approving(
    exception: ApException, analysis: PrecedentAnalysis, config: PolicyConfig
) -> Iterator[tuple[str, str]]:
    """Why this charge may not be approved alone, although similar ones were approved."""
    highest = analysis.most_approved_by_a_person
    if exception.variance_pct > highest + config.range_tolerance_pct:
        yield (
            "OUTSIDE_LEARNED_RANGE",
            f"Variance {exception.variance_pct:.2f}% is above anything a person approved "
            f"before (max {highest:.2f}%).",
        )
    rise = _price_rise(exception)
    if rise > config.max_price_rise_pct:
        yield (
            "ABOVE_PRICE_LIMIT",
            f"An item costs {rise:.2f}% more than agreed. Above "
            f"{config.max_price_rise_pct:g}% a person always decides.",
        )
    if config.detect_drift and _is_drifting(analysis, exception):
        yield "DRIFT", "Approved variances for this vendor keep rising: possible price creep."


def _price_rise(exception: ApException) -> float:
    """How far the worst item is above its agreed price; on a big bill the average hides it."""
    if exception.type is not ExceptionType.PRICE_VARIANCE:
        return 0.0
    return float(exception.details.get("worst_pct", exception.variance_pct))


def _is_drifting(analysis: PrecedentAnalysis, exception: ApException) -> bool:
    trend = analysis.approved_variance_trend()[-3:] + [exception.variance_pct]
    if len(trend) < 4 or exception.type is not ExceptionType.PRICE_VARIANCE:
        return False
    rising = all(b > a for a, b in zip(trend, trend[1:], strict=False))
    return rising and trend[-1] - trend[0] >= 1.0  # ignore jitter inside a narrow band
