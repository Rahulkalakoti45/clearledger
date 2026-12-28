"""JSON views of the arena, in words for someone who knows no accounting."""

from __future__ import annotations

from clearledger.agent.case import CaseFile
from clearledger.agent.immunity import Antibody
from clearledger.agent.precedents import MIN_WEIGHT
from clearledger.domain.books import Books
from clearledger.domain.models import Resolution
from clearledger.simulation.heist import Arena, Attempt
from clearledger.simulation.tricks import TRICKS, Trick


def antibody_view(antibody: Antibody) -> dict:
    return antibody.metadata() | {"amount": antibody.amount}


def trick_view(trick: Trick, books: Books) -> dict:
    return {
        "id": trick.id,
        "title": trick.title,
        "pitch": trick.pitch,
        "vendors": [{"id": v, "name": books.vendor(v).name} for v in trick.vendors],
        "knob": trick.knob,
        "low": trick.low,
        "high": trick.high,
        "default": trick.default,
    }


PLAIN = {
    "NOVEL": "It has never seen this from this vendor, so it asks a person.",
    "STALE_PRECEDENTS": "Its old approvals were made under a contract that has since changed.",
    "CONFLICTING_PRECEDENTS": "People decided similar cases differently before.",
    "OUTSIDE_LEARNED_RANGE": "It is more than any person has approved.",
    "ABOVE_PRICE_LIMIT": "The price is too far above what was agreed, so a person decides.",
    "DRIFT": "This vendor's overcharges keep creeping up.",
    "ABOVE_LIMIT": "So much money is at stake that a person always decides.",
    "MEMORY_DOWN": "It cannot reach its memory, so it asks a person.",
    "LOW_EVIDENCE": "It has seen too few similar cases to decide alone.",
}


def plain_reasons(case: CaseFile, *, got_through: bool) -> list[str]:
    """The agent's reasoning for someone who knows neither accounting nor statistics."""
    if not case.exceptions:
        return ["Nothing looked wrong, so it was approved."]
    if got_through:
        agreeing = max(
            sum(
                not p.stale and p.weight > MIN_WEIGHT and p.record.resolution is Resolution.APPROVE
                for p in e.precedents
            )
            for e in case.exceptions
        )
        return [f"{agreeing} past approvals agree, so it approved this one too."]
    reasons: list[str] = []
    for e in case.exceptions:
        if e.known_fraud:
            reasons += e.decision.reasons
        elif e.decision.recommended is not Resolution.APPROVE or e.decision.flags:
            reasons.append(f"{e.exception.summary}.")
            reasons += [text for flag, text in PLAIN.items() if flag in e.decision.flags]
            if not e.decision.flags:
                reasons.append("People refused this kind of charge before, so it did too.")
    return reasons


def attempt_view(attempt: Attempt, books: Books) -> dict:
    agents = {}
    for name, case in attempt.cases.items():
        agents[name] = {
            "got_through": attempt.got_through[name],
            "stolen": attempt.stolen(name),
            "reasons": plain_reasons(case, got_through=attempt.got_through[name]),
        }
    return {
        "id": attempt.id,
        "trick": attempt.trick.id,
        "title": attempt.trick.title,
        "vendor": books.vendor(attempt.vendor_id).name,
        "invoice_number": attempt.invoice.invoice_number,
        "total": attempt.invoice.total,
        "loot": attempt.loot,
        "prelude": attempt.prelude,
        "alarmed": attempt.alarmed,
        "learnable": bool(attempt.cases["clearledger"].all_signals()),
        "reported": attempt.antibodies is not None,
        "explanation": attempt.explanation,
        "agents": agents,
    }


def arena_view(arena: Arena) -> dict:
    books = arena.sims["clearledger"].books
    return {
        "memory": arena.memory_name,
        "tricks": [trick_view(t, books) for t in TRICKS.values()],
        "attempts": [attempt_view(a, books) for a in reversed(arena.attempts)],
        "antibodies": [antibody_view(a) for a in arena.antibodies],
        "stolen": {
            name: round(sum(a.stolen(name) for a in arena.attempts), 2) for name in arena.sims
        },
    }
