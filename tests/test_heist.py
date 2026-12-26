"""Rob the Agent: the attacks are real, the lessons stick, and honest invoices are unharmed."""

from __future__ import annotations

import os
import re
from datetime import datetime

import pytest
from conftest import TODAY, make_books, make_invoice
from fastapi.testclient import TestClient

from clearledger.agent.case import CaseFile, CaseStatus
from clearledger.agent.immunity import Antibody, SignalKind
from clearledger.agent.service import ApAgent
from clearledger.api import app as api_module
from clearledger.api.heist_views import plain_reasons
from clearledger.cli import load_env_file
from clearledger.domain.models import Resolution
from clearledger.eval.redteam import run_redteam
from clearledger.memory.base import Reflection
from clearledger.memory.layered import LayeredMemory
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.heist import TRICKS, Arena


@pytest.fixture
def arena(world) -> Arena:
    return Arena(world)


@pytest.mark.parametrize(
    ("trick", "first", "second", "signal"),
    [
        ("inside_job", "V06", "V02", SignalKind.ONE_PERSON_TRUST),
        ("gang", "V03", "V02", SignalKind.AMOUNT_LEAP),
        ("long_con", "V04", "V02", SignalKind.AMOUNT_LEAP),
        ("impostor", "V05", "V05", SignalKind.UNKNOWN_IDENTITY),
    ],
)
def test_a_trick_works_once_then_never_again(arena, trick, first, second, signal):
    theft = arena.attack(trick, first)
    assert theft.got_through["clearledger"], "the hole must be real, or the demo is staged"
    assert signal in [a.kind for a in arena.report(theft.id)]
    again = arena.attack(trick, second)
    assert again.alarmed and not again.got_through["clearledger"]
    assert theft.stolen("clearledger") > 0  # reporting does not rewrite the score


@pytest.mark.parametrize("learned_from", ["inside_job", "gang", "long_con"])
def test_one_poisoning_lesson_covers_the_others(arena, learned_from):
    arena.report(arena.attack(learned_from, "V06").id)
    for trick in ("inside_job", "gang", "long_con"):
        assert not arena.attack(trick, "V07").got_through["clearledger"]


def test_unreported_theft_teaches_nothing(arena):
    arena.attack("inside_job", "V06")
    assert arena.attack("inside_job", "V02").got_through["clearledger"]


@pytest.mark.parametrize(("trick", "vendor"), [("price_hike", "V02"), ("stowaway", "V01")])
def test_guardrails_alone_stop_these(arena, trick, vendor):
    attempt = arena.attack(trick, vendor)
    assert attempt.got_through == {"naive": True, "clearledger": False}
    assert not attempt.alarmed


def test_a_renumbered_copy_is_stopped_by_matching_alone(arena):
    """No memory needed: the goods on that order are already billed."""
    attempt = arena.attack("echo", "V07")
    assert attempt.got_through == {"naive": False, "clearledger": False}
    assert "already billed" in attempt.cases["clearledger"].exceptions[0].exception.summary


def test_reporting_removes_the_planted_precedents(arena):
    theft = arena.attack("inside_job", "V06")
    arena.report(theft.id)
    agent = arena.sims["clearledger"].agent
    invoice = arena._order("V06").model_copy(update={"freight": 500.0})
    assert agent.process(invoice).exceptions[0].decision.flags == ["NOVEL"]


def test_reporting_keeps_honest_precedents(arena):
    """After a fake-GSTIN theft, the vendor's real branch GSTIN is still approved."""
    arena.report(arena.attack("impostor", "V05").id)
    sim = arena.sims["clearledger"]
    real = next(
        c.invoice for c in reversed(sim.cases) if c.vendor.id == "V05" and c.exceptions
    ).vendor_gstin
    invoice = arena._order("V05").model_copy(update={"vendor_gstin": real})
    assert sim.agent.process(invoice).status is CaseStatus.AUTO_RESOLVED


def test_blocked_inside_job_leaves_no_poison(arena):
    arena.report(arena.attack("inside_job", "V06").id)
    for _ in range(3):  # new stolen login each time, same vendor
        assert not arena.attack("inside_job", "V02").got_through["clearledger"]


def branch_agent() -> tuple[ApAgent, LocalMemory, CaseFile]:
    """An agent that learned to accept one branch GSTIN, then waved a made-up one through."""
    memory = LocalMemory()
    agent = ApAgent(memory, make_books(received=1000))
    for n, clerk in enumerate(("Asha", "Bala", "Chitra")):
        case = agent.process(make_invoice(number=f"INV-{n}", gstin="27AAXYT1234A1Z5"))
        if case.exceptions[0].open:
            agent.resolve(
                case, case.exceptions[0], Resolution.APPROVE, by=clerk, note="branch", on=TODAY
            )
    fake = agent.process(make_invoice(number="INV-FAKE", gstin="07ZZZZZ9999Z1Z9"))
    assert fake.cleared
    return agent, memory, fake


def test_antibody_recall_failure_asks_a_human():
    agent, memory, _ = branch_agent()
    recall = memory.recall

    def antibodies_down(**kw):
        if "antibody" in kw["tags"]:
            raise ConnectionError("secret-host:443 refused")
        return recall(**kw)

    memory.recall = antibodies_down
    case = agent.process(make_invoice(number="INV-FAKE-2", gstin="09ZZZZZ9999Z1Z9"))
    assert case.status is CaseStatus.NEEDS_REVIEW
    assert case.exceptions[0].decision.flags == ["MEMORY_DOWN"]
    assert "secret-host" not in str(case.exceptions[0].decision.reasons)


def test_failed_report_can_be_retried():
    agent, memory, case = branch_agent()
    retain_many, memory.retain_many = memory.retain_many, None
    with pytest.raises(TypeError):
        agent.report_fraud(case, by="Audit", on=TODAY)
    assert case.cleared
    memory.retain_many = retain_many
    assert agent.report_fraud(case, by="Audit", on=TODAY)


def test_benchmark_learns_without_hurting_honest_vendors(world):
    results = run_redteam(world)
    agents, honest = results["agents"], results["honest_replay"]
    assert agents["immune"]["wave_1"]["successful"] == 2  # one per hole
    assert agents["immune"]["wave_2"]["successful"] == 0
    assert agents["clearledger"]["wave_2"]["successful"] > 10
    assert honest["all_antibodies_armed"]["alarms"] == 0
    assert (
        honest["all_antibodies_armed"]["automation_rate"]
        == honest["without_antibodies"]["automation_rate"]
    )


def test_api_flow(monkeypatch):
    from clearledger.api import app as api
    from clearledger.config import Settings

    monkeypatch.setenv("CLEARLEDGER_MEMORY", "local")
    monkeypatch.setattr(api, "settings", Settings.from_env())
    monkeypatch.setattr(api, "_bench", None)
    client = TestClient(api.app)
    client.post("/api/heist/reset", json={})
    assert client.get("/heist").status_code == 200
    body = {"trick": "impostor", "vendor_id": "V05"}
    state = client.post("/api/heist/attack", json=body).json()
    assert state["stolen"]["clearledger"] > 0
    state = client.post("/api/heist/attempts/1/report", json={}).json()
    assert len(state["antibodies"]) == 1
    assert client.post("/api/heist/vaccinate", json={}).json()["memory"] == "local"
    assert (
        client.post("/api/heist/attack", json={"trick": "x", "vendor_id": "V07"}).status_code == 422
    )
    assert client.post("/api/heist/attempts/9/report", json={}).status_code == 404

    # the workbench's own memory now holds the lesson
    memory = api.bench().sim.memory
    assert len(memory.recall(query="?", tags=["antibody"], as_of=datetime(2030, 1, 1))) == 1
    case_id = client.post("/api/step", json={"count": 1}).json()["processed"][0]["invoice_id"]
    case = api.bench().sim.case(case_id)
    if not case.cleared:
        assert client.post(f"/api/cases/{case_id}/report-fraud", json={}).status_code == 409


def test_arena_learns_in_the_live_store_and_history_cannot_undo_healing(world):
    live = LocalMemory()
    arena = Arena(world, live=live)
    assert not live._docs, "history stays local"
    theft = arena.attack("impostor", "V05")
    assert theft.got_through["clearledger"], "local history still counts as precedent"
    arena.report(theft.id)
    kinds = {h.metadata["kind"] for h, _ in live._docs.values()}
    assert kinds == {"antibody", "quarantined"}
    assert arena.attack("impostor", "V05").alarmed


def test_rewritten_history_stays_hidden_when_live_recall_misses_it():
    history, live = LocalMemory(), LocalMemory()
    doc = {
        "document_id": "d1",
        "tags": ["vendor:V1"],
        "metadata": {"kind": "resolution"},
        "timestamp": datetime(2026, 10, 1),
        "context": "",
    }
    history.retain(content="old", **doc)
    memory = LayeredMemory(history, live)
    query = {"query": "?", "tags": ["vendor:V1"], "as_of": datetime(2026, 10, 2)}
    assert [h.text for h in memory.recall(**query)] == ["old"]
    memory.retain(content="new", **doc)
    live._docs.clear()
    assert memory.recall(**query) == []


def test_env_file_does_not_override_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CL_TEST_A", "shell")
    monkeypatch.setenv("CL_TEST_B", "x")
    monkeypatch.delenv("CL_TEST_B")
    path = tmp_path / ".env"
    path.write_text("# note\nCL_TEST_A=file\nCL_TEST_B='two'\n")
    load_env_file(path)
    assert (os.environ["CL_TEST_A"], os.environ["CL_TEST_B"]) == ("shell", "two")


@pytest.mark.parametrize("trick", ["inside_job", "gang", "long_con"])
def test_planted_approvals_are_stored_in_one_call(world, trick):
    live = LocalMemory()
    batches = []
    store = live.retain_many
    live.retain_many = lambda items: (batches.append(len(items)), store(items))
    arena = Arena(world, live=live)
    theft = arena.attack(trick, "V06")
    assert batches == [len(theft.prelude)]
    assert theft.got_through["clearledger"]
    arena.report(theft.id)
    assert len(batches) == 2  # healing and antibodies together


def test_memory_explains_a_theft_once_and_only_from_confirmed_frauds(world):
    live = LocalMemory()
    asked = []
    live.reflect = lambda **kw: (asked.append(kw), Reflection(text="They used a stolen login."))[1]
    arena = Arena(world, live=live)
    theft = arena.attack("inside_job", "V06")
    assert arena.explain(theft.id) is None and not asked, "nothing to explain before the report"
    arena.report(theft.id)
    assert arena.explain(theft.id) == arena.explain(theft.id) == "They used a stolen login."
    [question] = asked
    assert question["tags"] == ["antibody"]
    assert theft.invoice.invoice_number in question["query"]


def test_offline_explanation_names_earlier_thefts(arena):
    first = arena.attack("impostor", "V05")
    arena.report(first.id)
    assert "Earlier" not in arena.explain(first.id)
    second = arena.attack("inside_job", "V06")
    arena.report(second.id)
    assert "Earlier thefts: Deccan Cold Chain Logistics" in arena.explain(second.id)


def test_the_game_speaks_plainly(arena):
    """No statistics or internal codes, whatever the player tries."""
    for trick in TRICKS.values():
        for vendor_id in trick.vendors:
            attempt = arena.attack(trick.id, vendor_id)
            arena.report(attempt.id)
            for name, case in attempt.cases.items():
                reasons = plain_reasons(case, got_through=attempt.got_through[name])
                assert reasons, (trick.id, vendor_id, name)
                assert not re.search(r"weighted|evidence|precedent|[A-Z]+_[A-Z]+", str(reasons))


def test_explain_endpoint_survives_a_memory_outage(monkeypatch):
    client = TestClient(api_module.app)
    client.post("/api/heist/reset", json={})
    client.post("/api/heist/attack", json={"trick": "impostor", "vendor_id": "V05"})
    client.post("/api/heist/attempts/1/report", json={})

    def down(*_, **__):
        raise ConnectionError("down")

    with monkeypatch.context() as patch:
        patch.setattr(LocalMemory, "reflect", down)
        assert client.post("/api/heist/attempts/1/explain", json={}).status_code == 502
    state = client.post("/api/heist/attempts/1/explain", json={}).json()
    assert state["attempts"][0]["explanation"]
    assert client.post("/api/heist/attempts/9/explain", json={}).status_code == 404


def test_antibodies_record_whether_the_fraud_was_paid(arena):
    """Memory once told visitors that a theft "was caught" when it had been approved."""
    theft = arena.attack("inside_job", "V06")
    assert all("approved it" in a.content() for a in arena.report(theft.id))
    arena.attack("inside_job", "V02")
    docs = arena.sims["clearledger"].memory._docs.values()
    antibodies = [Antibody.from_metadata(h.metadata) for h, _ in docs]
    stopped = [a for a in antibodies if a and a.vendor_name.startswith("Godavari")]
    assert stopped and all("refused it" in a.content() for a in stopped)
