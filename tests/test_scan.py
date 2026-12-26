"""Photos and scans: what is misread must be flagged, and a person always has the last word."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from clearledger.api import app as api
from clearledger.config import Settings
from clearledger.data import ocr, reader
from clearledger.data.documents import render_invoice_text
from clearledger.data.ocr import Scan, ScanError, parse_tsv
from clearledger.data.photo import photo_of
from clearledger.llm.scan import fix_gstin, read_form

needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="tesseract is not installed")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLEARLEDGER_MEMORY", "local")
    monkeypatch.setattr(api, "settings", Settings.from_env())
    monkeypatch.setattr(api, "_bench", None)
    return TestClient(api.app, raise_server_exceptions=False)


def page(world, vendor_id="V06") -> tuple:
    books = world.books()
    invoice = next(i for i in world.invoices if i.vendor_id == vendor_id)
    return invoice, render_invoice_text(invoice, books.vendor(vendor_id)), books


def scan_of(text: str, sure: float = 95.0) -> Scan:
    return Scan(text, dict.fromkeys(text.split(), sure))


# ---- the form --------------------------------------------------------------------------------
def test_a_clear_page_fills_the_form_without_doubts(world):
    invoice, text, books = page(world)
    form = read_form(scan_of(text), books)
    assert form["doubts"] == []
    assert form["fields"]["invoice_number"] == invoice.invoice_number
    assert form["fields"]["invoice_date"] == invoice.invoice_date.isoformat()
    assert form["fields"]["lines"][0]["qty"] == invoice.lines[0].qty


@pytest.mark.parametrize(
    ("printed", "read", "doubt"),
    [
        ("4821", "4321", "lines"),  # HSN that was not ordered
        (" 18 ", " 102 ", "lines"),  # GST above 100 % once crashed the reader
        ("PO-DFF-", "PO-DEF-", "po_number"),
        ("GRAND TOTAL", "CRAND TOTAL", "amounts"),
        ("Date: ", "Date: 9", "invoice_date"),
    ],
)
def test_misreadings_are_flagged_not_trusted(world, printed, read, doubt):
    _, text, books = page(world)
    assert printed in text
    assert doubt in read_form(scan_of(text.replace(printed, read)), books)["doubts"]


def test_words_read_with_low_confidence_are_flagged(world):
    invoice, text, books = page(world)
    scan = scan_of(text)
    scan.confidence[invoice.invoice_number] = 41.0
    assert read_form(scan, books)["doubts"] == ["invoice_number"]


def test_an_almost_right_gstin_is_never_settled_silently(world):
    """One changed character is a misreading, or a fraud. Only a person can tell."""
    invoice, text, books = page(world)
    good = invoice.vendor_gstin
    fake = good[:5] + ("X" if good[5] != "X" else "Y") + good[6:]
    form = read_form(scan_of(text.replace(good, fake)), books)
    assert form["fields"]["vendor_gstin"] == fake
    assert "vendor_gstin" in form["doubts"]


def test_look_alike_characters_are_settled_by_the_shape_of_a_gstin():
    assert fix_gstin("36AAPLH5616E1Z8") == "36AAPLH5616E1Z8"
    assert fix_gstin("3GAAPLHS6I6E128") == "36AAPLH5616E1Z8"
    assert fix_gstin("36AAPLH5616E12Z8") == "36AAPLH5616E1Z8"


def test_nothing_readable_gives_an_empty_form(world):
    form = read_form(Scan(""), world.books())
    assert form["fields"]["lines"] == []
    assert {"lines", "amounts", "invoice_date", "po_number", "vendor_gstin"} <= set(form["doubts"])


def test_word_table_becomes_lines_with_the_worst_confidence():
    head = "page_num\tblock_num\tpar_num\tline_num\tconf\ttext\n"
    rows = "1\t1\t1\t1\t96\tTotal\n1\t1\t1\t1\t90\t5\n1\t1\t1\t2\t30\t5\n1\t1\t1\t2\t-1\t \n"
    scan = parse_tsv(head + rows)
    assert scan.text == "Total 5\n5"
    assert scan.confidence == {"Total": 96.0, "5": 30.0}


# ---- pictures that are not invoices ----------------------------------------------------------
def test_damaged_and_oversized_pictures_are_refused(monkeypatch):
    with pytest.raises(ScanError, match="damaged"):
        ocr.read_image(b"\xff\xd8\xff not really a jpeg")
    monkeypatch.setattr(ocr, "MAX_PIXELS", 100)
    big = io.BytesIO()
    Image.new("L", (50, 50)).save(big, "PNG")
    with pytest.raises(ScanError, match="too large"):
        ocr.read_image(big.getvalue())


def test_without_tesseract_the_message_says_what_to_do(client, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))  # the reader looks for Tesseract there
    response = client.post("/api/invoices/upload", content=photo_of("TAX INVOICE\nhello"))
    assert response.status_code == 422 and "upload a PDF" in response.json()["detail"]


# ---- the flow --------------------------------------------------------------------------------
def test_a_picture_is_only_decided_after_a_person_confirms(client, world, monkeypatch):
    invoice, text, _ = page(world)
    monkeypatch.setattr(reader, "read", lambda _: scan_of(text))
    answer = client.post("/api/invoices/upload", content=photo_of(text)).json()
    assert client.get("/api/state").json()["cases"] == [], "nothing was decided yet"

    fields = answer["reading"]["fields"]
    wrong = fields | {"grand_total": fields["grand_total"] + 500}
    refused = client.post("/api/invoices/confirm", json=wrong)
    assert refused.status_code == 422 and "do not add up" in refused.json()["detail"]

    case = client.post("/api/invoices/confirm", json=fields).json()
    assert (case["status"], case["read_by"]) == ("STRAIGHT_THROUGH", "a form checked by a person")
    again = client.post("/api/invoices/confirm", json=fields).json()
    assert again["exceptions"] == ["DUPLICATE"]


@needs_tesseract
@pytest.mark.parametrize(
    "quality",
    [{}, {"tilt": 5}, {"tilt": -7}, {"noise": 45, "shadow": 0.5}, {"blur": 1.6}, {"blur": 2.6}],
)
def test_real_reading_never_misleads(world, quality):
    """Whatever the quality, a field is right or it is flagged."""
    invoice, text, books = page(world)
    form = read_form(ocr.read_image(photo_of(text, **quality)), books)
    truth = {
        "vendor_gstin": invoice.vendor_gstin,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat(),
        "po_number": invoice.po_number,
    }
    wrong = {k for k, v in truth.items() if form["fields"][k] != v}
    assert wrong <= set(form["doubts"])


@needs_tesseract
def test_photo_and_scanned_pdf_are_read_through_the_api(client):
    sample = next(s for s in client.get("/api/samples").json() if s["hint"] == "clean")
    photo = client.get(f"/api/samples/{sample['invoice_id']}.jpg").content
    pdf = io.BytesIO()
    Image.open(io.BytesIO(photo)).save(pdf, "PDF")
    for body in (photo, pdf.getvalue()):
        fields = client.post("/api/invoices/upload", content=body).json()["reading"]["fields"]
        assert fields["invoice_number"] == sample["invoice_number"]
        assert fields["grand_total"] == sample["total"]
