"""Routes for the workbench: step through invoices, decide cases, ask the memory."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from clearledger.agent.case import AGENT_NAME, CaseStatus
from clearledger.agent.dossier import build_dossier
from clearledger.api.auth import Person, admins_only
from clearledger.api.errors import memory_unavailable
from clearledger.api.schemas import (
    AskRequest,
    FraudReport,
    ResetRequest,
    ResolveRequest,
    StepRequest,
)
from clearledger.api.security import costly, steps
from clearledger.api.views import case_detail, case_summary
from clearledger.api.workbench import Bench
from clearledger.domain.errors import ForbiddenDecision

router = APIRouter()


@router.get("/api/state")
def state(wb: Bench) -> dict:
    cases = wb.sim.cases
    exceptions = [e for c in cases for e in c.exceptions]
    auto = sum(1 for c in cases for e in c.exceptions if e.resolved_by == AGENT_NAME)
    recent = [e for c in cases[-40:] for e in c.exceptions]
    recent_auto = sum(1 for e in recent if e.resolved_by == AGENT_NAME)
    return {
        "memory": wb.sim.memory.name,
        "default_memory": wb.settings.memory_backend,
        "llm": wb.settings.groq_model if wb.extractor else None,
        "band": wb.band.snapshot() if wb.band else None,
        "today": cases[-1].invoice.invoice_date.isoformat() if cases else None,
        "company": wb.own,
        "own_data": wb.settings.own_data,
        "start": wb.world.start.isoformat(),
        "processed": wb.sim.cursor,
        "total": len(wb.world.invoices),
        "exceptions": len(exceptions),
        "auto_resolved": auto,
        "needs_review": sum(1 for c in cases if c.status is CaseStatus.NEEDS_REVIEW),
        "automation_rate": auto / len(exceptions) if exceptions else 0.0,
        "recent_automation_rate": recent_auto / len(recent) if recent else 0.0,
        "cases": [case_summary(c) for c in reversed(cases)],
        "vendors": [v.model_dump() for v in wb.world.vendors],
    }


@router.post("/api/step", dependencies=[Depends(steps)])
def step(wb: Bench, req: StepRequest, person: Person) -> dict:
    if req.autopilot and person:
        # It answers in the names of made-up clerks, which is fine only in the demo.
        raise HTTPException(403, "Skipping ahead is only for the demo without sign-in.")
    with wb.lock:
        processed = []
        for _ in range(req.count):
            case = wb.sim.step(autopilot=req.autopilot)
            if case is None:
                break
            processed.append(case_summary(case))
            if not req.autopilot:
                wb.escalate(case)
            if not req.autopilot and case.status is CaseStatus.NEEDS_REVIEW and req.count > 1:
                break  # stop at the first case that needs the human
    return {"processed": processed}


@router.get("/api/cases/{invoice_id}")
def get_case(wb: Bench, invoice_id: str) -> dict:
    try:
        return case_detail(wb.sim.case(invoice_id), wb.sim.books)
    except KeyError as err:
        raise HTTPException(404, f"unknown invoice {invoice_id}") from err


@router.post("/api/cases/{invoice_id}/resolve", dependencies=[Depends(steps)])
def resolve(wb: Bench, invoice_id: str, req: ResolveRequest, person: Person) -> dict:
    clerk = person.name if person else req.clerk
    with wb.lock:
        try:
            case = wb.sim.human_resolve(
                invoice_id, req.exception_type, req.resolution, clerk, req.note
            )
        except KeyError as err:
            raise HTTPException(404, "unknown invoice or exception") from err
        except ForbiddenDecision as err:
            raise HTTPException(409, str(err)) from err
        except Exception as err:
            raise memory_unavailable(err) from err
    if wb.band:
        wb.band.later(wb.band.closed_elsewhere, invoice_id, req.exception_type, clerk)
    return case_detail(case, wb.sim.books)


@router.post("/api/cases/{invoice_id}/report-fraud", dependencies=[Depends(steps)])
def report_fraud(wb: Bench, invoice_id: str, req: FraudReport, person: Person) -> dict:
    """A cleared invoice turned out to be fraud: heal the memory and learn an antibody."""
    with wb.lock:
        try:
            case = wb.sim.case(invoice_id)
        except KeyError as err:
            raise HTTPException(404, f"unknown invoice {invoice_id}") from err
        if not case.cleared:
            raise HTTPException(409, "only an invoice cleared for payment can be reported")
        try:
            wb.sim.report_fraud(invoice_id, person.name if person else req.clerk)
        except Exception as err:
            raise memory_unavailable(err) from err
        return case_detail(case, wb.sim.books)


@router.post("/api/ask", dependencies=[Depends(costly)])
def ask(wb: Bench, req: AskRequest) -> dict:
    if req.vendor_id and req.vendor_id not in wb.sim.books.vendors:
        raise HTTPException(404, "unknown vendor")
    try:
        return {"answer": wb.sim.agent.ask(req.question, req.vendor_id)}
    except Exception as err:
        raise memory_unavailable(err) from err


@router.post("/api/reset", dependencies=[admins_only, Depends(costly)])
def reset(wb: Bench, req: ResetRequest) -> dict:
    with wb.lock:
        try:
            wb.reset(req.memory)
        except Exception as err:
            raise memory_unavailable(err) from err
    return {"memory": wb.sim.memory.name}


@router.get("/api/vendors/{vendor_id}/dossier", dependencies=[Depends(steps)])
def vendor_dossier(wb: Bench, vendor_id: str) -> dict:
    if vendor_id not in wb.sim.books.vendors:
        raise HTTPException(404, "unknown vendor")
    try:
        return build_dossier(wb.sim.memory, wb.sim.books, vendor_id, wb.sim.today)
    except Exception as err:
        raise memory_unavailable(err) from err


@router.get("/api/vendors/{vendor_id}/playbook", dependencies=[Depends(costly)])
def vendor_playbook(wb: Bench, vendor_id: str) -> dict:
    if vendor_id not in wb.sim.books.vendors:
        raise HTTPException(404, "unknown vendor")
    vendor = wb.sim.books.vendor(vendor_id)
    try:
        return {"text": wb.sim.memory.playbook(vendor_id=vendor_id, vendor_name=vendor.name).text}
    except Exception as err:
        raise memory_unavailable(err) from err
