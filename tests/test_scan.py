"""Photos and scans: what is misread must be flagged, and a person always has the last word."""

from __future__ import annotations

import io
import time

import pytest
from conftest import make_books
from PIL import Image, ImageDraw, ImageFont

from clearledger.data import ocr, reader
from clearledger.data.documents import render_invoice_text
from clearledger.data.ocr import Scan, ScanError, parse_tsv
from clearledger.data.photo import photo_of
from clearledger.llm.other_layouts import item_rows
from clearledger.llm.scan import fix_gstin, read_form

needs_tesseract = pytest.mark.skipif(not ocr.available(), reason="tesseract is not installed")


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


# ---- bills in other layouts ------------------------------------------------------------------
# As Tesseract reads two common layouts, dirt included. Names and numbers are invented.
TALLY = """Tax Invoice e-Invoice
Ack Date: 21-Dec-26 Baie See e:
Test Traders, Hyderabad Invoice No. Dated
HSR Layout | TT/456/26 20-Dec-26 7
GSTIN/UIN: 36AAXYT1234A1Z5 _ _
Consignee (Ship to) 7
Kiran Enterprises Buyer's Order No. Dated
GSTIN/UIN : 29AAFFC8126N1ZZ Dispatch Doc No. Delivery Note Date
1. Box** 4819 7 No 500.00 No 3,500.00
CGST 315.00
SGST 315.00
Total 7 No & 4,130.00
"""
COLUMNS = """PAN : 26CORPP3939N1 TAX INVOICE ORIGINAL FOR RECIPIENT
Customer Detail Invoice No. GST-3425-26 Invoice Date 23-Dec-2026
Mis Shiv Engineering Challan No 33 Challan Date 23-Dec-2026
GSTIN 32AABBA7890B1ZB Transport ID 24ABSFS0321B2ZL
1 |Box 48191010 1 NOS 2,535.00 2,535.00 18.00 456.30 2,991.30
2 |Tape 3919 2 NOS 100.00 200.00 9.00 18.00 9.00 18.00 236.00
Add : IGST 492.30
Total Amount After Tax 3,227.00
"""


def test_a_tally_bill_is_read_and_what_is_uncertain_is_marked():
    form = read_form(scan_of(TALLY), make_books())
    fields = form["fields"]
    assert fields["vendor_name"] == "Test Traders"
    assert fields["vendor_gstin"] == "36AAXYT1234A1Z5"  # not the buyer's
    assert (fields["invoice_number"], fields["invoice_date"]) == ("TT/456/26", "2026-12-20")
    assert fields["lines"] == [
        {"description": "Box", "hsn": "4819", "qty": 7, "unit_price": 500, "gst_rate": 18}
    ]
    assert fields["grand_total"] == 4130
    assert fields["po_number"] == "PO-1"  # the vendor's only order: a suggestion
    assert {"po_number", "lines", "invoice_date"} <= set(form["doubts"])


def test_gst_in_columns_is_taken_only_when_its_tax_is_printed():
    form = read_form(scan_of(COLUMNS), make_books())
    fields = form["fields"]
    assert (fields["invoice_number"], fields["invoice_date"]) == ("GST-3425-26", "2026-12-23")
    assert [li["gst_rate"] for li in fields["lines"]] == [18, 18]
    assert (fields["igst"], fields["grand_total"]) == (492.3, 3227)
    assert fields["vendor_gstin"] == ""  # only the buyer's is on this page
    assert fields["vendor_name"] == "" and "vendor_gstin" in form["doubts"]


GST_BETWEEN = """ Test Traders                              TAX INVOICE
 GSTIN: 36AAXYT1234A1Z5
Bill to                           Invoice no: DSM/26-27/0101
Example Shop                      Date: 05-12-2026
GSTIN: 27AAXYT9999A1Z5
1     Ball pen, blue (box of 20)     9608      5    BOX    180.00      18%      900.00
2     Exercise notebook, 200 pages   4820     40    NOS     55.00       0%    2,200.00
3     24 inch monitor                8528      1    NOS    800.00      18%      800.00
HSN/SAC     Taxable     CGST rate     CGST     SGST rate     SGST     Total tax
9608         900.00            9%    81.00            9%    81.00        162.00
                                   CGST                     153.00
                                   SGST                     153.00
                                   Round off                  0.00
                                   Grand total          ₹ 4,206.00
"""


def test_gst_between_price_and_amount_and_items_without_gst():
    form = read_form(scan_of(GST_BETWEEN), make_books())
    fields = form["fields"]
    found = [
        (li["description"], li["qty"], li["unit_price"], li["gst_rate"]) for li in fields["lines"]
    ]
    assert found == [
        ("Ball pen, blue (box of 20)", 5, 180, 18),
        ("Exercise notebook, 200 pages", 40, 55, 0),
        ("24 inch monitor", 1, 800, 18),
    ]
    assert (fields["cgst"], fields["sgst"], fields["grand_total"]) == (153, 153, 4206)
    assert fields["vendor_gstin"] == "36AAXYT1234A1Z5" and "amounts" not in form["doubts"]


@pytest.mark.parametrize(
    ("values", "rate"),
    [
        ("18 % 7 No 500.00 3,500.00", 18),  # as Tally prints it
        ("7 500.00 3,500.00 9% 315.00 9% 315.00", 18),
        ("7 500.00 3,500.00 17%", ""),  # no such rate
        ("7 500.00 3,500.00 5% 18%", ""),  # which one?
    ],
)
def test_a_gst_rate_is_taken_only_when_there_is_no_doubt_which(values, rate):
    [row] = item_rows(f"1 Box 4819 {values}")
    assert (row["qty"], row["unit_price"], row["gst_rate"]) == (7, 500, rate)


def test_a_discounted_row_is_left_to_the_person():
    assert item_rows("1 Box 4819 7 500.00 10% 3,150.00") == []


@pytest.mark.parametrize(
    "line",
    [
        "1. Box 4819 7 No 500.00 No 3,600.00",  # does not multiply
        "Plot 1005 2 3 6",  # an address may fit by chance: it is still only a suggestion
        "4819 3,500.00 9% 315.00 9% 315.00 630.00",  # the tax table, no name
        "1 " * 5000,
    ],
)
def test_other_rows_never_pass_without_a_doubt(line):
    assert "lines" in read_form(scan_of(line), make_books())["doubts"]
    if "Plot" not in line:
        assert item_rows(line) == []


@needs_tesseract
def test_a_photo_of_a_table_is_read_in_spite_of_its_lines():
    page = Image.new("L", (1100, 420), 255)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(24)
    for x in (40, 90, 480, 600, 720, 860, 1060):
        draw.line([(x, 60), (x, 380)], fill=0, width=2)
    for y in (60, 120, 380):
        draw.line([(40, y), (1060, y)], fill=0, width=2)
    cells = ["1", "Carton box", "4819", "7 No", "500.00", "3,500.00"]
    for x, cell in zip((52, 96, 490, 612, 740, 900), cells, strict=True):
        draw.text((x, 150), cell, fill=0, font=font)
    out = io.BytesIO()
    page.save(out, "PNG")
    [row] = item_rows(ocr.read_image(out.getvalue()).text)
    assert (row["description"], row["qty"], row["unit_price"]) == ("Carton box", 7, 500)


def test_the_price_before_tax_never_passes_for_the_total():
    text = TALLY.replace("CGST 315.00", "").replace("SGST 315.00", "")
    form = read_form(scan_of(text), make_books())
    assert form["fields"]["grand_total"] == 0 and "amounts" in form["doubts"]


@pytest.mark.parametrize(
    "text",
    [
        "Invoice No Dated\n" + "1" * 60_000,
        "Invoice No Dated\n" + "1 " * 30_000,
        "1. Box 4819 " + "7 " * 30_000,
        "4819 " * 12_000,
        "CGST " + "9 " * 30_000,
        "GSTIN " * 10_000,
        "\n".join(["Box 4819 7 500 3,500"] * 2_500),
    ],
    ids=["digits", "words", "numbers", "codes", "tax", "labels", "rows"],
)
def test_hostile_text_is_read_quickly(text):
    began = time.monotonic()
    read_form(scan_of(text), make_books())
    assert time.monotonic() - began < 3


def test_a_see_through_background_is_paper():
    page = Image.new("RGBA", (40, 20), (0, 0, 0, 0))
    page.putpixel((5, 5), (0, 0, 0, 255))
    for picture in (page, page.convert("LA"), page.quantize(4)):
        out = io.BytesIO()
        picture.save(out, "PNG")
        opened = ocr._open(out.getvalue())
        assert (opened.getpixel((0, 0)), opened.getpixel((5, 5))) == (255, 0)


@needs_tesseract
def test_white_print_on_a_coloured_bar_is_read():
    page = Image.new("RGBA", (1100, 300), (0, 0, 0, 0))  # and see-through as well
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(20)
    draw.text((40, 40), "Taxable value     4,335.00", fill="black", font=font)
    draw.rectangle((20, 100, 1080, 134), fill=(31, 95, 139))
    draw.text((40, 105), "Grand total     4,719.00", fill="white", font=font)
    out = io.BytesIO()
    page.save(out, "PNG")
    text = ocr.read_image(out.getvalue()).text
    assert "4,335.00" in text and "4,719.00" in text
