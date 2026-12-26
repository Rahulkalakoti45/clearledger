"""Turn raw invoice text into a validated `Invoice`.

Primary path: an LLM on Groq (default `openai/gpt-oss-120b`) asked for strict JSON.
LLM output is never trusted blindly:
  1. the reply must parse as JSON and validate against `InvoiceDraft`;
  2. on failure, the validation error is sent back and the model retries (max 3);
  3. the arithmetic is cross-checked (line amounts and tax must add up);
  3b. the reading must be grounded in the document: identifiers appear verbatim, and freight
      is only accepted if the document mentions it (an LLM balancing a broken total by
      inventing freight is rejected, not paid);
  4. if the LLM is unavailable or keeps failing, a deterministic parser for the known
     layout takes over, and if that fails too the invoice goes to manual entry.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated

import httpx
from pydantic import BaseModel, Field

from clearledger.domain.books import Books
from clearledger.domain.models import Invoice, LineItem

log = logging.getLogger(__name__)


class ExtractionError(RuntimeError):
    """The invoice could not be read reliably; a human must key it in."""


Text = Annotated[str, Field(max_length=200)]
Amount = Annotated[float, Field(ge=0, le=1e10, allow_inf_nan=False)]  # NaN passes every check


class DraftLine(BaseModel):
    description: Text
    hsn: Text
    qty: Annotated[float, Field(gt=0, le=1e7, allow_inf_nan=False)]
    unit_price: Amount
    gst_rate: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class InvoiceDraft(BaseModel):
    vendor_name: Text
    vendor_gstin: Text
    invoice_number: Text
    invoice_date: date
    po_number: Text
    lines: list[DraftLine] = Field(min_length=1, max_length=500)
    freight: Amount = 0.0
    cgst: Amount = 0.0
    sgst: Amount = 0.0
    igst: Amount = 0.0
    grand_total: Amount


SYSTEM_PROMPT = (
    "You extract Indian GST tax invoices into JSON. Reply with ONLY a JSON object with keys: "
    "vendor_name, vendor_gstin, invoice_number, invoice_date (YYYY-MM-DD), po_number, "
    "lines (list of {description, hsn, qty, unit_price, gst_rate}), freight, cgst, sgst, igst, "
    "grand_total. Numbers must be plain numbers without commas or currency symbols. Use 0 "
    "for absent charges. Never invent values that are not on the invoice. Freight is only a "
    "charge explicitly labelled as freight, transport, forwarding, cartage or shipping; if the "
    "total does not add up, report the numbers as printed rather than balancing them."
)


class GroqExtractor:
    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        max_attempts: int = 3,
        transport: httpx.BaseTransport | None = None,  # injectable for tests
        sleep: Callable[[float], None] = time.sleep,
        max_wait_s: float = 20.0,
    ) -> None:
        self._sleep = sleep
        self.max_wait_s = max_wait_s
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60.0,
            transport=transport,
        )
        self.model = model
        self.max_attempts = max_attempts

    def extract(self, text: str) -> InvoiceDraft:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text},
        ]
        last_error = "no attempt made"
        reply = ""
        for attempt in range(1, self.max_attempts + 1):
            try:
                reply = self._chat(messages)
                draft = InvoiceDraft.model_validate(json.loads(reply))
                check_arithmetic(draft)
                _check_grounded(draft, text)
                return draft
            except ValueError as err:  # includes JSON and validation errors
                last_error = str(err)[:500]
                log.info("extraction attempt %d rejected: %s", attempt, last_error)
                messages.append({"role": "assistant", "content": reply})
                messages.append(
                    {
                        "role": "user",
                        "content": f"That JSON was rejected: {last_error}. Fix it and reply with "
                        "the corrected JSON object only.",
                    }
                )
            except httpx.HTTPStatusError as err:
                last_error = f"LLM call failed: {err}"
                log.warning(last_error)
                if err.response.status_code == 429 and attempt < self.max_attempts:
                    # rate limited (Groq free tier): wait as told, then try again
                    hint = err.response.headers.get("retry-after", "")
                    wait = float(hint) if hint.replace(".", "", 1).isdigit() else 2.0**attempt
                    self._sleep(min(wait, self.max_wait_s))
            except httpx.HTTPError as err:
                last_error = f"LLM call failed: {err}"
                log.warning(last_error)
        raise ExtractionError(last_error)

    def _chat(self, messages: list[dict]) -> str:
        response = self._http.post(
            "/chat/completions",
            json={
                "model": self.model,
                "messages": messages,
                "temperature": 0,
                "response_format": {"type": "json_object"},
            },
        )
        response.raise_for_status()
        try:
            return response.json()["choices"][0]["message"]["content"] or ""
        except (LookupError, TypeError) as err:
            raise ValueError("the LLM sent no answer") from err


def check_arithmetic(draft: InvoiceDraft) -> None:
    subtotal = sum(li.qty * li.unit_price for li in draft.lines)
    total = subtotal + draft.freight + draft.cgst + draft.sgst + draft.igst
    if abs(total - draft.grand_total) > max(2.0, 0.001 * draft.grand_total):
        raise ValueError(
            f"lines + freight + tax = {total:.2f} but grand_total is {draft.grand_total:.2f}; "
            "re-read the quantities, rates and tax lines"
        )


_FREIGHT_WORDS = re.compile(
    r"freight|transport|forwarding|cartage|shipping|courier|delivery charge", re.IGNORECASE
)


_ID_CHARS = r"A-Za-z0-9/\-"


def _on_page(value: str, text: str) -> bool:
    """`value` appears as a whole token (not inside a longer id), spacing ignored."""
    if not value.strip():
        return False
    body = r"\s*".join(re.escape(ch) for ch in re.sub(r"\s+", "", value))
    pattern = rf"(?<![{_ID_CHARS}]){body}(?![{_ID_CHARS}])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _check_grounded(draft: InvoiceDraft, text: str) -> None:
    """Every identifier must be on the page, and freight must be named on it."""
    for field in ("invoice_number", "po_number", "vendor_gstin"):
        value = getattr(draft, field)
        if not _on_page(value, text):
            raise ValueError(f"{field} {value!r} does not appear in the document; copy it exactly")
    if draft.freight and not _FREIGHT_WORDS.search(text):
        raise ValueError(
            f"freight {draft.freight:.2f} was reported but the document has no freight or "
            "transport charge; set freight to 0 and report the printed numbers"
        )


# ---- deterministic fallback -----------------------------------------------------------
_NUM = r"(\d[\d,]*\.?\d*)"
_GAP = r"[ \t]+"  # never a newline: crossing lines made this quadratic on blank input


def parse_known_layout(text: str) -> InvoiceDraft:
    """Parser for the layout our vendors use. Raises ExtractionError if it does not fit."""
    try:
        return _parse_known_layout(text)
    except (ValueError, IndexError) as err:  # impossible date, totals that do not add up...
        raise ExtractionError(f"the document does not read cleanly: {err}") from err


def _parse_known_layout(text: str) -> InvoiceDraft:
    def find(pattern: str) -> str:
        m = re.search(pattern, text)
        if not m:
            raise ExtractionError(f"field not found: {pattern}")
        return m.group(1).strip()

    lines = [DraftLine.model_validate(row) for row in rows(text)]
    if not lines:
        raise ExtractionError("no line items found")
    vendor_name = text.splitlines()[1].strip()
    draft = InvoiceDraft(
        vendor_name=vendor_name,
        vendor_gstin=find(r"GSTIN:\s*(\w{15})"),
        invoice_number=find(r"Invoice No:\s*(\S+)"),
        invoice_date=datetime.strptime(find(r"Date:\s*(\d{2}-\d{2}-\d{4})"), "%d-%m-%Y").date(),
        po_number=find(r"Your PO:\s*(\S+)"),
        lines=lines,
        freight=money(text, "Freight & forwarding"),
        cgst=money(text, "CGST"),
        sgst=money(text, "SGST"),
        igst=money(text, "IGST"),
        grand_total=money(text, r"GRAND TOTAL \(INR\)"),
    )
    check_arithmetic(draft)
    return draft


def money(text: str, label: str) -> float:
    """The amount at the end of the line that starts with `label`; 0 if there is none."""
    m = re.search(rf"^{label}[ \t]+{_NUM}[ \t]*$", text, re.MULTILINE)
    return _number(m.group(1)) if m else 0.0


def rows(text: str) -> list[dict]:
    """Rows of description, HSN, quantity, rate, GST % and amount, as printed and unchecked."""
    row = re.compile(
        rf"^(.{{1,44}}?){_GAP}(\d{{4}}){_GAP}{_NUM}{_GAP}{_NUM}{_GAP}{_NUM}{_GAP}{_NUM}[ \t]*$",
        re.MULTILINE,
    )
    return [
        {
            "description": m.group(1).strip(),
            "hsn": m.group(2),
            "qty": _number(m.group(3)),
            "unit_price": _number(m.group(4)),
            "gst_rate": _number(m.group(5)),
            "amount": _number(m.group(6)),
        }
        for m in row.finditer(text)
    ]


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def draft_to_invoice(draft: InvoiceDraft, books: Books, invoice_id: str) -> Invoice:
    """Resolve the vendor and SKUs against master data."""
    vendor = next((v for v in books.vendors.values() if v.gstin == draft.vendor_gstin), None)
    vendor = vendor or next(
        (v for v in books.vendors.values() if v.name.lower() == draft.vendor_name.lower()), None
    )
    if vendor is None:
        raise ExtractionError(f"unknown vendor {draft.vendor_name} / {draft.vendor_gstin}")
    po = books.purchase_orders.get(draft.po_number)
    by_desc = {li.description.lower(): li.sku for li in (po.lines if po else [])}
    lines = [
        LineItem(
            sku=by_desc.get(dl.description.lower(), dl.description[:20].upper()),
            description=dl.description,
            hsn=dl.hsn,
            qty=dl.qty,
            unit_price=dl.unit_price,
            gst_rate=dl.gst_rate,
        )
        for dl in draft.lines
    ]
    return Invoice(
        id=invoice_id,
        invoice_number=draft.invoice_number,
        vendor_id=vendor.id,
        vendor_gstin=draft.vendor_gstin,
        po_number=draft.po_number,
        invoice_date=draft.invoice_date,
        lines=lines,
        freight=draft.freight,
        cgst=draft.cgst,
        sgst=draft.sgst,
        igst=draft.igst,
    )


def extract_invoice(text: str, extractor: GroqExtractor | None) -> tuple[InvoiceDraft, str]:
    """Returns the draft and which path produced it ("llm" or "parser")."""
    if extractor is not None:
        try:
            return extractor.extract(text), "llm"
        except ExtractionError as err:
            log.warning("LLM extraction failed, falling back to parser: %s", err)
    return parse_known_layout(text), "parser"
