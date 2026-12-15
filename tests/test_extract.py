from __future__ import annotations

import json

import httpx
import pytest

from clearledger.data.documents import render_invoice_text
from clearledger.llm.extract import (
    ExtractionError,
    GroqExtractor,
    draft_to_invoice,
    extract_invoice,
    parse_known_layout,
)


def test_parser_round_trips_every_generated_invoice(world):
    books = world.books()
    for invoice in world.invoices:
        text = render_invoice_text(invoice, books.vendor(invoice.vendor_id))
        assert draft_to_invoice(parse_known_layout(text), books, invoice.id) == invoice


def _fake_groq(replies: list[str]):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        content = replies[min(len(calls) - 1, len(replies) - 1)]
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return httpx.MockTransport(handler), calls


def _good_json(world) -> str:
    books = world.books()
    inv = world.invoices[0]
    draft = parse_known_layout(render_invoice_text(inv, books.vendor(inv.vendor_id)))
    return draft.model_dump_json()


def test_llm_bad_json_is_retried_with_the_error_fed_back(world):
    transport, calls = _fake_groq(["not json at all", _good_json(world)])
    extractor = GroqExtractor("k", "openai/gpt-oss-120b", "https://x", transport=transport)
    draft = extractor.extract("invoice text")
    assert draft.invoice_number == world.invoices[0].invoice_number
    assert len(calls) == 2
    assert "rejected" in calls[1]["messages"][-1]["content"]


def test_llm_totals_that_do_not_add_up_are_rejected(world):
    wrong = json.loads(_good_json(world))
    wrong["grand_total"] += 5000
    transport, calls = _fake_groq([json.dumps(wrong)])
    extractor = GroqExtractor("k", "m", "https://x", transport=transport)
    with pytest.raises(ExtractionError, match="grand_total"):
        extractor.extract("invoice text")
    assert len(calls) == 3


def test_llm_failure_falls_back_to_the_parser(world):
    books = world.books()
    inv = world.invoices[0]
    transport, _ = _fake_groq(["{}"])
    extractor = GroqExtractor("k", "m", "https://x", transport=transport)
    draft, method = extract_invoice(
        render_invoice_text(inv, books.vendor(inv.vendor_id)), extractor
    )
    assert method == "parser"
    assert draft.invoice_number == inv.invoice_number


def test_unreadable_document_raises_for_manual_entry():
    with pytest.raises(ExtractionError):
        parse_known_layout("TAX INVOICE\nsomething\nwith no structure")
