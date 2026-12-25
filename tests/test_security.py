"""Every test here is an attack or crash that worked before it was fixed."""

from __future__ import annotations

import base64
import re
import threading
import time

import pytest
from conftest import make_books, make_invoice
from fastapi import FastAPI
from fastapi.testclient import TestClient

from clearledger.api import app as api
from clearledger.api.pages import WEB_DIR
from clearledger.api.security import MAX_BODY_BYTES, SecurityMiddleware
from clearledger.config import Settings
from clearledger.data.documents import render_invoice_text
from clearledger.domain.models import ExceptionType, Resolution
from clearledger.llm.extract import (
    ExtractionError,
    GroqExtractor,
    InvoiceDraft,
    parse_known_layout,
)
from clearledger.matching.matcher import match_invoice


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLEARLEDGER_MEMORY", "local")
    monkeypatch.setattr(api, "settings", Settings.from_env())
    monkeypatch.setattr(api, "_bench", None)
    return TestClient(api.app, raise_server_exceptions=False)


def upload(client, invoice, vendor):
    return client.post(
        "/api/invoices/upload", content=render_invoice_text(invoice, vendor).encode()
    )


def types(invoice, books):
    return [e.type for e in match_invoice(invoice, books)]


# ---- paying twice, paying too much ----------------------------------------------------------
def test_an_order_cannot_be_billed_again_under_a_new_number_and_quantity():
    books = make_books()
    books.record_invoice(make_invoice(number="INV-1"))
    again = make_invoice(number="INV-2", qty=99)
    assert types(again, books) == [ExceptionType.QTY_MISMATCH]


def test_a_partial_order_can_still_be_billed_in_parts():
    books = make_books()
    books.record_invoice(make_invoice(number="INV-1", qty=60))
    assert types(make_invoice(number="INV-2", qty=40), books) == []
    assert types(make_invoice(number="INV-3", qty=41), books) == [ExceptionType.QTY_MISMATCH]


def test_splitting_one_item_over_two_lines_does_not_hide_the_excess():
    books = make_books()
    invoice = make_invoice(qty=60)
    split = invoice.model_copy(
        update={"lines": invoice.lines * 2, "cgst": invoice.cgst * 2, "sgst": invoice.sgst * 2}
    )
    assert types(split, books) == [ExceptionType.QTY_MISMATCH]


def test_a_corrected_invoice_may_replace_a_refused_one():
    books = make_books()
    refused = make_invoice(number="INV-1")
    books.record_invoice(refused)
    books.set_void(refused.id, True)
    assert types(make_invoice(number="INV-1R"), books) == []
    books.set_void(refused.id, False)  # the clerk changed their mind
    assert types(make_invoice(number="INV-1R"), books) == [ExceptionType.QTY_MISMATCH]


@pytest.mark.parametrize("retyped", ["inv/7-26", " INV 7 26", "Inv.7.26"])
def test_retyping_an_invoice_number_does_not_hide_a_duplicate(retyped):
    books = make_books()
    books.record_invoice(make_invoice(number="INV-7-26", id_="a"))
    assert types(make_invoice(number=retyped, id_="b"), books) == [ExceptionType.DUPLICATE]


def test_inflated_gst_amounts_are_caught_even_when_the_rate_is_right():
    invoice = make_invoice()
    padded = invoice.model_copy(update={"cgst": invoice.cgst + 500})
    [exc] = match_invoice(padded, make_books())
    assert (exc.type, exc.amount_at_risk) == (ExceptionType.TAX_RATE_MISMATCH, 500)


def test_an_unknown_hsn_code_cannot_smuggle_in_a_higher_rate():
    invoice = make_invoice(gst=28)
    line = invoice.lines[0].model_copy(update={"hsn": "0000"})
    odd = invoice.model_copy(update={"lines": [line]})
    assert types(odd, make_books()) == [ExceptionType.TAX_RATE_MISMATCH]


def test_a_vendor_cannot_bill_another_vendors_order(client):
    sim = api.bench().sim
    invoice = next(i for i in sim.world.invoices if i.vendor_id == "V06")
    thief = sim.books.vendor("V07")
    stolen = invoice.model_copy(update={"vendor_gstin": thief.gstin, "invoice_number": "X-1"})
    response = upload(client, stolen, thief)
    assert response.status_code == 422 and "another vendor" in response.json()["detail"]


def test_nobody_can_approve_a_duplicate_or_pose_as_the_agent(client):
    sim = api.bench().sim
    invoice = sim.world.invoices[0]
    upload(client, invoice, sim.books.vendor(invoice.vendor_id))
    copy = upload(client, invoice, sim.books.vendor(invoice.vendor_id)).json()
    url = f"/api/cases/{copy['invoice_id']}/resolve"
    body = {"exception_type": "DUPLICATE", "resolution": "APPROVE", "note": "pay it"}
    assert client.post(url, json=body).status_code == 409
    posing = body | {"resolution": Resolution.BLOCK.value, "clerk": " clearledger AGENT "}
    assert client.post(url, json=posing).status_code == 422


# ---- documents that crashed or froze the server ---------------------------------------------
@pytest.mark.parametrize(
    ("pattern", "replacement"),
    [
        (r"(GRAND TOTAL \(INR\)\s+)\S+", r"\g<1>99.00"),
        (r"Date: \S+", "Date: 99-99-9999"),
        (r"Date: \S+", "Date: 01-01-2099"),
    ],
)
def test_impossible_documents_go_to_manual_entry(client, pattern, replacement):
    sim = api.bench().sim
    invoice = sim.world.invoices[0]
    text = render_invoice_text(invoice, sim.books.vendor(invoice.vendor_id))
    response = client.post(
        "/api/invoices/upload", content=re.sub(pattern, replacement, text).encode()
    )
    assert response.status_code == 422


def test_a_page_of_blank_lines_does_not_freeze_the_parser():
    start = time.perf_counter()
    with pytest.raises(ExtractionError):
        parse_known_layout("GSTIN\n" + "  \n" * 20_000)
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -5])
def test_llm_numbers_must_be_real_and_positive(bad):
    draft = {
        "vendor_name": "a",
        "vendor_gstin": "g",
        "invoice_number": "1",
        "invoice_date": "2026-10-01",
        "po_number": "p",
        "lines": [{"description": "d", "hsn": "1", "qty": 1, "unit_price": bad, "gst_rate": 5}],
        "grand_total": 1,
    }
    with pytest.raises(ValueError):
        InvoiceDraft.model_validate(draft)


def test_an_empty_llm_answer_is_retried_not_a_crash():
    import httpx

    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"choices": []}))
    extractor = GroqExtractor("k", "m", "https://llm.test", transport=transport)
    with pytest.raises(ExtractionError):
        extractor.extract("text")


# ---- the web layer --------------------------------------------------------------------------
def test_other_websites_cannot_press_the_buttons(client):
    for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        assert client.post("/api/reset", json={}, headers=headers).status_code == 403
    same = {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
    assert client.post("/api/reset", json={}, headers=same).status_code == 200


def test_oversized_bodies_are_refused_while_they_arrive(client):
    def endless():
        for _ in range(MAX_BODY_BYTES // 65536 + 2):
            yield b"x" * 65536

    assert client.post("/api/invoices/upload", content=endless()).status_code == 413
    big = b"x" * (MAX_BODY_BYTES + 1)
    assert client.post("/api/invoices/upload", content=big).status_code == 413


@pytest.mark.parametrize("page", ["/", "/app", "/heist", "/api/state"])
def test_every_response_has_security_headers(client, page):
    headers = client.get(page).headers
    assert "script-src 'self';" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"


def test_pages_have_no_inline_scripts_for_the_policy_to_block():
    for page in WEB_DIR.glob("*.html"):
        html = page.read_text()
        assert not re.search(r"\son\w+=", html), page.name
        assert not re.search(r"<script(?![^>]*\bsrc=)", html), page.name


def test_costly_calls_are_rate_limited(client):
    codes = [client.post("/api/reset", json={}).status_code for _ in range(41)]
    assert codes[:40] == [200] * 40 and codes[40] == 429


def test_access_code_guards_everything_but_the_health_check():
    app = FastAPI()
    app.add_middleware(SecurityMiddleware, access_code="open sesame")
    app.get("/api/health")(lambda: {"ok": True})
    app.get("/")(lambda: "in")
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    assert client.get("/").headers["www-authenticate"].startswith("Basic")
    assert client.get("/", auth=("judge", "wrong")).status_code == 401
    assert client.get("/", auth=("judge", "open sesame")).status_code == 200
    bad = {"Authorization": "Basic " + base64.b64encode(b"\xff\xfe").decode()}
    assert client.get("/", headers=bad).status_code == 401


def test_upstream_errors_are_not_shown_to_visitors(client, monkeypatch):
    def down(**_):
        raise ConnectionError("https://user:secret@memory.internal")

    monkeypatch.setattr(api.bench().sim.memory, "reflect", down)
    response = client.post("/api/ask", json={"question": "what now?"})
    assert response.status_code == 502 and "secret" not in response.text


def test_keys_are_not_printed_with_the_settings(monkeypatch):
    for name in ("HINDSIGHT_API_KEY", "GROQ_API_KEY", "BAND_API_KEY", "CLEARLEDGER_ACCESS_CODE"):
        monkeypatch.setenv(name, "s3cret")
    assert "s3cret" not in repr(Settings.from_env())


def test_simultaneous_first_visitors_share_one_workbench(client, monkeypatch):
    built = []

    class Slow:
        def __init__(self, _):
            built.append(self)
            time.sleep(0.05)

    monkeypatch.setattr(api, "Workbench", Slow)
    threads = [threading.Thread(target=api.bench) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(built) == 1
