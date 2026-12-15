"""FastAPI app: the AP clerk's workbench, backed by the agent and Hindsight.

Run: `clearledger serve` (or `uvicorn clearledger.api.app:app`).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from clearledger.agent.service import CaseStatus
from clearledger.api.views import case_detail, case_summary
from clearledger.config import Settings, build_memory
from clearledger.data.documents import render_invoice_text
from clearledger.data.generator import World, generate_world
from clearledger.domain.models import Invoice, Resolution
from clearledger.llm.extract import (
    ExtractionError,
    GroqExtractor,
    draft_to_invoice,
    extract_invoice,
)
from clearledger.simulation.session import Simulation

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
WEB_DIR = ROOT / "web"
EVAL_RESULTS = ROOT / "eval" / "results" / "results.json"


class StepRequest(BaseModel):
    count: int = Field(1, ge=1, le=500)
    autopilot: bool = False


class ResolveRequest(BaseModel):
    exception_type: str
    resolution: Resolution
    clerk: str = "Priya Sharma"
    note: str = Field(min_length=3, max_length=500)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    vendor_id: str | None = None


class ResetRequest(BaseModel):
    memory: str | None = None  # hindsight | local | none


class Workbench:
    """All mutable demo state, behind one lock (the demo is single-user)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.lock = threading.Lock()
        self.world: World = generate_world(settings.seed)
        self.extractor = (
            GroqExtractor(settings.groq_api_key, settings.groq_model, settings.groq_base_url)
            if settings.groq_api_key
            else None
        )
        self.sim = self._new_sim(settings.memory_backend)

    def _new_sim(self, backend: str) -> Simulation:
        memory = build_memory(self.settings, backend)
        memory.reset()
        return Simulation(
            self.world, memory, fetch_beliefs=memory.name == "hindsight", reader=self._read_document
        )

    def reset(self, backend: str | None) -> None:
        self.sim = self._new_sim(backend or self.sim.memory.name)

    def _read_document(self, invoice: Invoice) -> tuple[Invoice, str]:
        """Render the invoice to text and read it back, as if it came from a PDF."""
        text = render_invoice_text(invoice, self.sim.books.vendor(invoice.vendor_id))
        try:
            draft, method = extract_invoice(text, self.extractor)
            return draft_to_invoice(draft, self.sim.books, invoice.id), method
        except ExtractionError as err:
            log.warning("could not read %s, using structured data: %s", invoice.id, err)
            return invoice, "structured"


settings = Settings.from_env()
app = FastAPI(title="ClearLedger", version="0.1.0")
_bench: Workbench | None = None


def bench() -> Workbench:
    global _bench
    if _bench is None:
        _bench = Workbench(settings)
    return _bench


@app.get("/api/state")
def state() -> dict:
    wb = bench()
    cases = wb.sim.cases
    exceptions = [e for c in cases for e in c.exceptions]
    auto = sum(1 for c in cases for e in c.exceptions if e.resolved_by == "ClearLedger agent")
    recent = [e for c in cases[-40:] for e in c.exceptions]
    recent_auto = sum(1 for e in recent if e.resolved_by == "ClearLedger agent")
    return {
        "memory": wb.sim.memory.name,
        "llm": wb.settings.groq_model if wb.extractor else None,
        "today": cases[-1].invoice.invoice_date.isoformat() if cases else None,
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


@app.post("/api/step")
def step(req: StepRequest) -> dict:
    wb = bench()
    with wb.lock:
        processed = []
        for _ in range(req.count):
            case = wb.sim.step(autopilot=req.autopilot)
            if case is None:
                break
            processed.append(case_summary(case))
            if not req.autopilot and case.status is CaseStatus.NEEDS_REVIEW and req.count > 1:
                break  # stop at the first case that needs the human
    return {"processed": processed}


@app.get("/api/cases/{invoice_id}")
def get_case(invoice_id: str) -> dict:
    wb = bench()
    try:
        return case_detail(wb.sim.case(invoice_id), wb.sim.books)
    except KeyError as err:
        raise HTTPException(404, f"unknown invoice {invoice_id}") from err


@app.post("/api/cases/{invoice_id}/resolve")
def resolve(invoice_id: str, req: ResolveRequest) -> dict:
    wb = bench()
    with wb.lock:
        try:
            case = wb.sim.human_resolve(
                invoice_id, req.exception_type, req.resolution, req.clerk, req.note
            )
        except KeyError as err:
            raise HTTPException(404, str(err)) from err
    return case_detail(case, wb.sim.books)


@app.post("/api/ask")
def ask(req: AskRequest) -> dict:
    wb = bench()
    try:
        return {"answer": wb.sim.agent.ask(req.question, req.vendor_id)}
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"memory unavailable: {err}") from err


@app.post("/api/reset")
def reset(req: ResetRequest) -> dict:
    wb = bench()
    with wb.lock:
        try:
            wb.reset(req.memory)
        except Exception as err:  # noqa: BLE001
            raise HTTPException(502, f"could not start memory backend: {err}") from err
    return {"memory": wb.sim.memory.name}


@app.get("/api/eval")
def eval_results() -> list[dict]:
    if not EVAL_RESULTS.exists():
        return []
    return json.loads(EVAL_RESULTS.read_text())


@app.get("/")
def landing() -> FileResponse:
    return FileResponse(WEB_DIR / "landing.html")


@app.get("/app")
def workbench() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
