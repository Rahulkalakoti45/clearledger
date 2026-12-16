"""FastAPI app: the AP clerk's workbench, backed by the agent and Hindsight.

Run: `clearledger serve` (or `uvicorn clearledger.api.app:app`).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from clearledger.agent.dossier import build_dossier
from clearledger.agent.service import CaseStatus
from clearledger.api.views import case_detail, case_summary
from clearledger.config import Settings, build_memory
from clearledger.data.documents import overcharged_copy, render_invoice_text
from clearledger.data.generator import World, generate_world
from clearledger.data.pdf import pdf_to_text, text_to_pdf
from clearledger.domain.models import Invoice, Resolution
from clearledger.integrations.band import BandBridge, BandClient
from clearledger.llm.extract import (
    ExtractionError,
    GroqExtractor,
    draft_to_invoice,
    extract_invoice,
)
from clearledger.simulation.session import IntakeError, Simulation

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
WEB_DIR = ROOT / "web"
EVAL_RESULTS = ROOT / "eval" / "results" / "results.json"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024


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
        self.band: BandBridge | None = None
        if settings.band_api_key:
            self.band = BandBridge(
                BandClient(settings.band_api_key, settings.band_url), apply=self._apply_from_band
            )
            threading.Thread(target=self._start_band, daemon=True).start()

    def _start_band(self) -> None:
        self.band.connect(self.settings.band_chat_id, self.settings.band_human_id)
        if self.band.ready:
            self.band.start()

    def _apply_from_band(
        self, invoice_id: str, exception_type: str, resolution: Resolution, by: str, note: str
    ) -> None:
        with self.lock:
            self.sim.human_resolve(invoice_id, exception_type, resolution, by, note)

    def escalate(self, case) -> None:
        """Send a case that needs a human to Band (in the background)."""
        if self.band and case.status is CaseStatus.NEEDS_REVIEW:
            self.band.later(self.band.escalate, case)

    def _new_sim(self, backend: str) -> Simulation:
        memory = build_memory(self.settings, backend)
        memory.reset()
        return Simulation(
            self.world, memory, fetch_beliefs=memory.name == "hindsight", reader=self._read_document
        )

    def reset(self, backend: str | None) -> None:
        self.sim = self._new_sim(backend or self.sim.memory.name)
        if self.band:
            self.band.later(self.band.restarted)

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
        "default_memory": wb.settings.memory_backend,
        "llm": wb.settings.groq_model if wb.extractor else None,
        "band": wb.band.snapshot() if wb.band else None,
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
            if not req.autopilot:
                wb.escalate(case)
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
    if wb.band:
        wb.band.later(wb.band.closed_elsewhere, invoice_id, req.exception_type, req.clerk)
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


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "favicon.ico", media_type="image/x-icon")


@app.get("/apple-touch-icon.png", include_in_schema=False)
def apple_touch_icon() -> FileResponse:
    """iOS and Safari ask for this path directly, without reading the page's <link>."""
    return FileResponse(WEB_DIR / "apple-touch-icon.png", media_type="image/png")


@app.get("/api/health")
def health() -> dict:
    """Liveness for the hosting platform; does not touch memory or the LLM."""
    return {"ok": True}


@app.get("/api/samples")
def samples() -> list[dict]:
    """Invoices still in the mailroom, downloadable as PDFs to try the upload flow."""
    wb = bench()
    out = []
    for inv in wb.sim.upcoming(limit=8):
        expected = [k.split(":")[-1] for k in wb.world.truth if k.startswith(inv.id + ":")]
        out.append(
            {
                "invoice_id": inv.id,
                "invoice_number": inv.invoice_number,
                "vendor": wb.sim.books.vendor(inv.vendor_id).name,
                "date": inv.invoice_date.isoformat(),
                "total": inv.total,
                "hint": ", ".join(expected) or "clean",
            }
        )
    return out


@app.get("/api/samples/{invoice_id}.pdf")
def sample_pdf(invoice_id: str, overcharge: bool = False) -> Response:
    """A queued invoice as a PDF; `overcharge=true` raises every rate by 3% (demo aid)."""
    wb = bench()
    inv = next((i for i in wb.world.invoices if i.id == invoice_id), None)
    if inv is None:
        raise HTTPException(404, "unknown sample")
    if overcharge:
        inv = overcharged_copy(inv)
    pdf = text_to_pdf(render_invoice_text(inv, wb.sim.books.vendor(inv.vendor_id)))
    name = inv.invoice_number.replace("/", "-") + ("-plus3pct" if overcharge else "")
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
    )


@app.post("/api/invoices/upload")
async def upload_invoice(request: Request) -> dict:
    """Upload a PDF or text invoice: read (LLM or parser) -> match -> recall -> decide."""
    body = await request.body()
    if not body:
        raise HTTPException(400, "empty upload")
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "invoice files are limited to 5 MB")
    wb = bench()
    try:
        text = pdf_to_text(body) if body[:5] == b"%PDF-" else body.decode("utf-8")
    except Exception as err:  # noqa: BLE001
        raise HTTPException(422, f"could not read the file: {err}") from err
    if not text.strip():
        raise HTTPException(422, "no text found; a scanned image needs OCR - send to manual entry")
    with wb.lock:
        try:
            draft, method = extract_invoice(text, wb.extractor)
            invoice = draft_to_invoice(draft, wb.sim.books, invoice_id="upload")
            case = wb.sim.ingest(invoice, read_by=method)
        except (ExtractionError, IntakeError) as err:
            raise HTTPException(422, f"needs manual entry: {err}") from err
    wb.escalate(case)
    return case_detail(case, wb.sim.books) | {"extracted_text": text[:4000]}


@app.get("/api/vendors/{vendor_id}/dossier")
def vendor_dossier(vendor_id: str) -> dict:
    wb = bench()
    if vendor_id not in wb.sim.books.vendors:
        raise HTTPException(404, "unknown vendor")
    as_of = max((c.invoice.invoice_date for c in wb.sim.cases), default=wb.world.start)
    try:
        return build_dossier(wb.sim.memory, wb.sim.books, vendor_id, as_of)
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"memory unavailable: {err}") from err


@app.get("/api/vendors/{vendor_id}/playbook")
def vendor_playbook(vendor_id: str) -> dict:
    wb = bench()
    if vendor_id not in wb.sim.books.vendors:
        raise HTTPException(404, "unknown vendor")
    vendor = wb.sim.books.vendor(vendor_id)
    try:
        return {"text": wb.sim.memory.playbook(vendor_id=vendor_id, vendor_name=vendor.name).text}
    except Exception as err:  # noqa: BLE001
        raise HTTPException(502, f"memory unavailable: {err}") from err


@app.get("/")
def landing() -> FileResponse:
    return FileResponse(WEB_DIR / "landing.html")


@app.get("/app")
def workbench() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
