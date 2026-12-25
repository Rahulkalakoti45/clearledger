"""JSON views of agent objects for the web UI."""

from __future__ import annotations

from clearledger.agent.immunity import MIN_WEIGHT, Antibody
from clearledger.agent.service import CaseFile, ExceptionCase
from clearledger.data.documents import render_invoice_text
from clearledger.domain.books import Books
from clearledger.domain.models import Resolution
from clearledger.simulation.heist import TRICKS, Arena, Attempt, Trick


def case_summary(case: CaseFile) -> dict:
    return {
        "invoice_id": case.invoice.id,
        "invoice_number": case.invoice.invoice_number,
        "date": case.invoice.invoice_date.isoformat(),
        "vendor_id": case.vendor.id,
        "vendor": case.vendor.name,
        "total": case.invoice.total,
        "status": case.status.value,
        "exceptions": [e.exception.type.value for e in case.exceptions],
        "flags": sorted({f for e in case.exceptions for f in e.decision.flags}),
        "resolved_by": sorted({e.resolved_by for e in case.exceptions if e.resolved_by}),
    }


def exception_view(exc_case: ExceptionCase) -> dict:
    exc, decision = exc_case.exception, exc_case.decision
    return {
        "type": exc.type.value,
        "summary": exc.summary,
        "variance_pct": exc.variance_pct,
        "amount_at_risk": exc.amount_at_risk,
        "decision": {
            "outcome": decision.outcome.value,
            "recommended": decision.recommended.value if decision.recommended else None,
            "confidence": decision.confidence,
            "reasons": decision.reasons,
            "flags": decision.flags,
        },
        "precedents": [
            {
                "memory_id": p.memory_id,
                "invoice_number": p.record.invoice_number,
                "decided_on": p.record.decided_on.isoformat(),
                "decided_by": p.record.decided_by,
                "resolution": p.record.resolution.value,
                "variance_pct": p.record.variance_pct,
                "note": p.record.note,
                "contract_version": p.record.contract_version,
                "weight": round(p.weight, 3),
                "stale": p.stale,
                "stale_reason": p.stale_reason,
            }
            for p in exc_case.precedents[:40]
        ],
        "beliefs": exc_case.beliefs,
        "final": exc_case.final.value if exc_case.final else None,
        "resolved_by": exc_case.resolved_by,
        "note": exc_case.note,
        "memory_error": exc_case.memory_error,
        "known_fraud": exc_case.known_fraud,
    }


def case_detail(case: CaseFile, books: Books) -> dict:
    inv = case.invoice
    po = books.purchase_orders.get(inv.po_number)
    lines = []
    for li in inv.lines:
        po_line = next((p for p in (po.lines if po else []) if p.sku == li.sku), None)
        lines.append(
            {
                "sku": li.sku,
                "description": li.description,
                "hsn": li.hsn,
                "qty": li.qty,
                "received": books.received_qty(inv.po_number, li.sku, inv.invoice_date),
                "unit_price": li.unit_price,
                "po_price": po_line.unit_price if po_line else None,
                "gst_rate": li.gst_rate,
                "amount": li.amount,
            }
        )
    return case_summary(case) | {
        "gstin": inv.vendor_gstin,
        "po_number": inv.po_number,
        "contract_version": case.contract_version,
        "subtotal": inv.subtotal,
        "freight": inv.freight,
        "tax": inv.tax,
        "lines": lines,
        "read_by": case.read_by,
        "cleared": case.cleared,
        "fraud_reported_by": case.fraud_reported_by,
        "document_text": render_invoice_text(inv, case.vendor),
        "exception_cases": [exception_view(e) for e in case.exceptions],
    }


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
    "OUTSIDE_LEARNED_RANGE": "It is more than anyone has ever approved.",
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
