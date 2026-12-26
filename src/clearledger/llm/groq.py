"""Read invoice text with an LLM on Groq, and accept only what survives the checks."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable

import httpx

from clearledger.llm.draft import ExtractionError, InvoiceDraft, check_arithmetic

log = logging.getLogger(__name__)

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
