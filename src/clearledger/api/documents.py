"""Routes for real documents: sample PDFs to download, and invoices to upload."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from clearledger.api.security import costly
from clearledger.api.views import case_detail
from clearledger.api.workbench import Bench, Workbench
from clearledger.data.documents import overcharged_copy, render_invoice_text
from clearledger.data.pdf import pdf_to_text, text_to_pdf
from clearledger.llm.extract import ExtractionError, draft_to_invoice, extract_invoice
from clearledger.simulation.session import IntakeError

log = logging.getLogger(__name__)
router = APIRouter()
MAX_INVOICE_CHARS = 60_000


@router.get("/api/samples")
def samples(wb: Bench) -> list[dict]:
    """Invoices still in the mailroom, downloadable as PDFs to try the upload flow."""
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


@router.get("/api/samples/{invoice_id}.pdf")
def sample_pdf(wb: Bench, invoice_id: str, overcharge: bool = False) -> Response:
    """A queued invoice as a PDF; `overcharge=true` raises every rate by 3% (demo aid)."""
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


@router.post("/api/invoices/upload", dependencies=[Depends(costly)])
async def upload_invoice(wb: Bench, request: Request) -> dict:
    """Upload a PDF or text invoice: read (LLM or parser) -> match -> recall -> decide."""
    body = await request.body()
    # Reading can take a minute with the LLM; off the event loop, other visitors are served.
    return await run_in_threadpool(_process_upload, wb, body)


def _process_upload(wb: Workbench, body: bytes) -> dict:
    text = _read_text(body)
    try:
        draft, method = extract_invoice(text, wb.extractor)
        with wb.lock:
            invoice = draft_to_invoice(draft, wb.sim.books, invoice_id="upload")
            case = wb.sim.ingest(invoice, read_by=method)
    except (ExtractionError, IntakeError) as err:
        raise HTTPException(422, f"needs manual entry: {err}") from err
    wb.escalate(case)
    return case_detail(case, wb.sim.books) | {"extracted_text": text[:4000]}


def _read_text(body: bytes) -> str:
    if not body:
        raise HTTPException(400, "empty upload")
    try:
        text = pdf_to_text(body) if body[:5] == b"%PDF-" else body.decode("utf-8")
    except Exception as err:  # pypdf raises many types on damaged files
        log.info("unreadable upload: %s", err)
        raise HTTPException(422, "could not read this file; send it to manual entry") from err
    if not text.strip():
        raise HTTPException(422, "no text found; a scanned image needs OCR - send to manual entry")
    if len(text) > MAX_INVOICE_CHARS:
        raise HTTPException(422, "too much text for an invoice; send it to manual entry")
    return text
