"""The test on bills a company has already dealt with: reading them, the replay, the report."""

from __future__ import annotations

import time

import pytest
from conftest import bench_of, offline
from fastapi.testclient import TestClient
from test_company import CONTRACTS, ORDERS, VENDORS, company, files, send

from clearledger.api.app import create_app
from clearledger.api.past_views import report_view
from clearledger.data import reader
from clearledger.data.company import CompanyDataError, read_company
from clearledger.data.company_template import example_tables, template
from clearledger.data.tables import Table
from clearledger.eval.past_bills import try_on_past_bills

HEAD = "Bill number,Vendor,Bill date,Order number,Item,Quantity,Rate,GST %,Delivery charge,Decision,Reason\n"  # noqa: E501
MANY = ORDERS.replace(
    "P1,Acme Boxes,01-12-2026,Carton box,4819,100,40,18%,100",
    "P1,Acme Boxes,01-12-2026,Carton box,4819,9000,40,18%,9000",
)  # noqa: E501


def row(
    number,
    *,
    on="05-12-2026",
    order="P1",
    item="Carton box",
    qty=10,
    rate=40,
    gst=18,
    delivery="",
    did="Paid",
    why="",
):  # noqa: E501
    return f"{number},Acme Boxes,{on},{order},{item},{qty},{rate},{gst},{delivery},{did},{why}\n"


def tested(*rows: str, orders=MANY, contracts=CONTRACTS):
    read = company(("past.csv", HEAD + "".join(rows)), ("c.csv", contracts), orders=orders)
    return try_on_past_bills(read.world, read.past)


def report(*rows: str, **kw) -> dict:
    return report_view(tested(*rows, **kw))


def refused(text: str, **kw) -> str:
    with pytest.raises(CompanyDataError) as err:
        company(("past.csv", text), **kw)
    return str(err.value)


@pytest.fixture
def own() -> TestClient:
    app = create_app(offline(own_data=True))
    return TestClient(app, base_url="http://localhost:8000", raise_server_exceptions=False)


HABIT = [row(f"D{n}", on=f"{5 + n:02}-12-2026", delivery=20, why="agreed") for n in range(6)]


# ---- the replay -----------------------------------------------------------------------------
def test_it_learns_a_habit_from_what_people_decided():
    r = report(*HABIT)
    assert (r["problems"], r["alone"], r["alone_same"], r["asked"]) == (6, 3, 3, 3)
    assert r["halves"] == [{"problems": 3, "alone": 0}, {"problems": 3, "alone": 3}]
    assert r["lessons"] == 6
    assert r["few"]  # six problems prove nothing, and the page says so


def test_it_learns_from_people_and_not_from_itself():
    lessons = tested(*HABIT).lessons
    assert len(lessons) == 6 and not any(lesson.by_agent for lesson in lessons)


def test_a_different_answer_is_shown_and_not_counted_as_right():
    changed = row("D9", on="20-12-2026", delivery=20, did="Rejected", why="we complained")
    r = report(*HABIT, changed)
    assert (r["alone"], r["alone_same"]) == (4, 3)
    [different] = r["different"]
    assert (different["decision"], different["agent"]) == ("DISPUTE", "APPROVE")


def test_a_bill_never_sees_what_was_decided_later():
    r = report(*reversed(HABIT))  # the order in the file does not matter
    assert r["alone"] == 3 and r["first_day"] == "2026-12-05"


def test_a_bill_paid_twice_is_found_and_teaches_nothing():
    for second in (row("A1"), row("A1", on="19-12-2026")):  # typed twice, and sent again
        result = tested(row("A1"), second)
        [look] = report_view(result)["look"]
        assert (look["type"], look["count"], look["amount"]) == ("DUPLICATE", 1, 472.0)
        assert result.lessons == [] and report_view(result)["different"] == []


def test_two_items_on_one_bill_are_not_a_bill_paid_twice():
    orders = MANY + "P1,Acme Boxes,01-12-2026,Tape,3919,50,30,18,50\n"
    r = report(row("A1"), row("A1", item="Tape", rate=30), orders=orders)
    assert (r["bills"], r["problems"]) == (1, 0)


def test_an_overcharge_that_was_paid_is_worth_a_look():
    r = report(row("A1", rate=44))
    assert [(g["type"], g["amount"]) for g in r["look"]] == [("PRICE_VARIANCE", 40.0)]
    assert not report(row("A1", rate=44, did="Disputed"))["look"]
    assert not report(*HABIT)["look"]  # an agreed delivery charge is not an overcharge


def test_what_the_checks_could_not_see_is_admitted():
    r = report(row("A1", did="Held", why="arrived broken"))
    assert (r["unseen_count"], r["problems"], r["clean"]) == (1, 0, 0)
    assert r["unseen"][0]["reason"] == "arrived broken"


def test_one_no_for_two_problems_is_not_guessed():
    result = tested(row("A1", rate=44, delivery=20, did="Disputed"))
    assert len(result.unclear) == 1 and not result.lessons and not result.problems


def test_a_refused_bill_may_be_replaced_by_a_corrected_one():
    limited = MANY.replace("9000", "10")
    r = report(row("A1", rate=44, did="Disputed"), row("A2", on="09-12-2026"), orders=limited)
    assert r["problems"] == 1


def test_bills_without_an_order_are_checked_for_what_can_be_checked():
    r = report(
        row("A1", order="", rate=44), row("A2", order=""), row("A2", order="", on="09-12-2026")
    )
    assert r["without_order"] == 3
    assert {g["type"] for g in r["look"]} == {"PRICE_VARIANCE", "DUPLICATE"}


def test_two_thousand_bills_take_seconds():
    rows = [row(f"B{n}", on=f"{1 + n % 28:02}-12-2026", qty=1, delivery=20) for n in range(2000)]
    began = time.monotonic()
    assert report(*rows)["bills"] == 2000
    assert time.monotonic() - began < 15
    assert "limit is 2,000" in refused(HEAD + "".join(rows) + row("X"), orders=MANY)


# ---- reading them ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad, expect",
    [
        (row("A1", did="maybe"), "Decision “maybe” is not known"),
        (row("A1", did=""), "Decision is empty"),
        (row("A1", order="P7"), "Order P7 is not in the order list"),
        (row("A1", order="P2"), "Order P2 belongs to another vendor"),
        (row("A1", on="01-11-2026"), "dated before its order"),
        (row("A1", qty="x"), "Quantity “x” is not a number"),
        (row("A1", delivery=5) + row("A1", item="Tape", delivery=6), "must be the same on every"),
        (row("A1") + row("A1", item="Tape", did="Held"), "have different decisions"),
    ],
)
def test_a_wrong_row_is_named(bad, expect):
    message = refused(HEAD + bad)
    assert expect in message and "past.csv, row 2" in message


def test_a_bill_list_without_decisions_is_not_taken_for_orders():
    lines = "Bill no,Vendor,Date,Order number,Item,Qty,Rate,GST %\nA1,Acme Boxes,05-12-2026,P1,Carton box,1,40,18\n"  # noqa: E501
    assert "missing: Decision" in refused(lines)


def test_nobody_can_pose_as_the_agent():
    head = HEAD.replace("Reason", "Reason,Decided by")
    line = row("A1", delivery=20).strip() + ",ClearLedger Agent\n"
    read = company(("p.csv", head + line), orders=MANY)
    assert read.past[0].by == "Your team"


def test_the_example_shows_every_part_of_the_report():
    in_file = read_company([Table(n, rows) for n, rows in reader.read_tables(template())])
    read = read_company(example_tables())
    assert in_file == read  # what the page shows is what the file gives
    r = report_view(try_on_past_bills(read.world, read.past))
    assert r["alone"] == 6 and r["alone_same"] == 5 and r["unseen_count"] == 1
    assert [g["type"] for g in r["look"]] == ["DUPLICATE", "PRICE_VARIANCE"]


# ---- on the desk ----------------------------------------------------------------------------
def sheets(*rows: str, **more) -> dict:
    return files(v=VENDORS, o=MANY, c=CONTRACTS, p=HEAD + "".join(rows)) | more


def test_the_test_changes_nothing_until_the_person_says_so(own):
    own.post("/api/step", json={"count": 3, "autopilot": True})
    answer = own.post("/api/company", json=sheets(*HABIT)).json()
    assert answer["report"]["alone"] == 3 and answer["can_start"]
    state = own.get("/api/state").json()
    assert not state["company"] and state["processed"] == 3


def test_starting_with_the_past_the_agent_knows_the_habit_at_once(own):
    assert own.post("/api/company", json=sheets(*HABIT, keep=True)).json()["learned"] == 6
    first = send(own, number="N1", freight=20, qty=10, on="2026-12-15")
    assert first["status"] == "AUTO_RESOLVED"
    again = send(own, number="d3", on="2026-12-16")  # billed before the program was started
    assert again["exception_cases"][0]["type"] == "DUPLICATE"


def test_loading_the_same_past_again_remembers_nothing_twice(own):
    for _ in range(2):
        own.post("/api/company", json=sheets(*HABIT, keep=True))
    remembered = bench_of(own).sim.memory._docs
    assert sum(key.startswith("resolution:") for key in remembered) == 6


def test_a_demo_in_use_is_not_cleared_without_asking(own):
    own.post("/api/step", json={"count": 2, "autopilot": True})
    lists = files(v=VENDORS, o=ORDERS)
    assert "clears the demo" in own.post("/api/company", json=lists).json()["confirm"]
    assert not own.get("/api/state").json()["company"]
    assert own.post("/api/company", json=lists | {"keep": True}).json()["vendors"] == 2


def test_the_shared_demo_shows_the_example_and_refuses_real_bills(client):
    answer = client.get("/api/company/example-report").json()
    assert answer["example"] and answer["report"]["bills"] == 14
    assert client.post("/api/company", json=sheets(*HABIT)).status_code == 403
    assert client.get("/api/state").json()["processed"] == 0
