"""Routes for real documents: sample PDFs to download, and invoices to upload."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from clearledger.api.auth import Person
from clearledger.api.security import costly, steps
from clearledger.api.views import case_detail
from clearledger.api.workbench import Bench, Workbench
from clearledger.data import ocr, reader
from clearledger.data.documents import overcharged_copy, render_invoice_text
from clearledger.data.pdf import text_to_pdf
from clearledger.data.photo import photo_of
from clearledger.llm.draft import ExtractionError, InvoiceDraft, check_arithmetic, draft_to_invoice
from clearledger.llm.extract import extract_invoice
from clearledger.llm.scan import form_from, read_form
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


@router.get("/api/samples/{invoice_id}.pdf", dependencies=[Depends(steps)])
def sample_pdf(wb: Bench, invoice_id: str, overcharge: bool = False) -> Response:
    """A queued invoice as a PDF; `overcharge=true` raises every rate by 3% (demo aid)."""
    name, text = _sample(wb, invoice_id, overcharge)
    return _download(text_to_pdf(text), "application/pdf", f"{name}.pdf")


@router.get("/api/samples/{invoice_id}.jpg", dependencies=[Depends(steps)])
def sample_photo(wb: Bench, invoice_id: str) -> Response:
    """The same invoice as if someone had photographed it, slightly tilted and in shadow."""
    name, text = _sample(wb, invoice_id, overcharge=False)
    return _download(photo_of(text), "image/jpeg", f"{name}.jpg")


def _sample(wb: Workbench, invoice_id: str, overcharge: bool) -> tuple[str, str]:
    inv = next((i for i in wb.world.invoices if i.id == invoice_id), None)
    if inv is None:
        raise HTTPException(404, "unknown sample")
    if overcharge:
        inv = overcharged_copy(inv)
    name = inv.invoice_number.replace("/", "-") + ("-plus3pct" if overcharge else "")
    return name, render_invoice_text(inv, wb.sim.books.vendor(inv.vendor_id))


def _download(content: bytes, media_type: str, filename: str) -> Response:
    disposition = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content, media_type=media_type, headers=disposition)


@router.post("/api/invoices/upload", dependencies=[Depends(costly)])
async def upload_invoice(wb: Bench, request: Request) -> dict:
    """Text or PDF: read -> match -> recall -> decide. A picture is only read: it comes back
    as `reading`, and goes on to the agent once a person has confirmed it."""
    body = await request.body()
    # Reading can take a minute; off the event loop, other visitors are served.
    return await run_in_threadpool(_process_upload, wb, body)


def _process_upload(wb: Workbench, body: bytes) -> dict:
    if not body:
        raise HTTPException(400, "empty upload")
    try:
        content = reader.read(body) if _needs_reader(body) else body.decode("utf-8")
    except reader.ReaderBusy as err:
        raise HTTPException(503, str(err)) from err
    except ocr.ScanError as err:
        raise HTTPException(422, str(err)) from err
    except UnicodeDecodeError as err:
        raise HTTPException(422, "This file is not a PDF, a picture or text.") from err
    if isinstance(content, ocr.Scan):
        return _reading(wb, content)
    if len(content) > MAX_INVOICE_CHARS:
        raise HTTPException(422, "too much text for an invoice; send it to manual entry")
    try:
        draft, method = extract_invoice(content, wb.extractor)
    except ExtractionError as err:
        return _form_for_new_layout(wb, content, err)
    return _decide(wb, draft, method) | {"extracted_text": content[:4000]}


def _needs_reader(body: bytes) -> bool:
    return body[:5] == b"%PDF-" or ocr.is_image(body)


def _form_for_new_layout(wb: Workbench, text: str, err: ExtractionError) -> dict:
    """Clear text we cannot parse, but about one of our orders: let a person complete it."""
    form = read_form(ocr.Scan(text, dict.fromkeys(text.split(), 100.0)), wb.sim.books)
    if "po_number" in form["doubts"] and not wb.own:  # nothing ties it to us
        raise HTTPException(422, f"needs manual entry: {err}") from err
    return {"reading": form}


@router.post("/api/invoices/confirm", dependencies=[Depends(costly)])
def confirm_reading(wb: Bench, draft: InvoiceDraft, person: Person) -> dict:
    """What a person confirmed or typed after looking at the picture."""
    try:
        check_arithmetic(draft)
    except ValueError as err:
        raise HTTPException(422, "The lines, charges and GST do not add up to the total.") from err
    return _decide(wb, draft, f"a form checked by {person.name if person else 'a person'}")


def _decide(wb: Workbench, draft: InvoiceDraft, method: str) -> dict:
    try:
        with wb.lock:
            invoice = draft_to_invoice(draft, wb.sim.books, invoice_id="upload")
            case = wb.sim.ingest(invoice, read_by=method)
    except (ExtractionError, IntakeError) as err:
        raise HTTPException(422, f"needs manual entry: {err}") from err
    wb.escalate(case)
    return case_detail(case, wb.sim.books)


def _reading(wb: Workbench, scan: ocr.Scan) -> dict:
    if not scan.text.strip():
        raise ocr.ScanError("No text was found in this picture. Please try a clearer one.")
    if wb.extractor:
        try:
            return {"reading": form_from(wb.extractor.extract(scan.text))}
        except ExtractionError as err:
            log.info("LLM could not read the scan, using the rules: %s", err)
    return {"reading": read_form(scan, wb.sim.books)}
