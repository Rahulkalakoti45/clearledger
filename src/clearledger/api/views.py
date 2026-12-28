"""JSON views of agent objects for the web UI."""

from __future__ import annotations

from clearledger.agent.case import CaseFile, ExceptionCase
from clearledger.agent.compare import copying_the_past, without_memory
from clearledger.agent.policy import Decision
from clearledger.data.documents import render_invoice_text
from clearledger.domain.books import Books
from clearledger.domain.models import ExceptionType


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


def compare_view(case: CaseFile, exc_case: ExceptionCase) -> dict | None:
    """What two other AIs would have done. None when memory played no part in the decision."""
    by_rule = exc_case.exception.type is ExceptionType.DUPLICATE
    if by_rule or "MEMORY_DOWN" in exc_case.decision.flags:
        return None

    def brief(decision: Decision) -> dict:
        recommended = decision.recommended.value if decision.recommended else None
        return {"outcome": decision.outcome.value, "recommended": recommended}

    today, version = case.invoice.invoice_date, case.contract_version
    return {
        "off": brief(without_memory(exc_case, today, version)),
        "copy": brief(copying_the_past(exc_case, today, version)),
    }


def exception_view(case: CaseFile, exc_case: ExceptionCase) -> dict:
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
                "by_agent": p.record.by_agent,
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
        "history": [
            {"resolution": h.resolution.value, "by": h.by, "note": h.note, "at": h.at.isoformat()}
            for h in exc_case.history
        ],
        "known_fraud": exc_case.known_fraud,
        "compare": compare_view(case, exc_case),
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
        "exception_cases": [exception_view(case, e) for e in case.exceptions],
    }
