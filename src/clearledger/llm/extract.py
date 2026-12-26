"""Turn raw invoice text into a validated `InvoiceDraft`.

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

  draft.py   what a reading looks like, and its checks
  groq.py    the LLM            parser.py  the known layout
"""

from __future__ import annotations

import logging

from clearledger.llm.draft import ExtractionError, InvoiceDraft
from clearledger.llm.groq import GroqExtractor
from clearledger.llm.parser import parse_known_layout

log = logging.getLogger(__name__)


def extract_invoice(text: str, extractor: GroqExtractor | None) -> tuple[InvoiceDraft, str]:
    """Returns the draft and which path produced it ("llm" or "parser")."""
    if extractor is not None:
        try:
            return extractor.extract(text), "llm"
        except ExtractionError as err:
            log.warning("LLM extraction failed, falling back to parser: %s", err)
    return parse_known_layout(text), "parser"
