from __future__ import annotations

import json

import httpx
import pytest

from clearledger.data.documents import render_invoice_text
from clearledger.llm.draft import ExtractionError, draft_to_invoice
from clearledger.llm.extract import extract_invoice
from clearledger.llm.groq import GroqExtractor
from clearledger.llm.parser import parse_known_layout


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
    inv = world.invoices[0]
    draft = extractor.extract(render_invoice_text(inv, world.books().vendor(inv.vendor_id)))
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


def test_llm_cannot_invent_freight_or_identifiers(world):
    """A broken total must not be 'balanced' by making up freight; ids must be on the page."""
    books = world.books()
    inv = next(i for i in world.invoices if not i.freight)
    text = render_invoice_text(inv, books.vendor(inv.vendor_id))
    good = json.loads(parse_known_layout(text).model_dump_json())

    invented = {**good, "freight": 1000.0, "grand_total": good["grand_total"] + 1000.0}
    transport, calls = _fake_groq([json.dumps(invented), json.dumps(good)])
    draft = GroqExtractor("k", "m", "https://x", transport=transport).extract(text)
    assert draft.freight == 0 and len(calls) == 2
    assert "no freight" in calls[1]["messages"][-1]["content"]

    made_up_po = {**good, "po_number": "PO-DFF-99999"}
    transport, calls = _fake_groq([json.dumps(made_up_po)])
    with pytest.raises(ExtractionError, match="po_number"):
        GroqExtractor("k", "m", "https://x", transport=transport).extract(text)


def test_partial_identifier_is_not_accepted(world):
    books = world.books()
    inv = next(i for i in world.invoices if "/" in i.invoice_number)
    text = render_invoice_text(inv, books.vendor(inv.vendor_id))
    good = json.loads(parse_known_layout(text).model_dump_json())
    partial = {**good, "invoice_number": inv.invoice_number.split("/", 1)[1]}  # e.g. 2627/219
    transport, calls = _fake_groq([json.dumps(partial), json.dumps(good)])
    draft = GroqExtractor("k", "m", "https://x", transport=transport).extract(text)
    assert draft.invoice_number == inv.invoice_number and len(calls) == 2


def test_rate_limit_waits_then_retries(world):
    inv = world.invoices[0]
    text = render_invoice_text(inv, world.books().vendor(inv.vendor_id))
    calls, waits = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "7"}, json={})
        return httpx.Response(200, json={"choices": [{"message": {"content": _good_json(world)}}]})

    extractor = GroqExtractor(
        "k", "m", "https://x", transport=httpx.MockTransport(handler), sleep=waits.append
    )
    assert extractor.extract(text).invoice_number == inv.invoice_number
    assert waits == [7.0] and len(calls) == 2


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
