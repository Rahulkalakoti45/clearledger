"""End to end: the 90-day replay and the web API, both on the offline memory backend."""

from __future__ import annotations

import pytest

from clearledger.agent.modes import MODES
from clearledger.eval.replay import run_mode
from clearledger.memory.local_store import LocalMemory


@pytest.fixture(scope="module")
def reports(world):
    return {name: run_mode(world, mode, LocalMemory) for name, mode in MODES.items()}


def test_stateless_agent_cannot_automate_beyond_hard_rules(reports):
    assert reports["stateless"].automation_rate < 0.1


def test_memory_makes_the_agent_learn(reports):
    clearledger = reports["clearledger"]
    assert clearledger.automation_rate > 0.55
    assert clearledger.weeks[0].automation_rate < clearledger.weeks[-1].automation_rate


def test_clearledger_never_wrongly_approves_while_naive_memory_does(reports):
    assert reports["naive-memory"].wrong_auto_approvals > 0
    assert reports["clearledger"].wrong_auto_approvals == 0
    assert reports["clearledger"].auto_accuracy == 1.0


def test_api_flow_step_review_resolve(client):
    assert client.get("/api/state").json()["memory"] == "local"
    for _ in range(10):
        [case] = client.post("/api/step", json={"count": 1}).json()["processed"]
        if case["status"] == "NEEDS_REVIEW":
            break
    detail = client.get(f"/api/cases/{case['invoice_id']}").json()
    assert detail["read_by"] == "parser"
    exc = next(e for e in detail["exception_cases"] if e["final"] is None)
    resolved = client.post(
        f"/api/cases/{case['invoice_id']}/resolve",
        json={
            "exception_type": exc["type"],
            "resolution": "APPROVE",
            "note": "standing arrangement",
        },
    ).json()
    assert any(e["final"] == "APPROVE" for e in resolved["exception_cases"])
    assert client.get("/api/cases/nope").status_code == 404


def test_api_autopilot_fast_forward(client):
    out = client.post("/api/step", json={"count": 60, "autopilot": True}).json()
    assert len(out["processed"]) == 60
    assert client.get("/api/state").json()["needs_review"] == 0


def test_landing_and_workbench_pages_are_served(client):
    assert "learned once" in client.get("/").text
    assert 'id="inbox"' in client.get("/app").text


def test_site_icons_are_served(client):
    for path, kind in [
        ("/favicon.ico", "image/"),
        ("/apple-touch-icon.png", "image/png"),
        ("/static/favicon.svg", "image/svg"),
        ("/static/site.webmanifest", ""),
    ]:
        res = client.get(path)
        assert res.status_code == 200, path
        assert res.headers["content-type"].startswith(kind), path
    assert 'rel="apple-touch-icon"' in client.get("/").text


def test_every_bill_shows_what_other_ais_would_do(client):
    for _ in range(2):
        client.post("/api/step", json={"count": 28, "autopilot": True})
    learned = 0
    for case in client.get("/api/state").json()["cases"]:
        for exc in client.get(f"/api/cases/{case['invoice_id']}").json()["exception_cases"]:
            if exc["type"] == "DUPLICATE":  # a fixed rule: memory plays no part
                assert exc["compare"] is None
                continue
            assert exc["compare"]["off"] == {"outcome": "ESCALATED", "recommended": None}
            learned += exc["decision"]["outcome"] == "AUTO_RESOLVED"
    assert learned > 0
