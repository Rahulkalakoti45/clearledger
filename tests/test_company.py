"""A company's own vendors, orders and contracts: loading, using, updating and refusing them."""

from __future__ import annotations

import base64
import io
import time
import zipfile
from datetime import date, timedelta

import pytest
from conftest import bench_of, offline
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from clearledger.api.app import create_app
from clearledger.data import reader
from clearledger.data.company import CompanyDataError, read_company
from clearledger.data.company_template import template
from clearledger.data.tables import Table, TableError, read_csv
from clearledger.domain.models import same_text

VENDORS = "Vendor,GSTIN\nAcme Boxes,36AAACE1234F1Z5\nZed Oils,36AAACE5678K1Z2\n"
ORDERS = (
    "PO No,Supplier,Order date,Item,HSN,Qty,Rate,GST %,Received\n"
    "P1,Acme Boxes,01-12-2026,Carton box,4819,100,40,18%,100\n"
    "P2,Zed Oils,01/12/2026,Oil 15 L,1512,10,1900,5,4\n"
)
CONTRACTS = (
    "Vendor,From date,Item,Agreed rate,Delivery included\nAcme Boxes,1-4-2026,CARTON BOX,40,no\n"
)


def table(name: str, text: str) -> Table:
    return Table(name, read_csv(text.encode()))


def company(*extra: tuple[str, str], known=None, vendors=VENDORS, orders=ORDERS):
    tables = [table("v.csv", vendors), table("o.csv", orders), *(table(n, t) for n, t in extra)]
    return read_company(tables, known)


def problems(**changes) -> str:
    with pytest.raises(CompanyDataError) as err:
        company(**changes)
    return str(err.value)


def files(**named: str | bytes) -> dict:
    return {
        "files": [
            {
                "name": name,
                "content": base64.b64encode(c if isinstance(c, bytes) else c.encode()).decode(),
            }
            for name, c in named.items()
        ]
    }


@pytest.fixture
def own() -> TestClient:
    """A site only its owner can open."""
    app = create_app(offline(own_data=True))
    return TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False)


@pytest.fixture
def loaded(own) -> TestClient:
    assert own.post("/api/company", json=files(v=VENDORS, o=ORDERS, c=CONTRACTS)).status_code == 200
    return own


def bill(
    number: str, *, rate=40.0, freight=0.0, qty=10, item="Carton box", on="2026-12-05", po="P1"
):
    lines = qty * rate
    tax = round(lines * 0.18, 2)
    return {
        "vendor_name": "Acme Boxes",
        "vendor_gstin": "36AAACE1234F1Z5",
        "invoice_number": number,
        "invoice_date": on,
        "po_number": po,
        "lines": [
            {"description": item, "hsn": "4819", "qty": qty, "unit_price": rate, "gst_rate": 18}
        ],
        "freight": freight,
        "cgst": tax / 2,
        "sgst": tax / 2,
        "grand_total": round(lines + tax + freight, 2),
    }


def send(site: TestClient, **kw) -> dict:
    answer = site.post("/api/invoices/confirm", json=bill(**kw))
    assert answer.status_code == 200, answer.text
    return answer.json()


# ---- reading the lists ----------------------------------------------------------------------
def test_the_example_file_loads_as_it_is():
    sheets = [Table(name, rows) for name, rows in reader.read_tables(template())]
    world = read_company(sheets).world
    assert [v.name for v in world.vendors] == ["Example Packaging", "Example Oils"]
    assert [len(po.lines) for po in world.purchase_orders] == [2, 1, 2, 1]
    assert world.contracts[0].unit_prices == {"Carton box": 40.0, "Label roll": 250.0}
    assert world.purchase_orders[2].issued_on == date(2026, 12, 1)


def test_other_headings_day_first_dates_and_percent_signs_are_understood():
    world = company(("c.csv", CONTRACTS)).world
    acme, zed = world.purchase_orders
    assert acme.issued_on == zed.issued_on == date(2026, 12, 1)
    assert acme.lines[0].gst_rate == 18
    assert world.contracts[0].unit_prices == {"Carton box": 40}  # spelled as in the order


def test_a_percentage_and_a_lost_zero_from_excel_are_repaired():
    book = Workbook()
    book.active.append(["Vendor", "GSTIN"])
    book.active.append(["Acme Boxes", "36AAACE1234F1Z5"])
    sheet = book.create_sheet("Orders")
    sheet.append(
        ["Order number", "Vendor", "Order date", "Item", "HSN", "Quantity", "Rate", "GST %"]
    )
    sheet.append([7, "acme boxes", date(2026, 12, 1), "Chilli", 904, 5, 0.1 + 0.2, 0.05])
    out = io.BytesIO()
    book.save(out)
    read = read_company([Table(n, r) for n, r in reader.read_tables(out.getvalue())])
    [po] = read.world.purchase_orders
    assert (po.po_number, po.lines[0].hsn, po.lines[0].unit_price) == ("7", "0904", 0.3)
    assert po.lines[0].gst_rate == 5
    assert "checked against what was ordered" in read.notes[0]


@pytest.mark.parametrize(
    "old, new, expect",
    [
        ("100,40,", "ten,40,", "row 2: Quantity “ten” is not a number"),
        ("100,40,", "-5,40,", "row 2: Quantity “-5” is not a number"),
        ("100,40,", "nan,40,", "is not a number"),
        ("100,40,", "0,40,", "must be above 0"),
        ("18%", "17", "17% is not a GST rate"),
        ("01-12-2026", "31-02-2026", "is not a date"),
        ("P1,Acme Boxes", "P1,Acne Boxes", "“Acne Boxes” is not in the vendor list"),
        ("P1,Acme", ",Acme", "Order number is empty"),
        ("P2,Zed", "P1,Zed", "Order P1 belongs to another vendor"),
    ],
)
def test_a_wrong_cell_is_named_and_nothing_is_guessed(old, new, expect):
    assert old in ORDERS
    assert expect in problems(orders=ORDERS.replace(old, new, 1))


def test_wrong_or_repeated_gstins_are_refused():
    assert "does not look right" in problems(vendors=VENDORS.replace("36AAACE1234F1Z5", "36AAA"))
    twice = VENDORS.replace("36AAACE5678K1Z2", "36AAACE1234F1Z5")
    assert "in the list twice" in problems(vendors=twice)


def test_a_missing_list_or_column_says_what_is_needed():
    with pytest.raises(CompanyDataError, match="no order list"):
        read_company([table("v.csv", VENDORS)])
    assert "missing: Rate" in problems(orders=ORDERS.replace("Rate", "Colour"))


def test_many_problems_are_cut_short():
    rows = "".join(f"P{n},Nobody,01-12-2026,Box,4819,1,1,18,1\n" for n in range(500))
    assert "...and 488 more." in problems(orders=ORDERS.split("\n")[0] + "\n" + rows)


@pytest.mark.parametrize(
    "one, other, same",
    [
        ("5-ply Carton", "5 PLY  CARTON.", True),
        ("Acme Pvt. Ltd.", "ACME PVT LTD", True),
        ("Pipe 1.5 inch", "Pipe 15 inch", False),
        ("Carton 300", "Carton 400", False),
        ("कीमा", "कमी", False),
    ],
)
def test_only_really_equal_names_are_equal(one, other, same):
    assert (same_text(one) == same_text(other)) is same


# ---- working with them ----------------------------------------------------------------------
def test_bills_are_checked_against_the_companys_own_orders_and_the_agent_learns(loaded):
    state = loaded.get("/api/state").json()
    assert state["company"] and state["cases"] == [] and len(state["vendors"]) == 2
    assert send(loaded, number="A1")["status"] == "STRAIGHT_THROUGH"

    for n in range(3):
        case = send(loaded, number=f"F{n}", freight=20, qty=5, on=f"2026-12-0{6 + n}")
        for exc in case["exception_cases"]:
            if exc["final"] is None:
                done = loaded.post(
                    f"/api/cases/{case['invoice_id']}/resolve",
                    json={"exception_type": exc["type"], "resolution": "APPROVE", "note": "agreed"},
                )
                assert done.status_code == 200
    last = send(loaded, number="F9", freight=20, qty=5, on="2026-12-12")
    assert last["status"] == "AUTO_RESOLVED"
    assert last["exception_cases"][0]["compare"]["off"]["outcome"] == "ESCALATED"


def test_an_overcharge_and_goods_that_never_came_are_caught(loaded):
    over = send(loaded, number="B1", rate=44)
    assert [e["type"] for e in over["exception_cases"]] == ["PRICE_VARIANCE"]
    assert "contract v1" in over["exception_cases"][0]["summary"]
    much = send(loaded, number="B2", qty=95)
    assert [e["type"] for e in much["exception_cases"]] == ["QTY_MISMATCH"]
    other = send(loaded, number="B3", item="Carton box 400")
    assert "QTY_MISMATCH" in [e["type"] for e in other["exception_cases"]]


def test_without_a_contract_the_price_is_checked_against_the_order(own):
    answer = own.post("/api/company", json=files(v=VENDORS, o=ORDERS)).json()
    assert any("no contract" in note for note in answer["notes"])
    [exc] = send(own, number="B1", rate=44)["exception_cases"]
    assert exc["type"] == "PRICE_VARIANCE" and "above order prices" in exc["summary"]


def test_a_later_file_adds_and_forgets_nothing(loaded):
    send(loaded, number="A1")
    more = ORDERS.split("\n")[0] + "\nP3,Acme Boxes,03-12-2026,Tape,3919,9,30,18,9\n"
    newer = CONTRACTS.replace("1-4-2026", "10-12-2026").replace(",no", ",yes")
    answer = loaded.post("/api/company", json=files(o=more, c=newer))
    assert answer.json()["orders"] == 3 and answer.json()["contracts"] == 2
    assert len(loaded.get("/api/state").json()["cases"]) == 1
    assert send(loaded, number="a1 ")["exception_cases"][0]["type"] == "DUPLICATE"
    assert send(loaded, number="A2", on="2026-12-05")["contract_version"] == 1
    assert send(loaded, number="A3", on="2026-12-11")["contract_version"] == 2


def test_the_past_of_a_contract_cannot_be_rewritten(loaded):
    assert loaded.post("/api/company", json=files(c=CONTRACTS)).json()["contracts"] == 1  # same
    changed = loaded.post("/api/company", json=files(c=CONTRACTS.replace(",40,", ",55,")))
    assert changed.status_code == 422 and "later From date" in changed.json()["detail"]
    assert len(bench_of(loaded).world.contracts) == 1


def test_a_bad_file_changes_nothing(loaded):
    send(loaded, number="A1")
    bad = loaded.post("/api/company", json=files(o=ORDERS.replace(",40,", ",x,")))
    assert bad.status_code == 422
    assert len(loaded.get("/api/state").json()["cases"]) == 1


def test_starting_over_brings_the_demo_back(loaded):
    loaded.post("/api/reset", json={})
    state = loaded.get("/api/state").json()
    assert not state["company"] and state["total"] > 100 and len(state["vendors"]) > 2


def test_bills_dated_far_ahead_are_refused(loaded):
    far = (date.today() + timedelta(days=60)).isoformat()
    assert loaded.post("/api/invoices/confirm", json=bill("A1", on=far)).status_code == 422


TALLY = """Tax Invoice
Acme Boxes                Invoice No.  EP/26-27/88    Dated  5-Dec-26
GSTIN/UIN: 36AAACE1234F1Z5  Buyer's Order No.  P1  Dated  1-Dec-26
1   Carton box    48191010   18 %   10 nos   40.00  nos  400.00
Total   472.00
"""


def test_a_bill_in_another_layout_becomes_a_form_with_what_is_certain(loaded):
    answer = loaded.post("/api/invoices/upload", content=TALLY.encode()).json()["reading"]
    fields = answer["fields"]
    assert fields["vendor_name"] == "Acme Boxes" and fields["vendor_gstin"] == "36AAACE1234F1Z5"
    assert (fields["po_number"], fields["invoice_number"]) == ("P1", "EP/26-27/88")
    assert fields["invoice_date"] == "2026-12-05" and "invoice_date" in answer["doubts"]
    [line] = fields["lines"]
    assert line["description"] == "Carton box"
    assert (line["qty"], line["unit_price"], line["gst_rate"]) == (10, 40, 18)
    assert "lines" in answer["doubts"] and "amounts" in answer["doubts"]


def test_items_that_cannot_be_read_are_never_filled_in_for_you(loaded):
    text = TALLY.replace("400.00", "4O0.0O")
    answer = loaded.post("/api/invoices/upload", content=text.encode()).json()["reading"]
    [line] = answer["fields"]["lines"]
    assert line["description"] == "Carton box"
    assert line["qty"] == line["unit_price"] == line["gst_rate"] == ""


def test_a_bill_without_an_order_number_can_be_typed_in(loaded):
    text = TALLY.replace("P1", "by phone")
    answer = loaded.post("/api/invoices/upload", content=text.encode()).json()["reading"]
    assert "po_number" in answer["doubts"]


def test_an_earlier_date_does_not_bring_the_old_contract_back(own):
    later = CONTRACTS + "Acme Boxes,10-12-2026,Carton box,40,yes\n"
    own.post("/api/company", json=files(v=VENDORS, o=ORDERS, c=later))
    for n in range(4):
        case = send(own, number=f"F{n}", freight=20, qty=5, on=f"2026-12-0{2 + n}")
        answer = {"exception_type": "FREIGHT_CHARGE", "resolution": "APPROVE", "note": "agreed"}
        own.post(f"/api/cases/{case['invoice_id']}/resolve", json=answer)
    honest = send(own, number="G1", freight=20, qty=5, on="2026-12-06")
    assert honest["status"] == "AUTO_RESOLVED"  # nothing newer is known yet
    send(own, number="G2", freight=20, qty=5, on="2026-12-15")
    backdated = send(own, number="G3", freight=20, qty=5, on="2026-12-07")
    assert backdated["status"] == "NEEDS_REVIEW" and "BACKDATED" in backdated["flags"]
    decision = backdated["exception_cases"][0]["decision"]
    assert "10-12-2026" in decision["reasons"][-1] and decision["recommended"] is None


# ---- who may, and hostile files -------------------------------------------------------------
def test_the_shared_demo_refuses_company_data(client):
    answer = client.post("/api/company", json=files(v=VENDORS, o=ORDERS))
    assert answer.status_code == 403 and "shared by everyone" in answer.json()["detail"]
    assert client.get("/api/company/template.xlsx").status_code == 200
    assert not client.get("/api/state").json()["company"]


def packed(size: int) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", b"0" * size)
    return out.getvalue()


def with_entities() -> bytes:
    """The example file, with a "billion laughs" bomb where its text should be."""
    out = io.BytesIO()
    bomb = '<!DOCTYPE x [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;">]><workbook>&b;</workbook>'
    with zipfile.ZipFile(io.BytesIO(template())) as good, zipfile.ZipFile(out, "w") as bad:
        for name in good.namelist():
            bad.writestr(name, bomb if name == "xl/workbook.xml" else good.read(name))
    return out.getvalue()


@pytest.mark.parametrize(
    "content",
    [
        packed(70 * 1024 * 1024),
        with_entities(),
        b"PK\x03\x04junk",
        b"\xd0\xcf\x11\xe0old",
        b"a\x00b",
    ],
    ids=["bomb", "entities", "damaged", "old-excel", "binary"],
)
def test_hostile_and_damaged_files_get_a_plain_answer(own, content):
    answer = own.post("/api/company", json=files(x=content))
    assert answer.status_code == 422 and answer.json()["detail"].startswith("x: ")
    assert not own.get("/api/state").json()["company"]


def test_too_many_rows_and_bad_base64_are_refused(own):
    with pytest.raises(TableError, match="more than"):
        read_csv(b"a,b\n" * 20_002)
    assert (
        own.post("/api/company", json={"files": [{"name": "x", "content": "%%"}]}).status_code
        == 422
    )


def test_formulas_and_hidden_sheets_do_not_slip_through():
    book = load_workbook(io.BytesIO(template()))
    book["Contracts"].sheet_state = "hidden"
    book["Orders"]["F2"] = "=1+1"  # never calculated, so there is no number to trust
    book["Past bills"].sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    sheets = [Table(n, r) for n, r in reader.read_tables(out.getvalue())]
    assert [t.name for t in sheets] == ["Vendors", "Orders"]
    with pytest.raises(CompanyDataError, match="row 2: Quantity is empty"):
        read_company(sheets)


@pytest.mark.parametrize("host", ["evil.example", "localhost.evil.example", "", "[::1"])
def test_another_website_cannot_reach_a_private_desk(own, host):
    """DNS rebinding: evil.example made to point at this computer."""
    assert own.get("/api/state", headers={"host": host}).status_code == 403
    assert own.get("/api/state", headers={"host": "127.0.0.1:8000"}).status_code == 200


def test_a_very_long_order_loads_quickly(own):
    rows = "".join(f"P1,Acme Boxes,01-12-2026,Item {n},4819,1,1,18,1\n" for n in range(19_000))
    began = time.monotonic()
    company(orders=ORDERS.split("\n")[0] + "\n" + rows)
    assert time.monotonic() - began < 5
