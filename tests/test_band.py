"""The Band bridge against a fake Band Agent API: escalate -> human replies -> agent learns."""

from __future__ import annotations

import json

import httpx
import pytest

from clearledger.agent.service import CaseStatus
from clearledger.domain.models import Resolution
from clearledger.integrations.band import ROOM_TITLE, BandBridge, BandClient
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.session import Simulation

AGENT = {"id": "agent-1", "handle": "clearledger", "name": "ClearLedger", "owner_uuid": "user-1"}
HUMAN = {"id": "user-1", "handle": "priya", "name": "Priya", "type": "User"}


class FakeBand:
    """Just enough of the Band Agent API, with the validation rules that matter."""

    def __init__(self, existing_room: bool = False) -> None:
        self.chats = [{"id": "room-9", "title": ROOM_TITLE}] if existing_room else []
        self.members: dict[str, list[dict]] = {c["id"]: [] for c in self.chats}
        self.sent: list[dict] = []
        self.inbox: list[dict] = []
        self.marks: list[tuple[str, str]] = []
        self.created = 0

    def reply(self, text: str, sender: str = "Priya") -> None:
        n = len(self.inbox) + len(self.marks) + 1
        self.inbox.append(
            {
                "id": f"m{n}",
                "content": f"@[[agent-1]] {text}",
                "sender_name": sender,
                "sender_type": "User",
            }
        )

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["x-api-key"] == "band_a_test"
        path, body = (
            req.url.path.removeprefix("/api/v1/agent"),
            (json.loads(req.content) if req.content else {}),
        )
        if path == "/me":
            return httpx.Response(200, json={"data": AGENT})
        if path == "/chats" and req.method == "GET":
            return httpx.Response(200, json={"data": self.chats})
        if path == "/chats" and req.method == "POST":
            assert "chat" in body  # a bare {} is a 422 on the real API
            self.created += 1
            chat = {"id": "room-1", "title": body["chat"]["title"]}
            self.chats.append(chat)
            self.members[chat["id"]] = []
            return httpx.Response(201, json={"data": chat})
        room = path.split("/")[2]
        if path.endswith("/participants") and req.method == "GET":
            return httpx.Response(200, json={"data": self.members[room]})
        if path.endswith("/participants"):
            assert body["participant"]["participant_id"] == "user-1"
            self.members[room].append(HUMAN)
            return httpx.Response(201, json={"data": HUMAN})
        if path.endswith("/messages") and req.method == "POST":
            msg = body["message"]
            assert msg["mentions"], "Band rejects messages without a mention"
            assert msg["content"].startswith("@priya ")
            assert msg["content"].count("@") == 1, "any other @handle shows up as @Unknown in Band"
            assert HUMAN in self.members[room], "mentioned_participant_not_in_room"
            self.sent.append(msg)
            return httpx.Response(201, json={"data": {"id": "x", "success": True}})
        if path.endswith("/context"):
            mine = [
                {"sender_id": "agent-1", "content": f"@[[user-1]] {m['content']}"}
                for m in self.sent
            ]
            return httpx.Response(200, json={"data": mine[::-1]})
        if path.endswith("/messages/next"):
            if not self.inbox:
                return httpx.Response(204)
            return httpx.Response(200, json={"data": self.inbox.pop(0)})
        if path.split("/")[-1] in {"processing", "processed", "failed"}:
            self.marks.append((path.split("/")[-2], path.split("/")[-1]))
            return httpx.Response(200, json={"data": {"status": path.split("/")[-1]}})
        return httpx.Response(404)


def _bridge(fake: FakeBand, apply=None) -> BandBridge:
    client = BandClient(
        "band_a_test",
        "https://app.band.ai/api/v1/agent",
        transport=httpx.MockTransport(fake.handler),
    )
    bridge = BandBridge(client, apply=apply or (lambda *a: None))
    bridge.connect()
    return bridge


def _first_review(world) -> Simulation:
    sim = Simulation(world, LocalMemory())
    while True:
        case = sim.step(autopilot=False)
        if case.status is CaseStatus.NEEDS_REVIEW:
            return sim


def test_connect_creates_the_room_once_and_invites_the_owner():
    fake = FakeBand()
    bridge = _bridge(fake)
    assert bridge.ready and bridge.chat_id == "room-1" and fake.created == 1
    assert fake.members["room-1"] == [HUMAN]
    again = _bridge(fake)  # restart: reuses the room, does not invite twice
    assert again.chat_id == "room-1" and fake.created == 1 and len(fake.members["room-1"]) == 1


def test_bad_key_leaves_the_workbench_working():
    client = BandClient("bad", transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    bridge = BandBridge(client, apply=lambda *a: None)
    bridge.connect()
    assert bridge.status == "error" and "401" in bridge.error
    assert bridge.escalate(object()) == [] and bridge.poll_once() == 0


def test_reply_in_band_resolves_the_case_and_is_learned(world):
    sim = _first_review(world)
    case = sim.cases[-1]
    fake = FakeBand(existing_room=True)
    bridge = _bridge(fake, apply=sim.human_resolve)
    refs = bridge.escalate(case)
    assert refs == list(range(1, len(case.exceptions) + 1))
    assert case.vendor.name in fake.sent[0]["content"] and "#1" in fake.sent[0]["content"]
    assert bridge.escalate(case) == []  # never posted twice

    exc_type = bridge.tickets[1].exception_type
    before = len(sim.memory._docs)
    fake.reply("approve #1 contract allows it, confirmed with the vendor")
    assert bridge.poll_once() == 1

    exc = case.find(exc_type)
    assert exc.final is Resolution.APPROVE and exc.resolved_by == "Priya (via Band)"
    assert "contract allows it" in exc.note
    assert len(sim.memory._docs) == before + 1  # the decision went into memory
    assert "Learned" in fake.sent[-1]["content"]
    assert fake.marks[-2:] == [("m1", "processing"), ("m1", "processed")]


@pytest.mark.parametrize(
    ("reply", "expect"),
    [
        ("approve #1", "add the reason"),
        ("looks fine to me", "did not understand"),
        ("approve #42 because", "no case #42"),
    ],
)
def test_unclear_replies_get_a_helpful_answer_and_change_nothing(world, reply, expect):
    sim = _first_review(world)
    applied = []
    fake = FakeBand(existing_room=True)
    bridge = _bridge(fake, apply=lambda *a: applied.append(a))
    bridge.escalate(sim.cases[-1])
    fake.reply(reply)
    bridge.poll_once()
    assert applied == [] and expect in fake.sent[-1]["content"]


def test_single_open_case_needs_no_number_and_workbench_decisions_close_tickets(world):
    sim = _first_review(world)
    case = sim.cases[-1]
    fake = FakeBand(existing_room=True)
    applied = []
    bridge = _bridge(fake, apply=lambda *a: applied.append(a))
    bridge.escalate(case)
    for t in list(bridge.tickets.values())[1:]:
        bridge.closed_elsewhere(t.invoice_id, t.exception_type, "Priya Sharma")
    fake.reply("dispute: freight is not in the contract")
    bridge.poll_once()
    assert applied and applied[0][2] is Resolution.DISPUTE
    bridge.restarted()  # nothing open any more: stays quiet
    assert "restarted" not in fake.sent[-1]["content"]


def test_workbench_sends_escalations_and_reports_band_status(monkeypatch):
    from fastapi.testclient import TestClient

    from clearledger.api import app as m
    from clearledger.config import Settings

    monkeypatch.setattr(
        m, "settings", Settings(**{**m.settings.__dict__, "memory_backend": "local"})
    )
    monkeypatch.setattr(m, "_bench", None)
    client = TestClient(m.app)
    wb = m.bench()
    fake = FakeBand()
    wb.band = _bridge(fake, apply=wb._apply_from_band)
    flush = lambda: wb.band._out.submit(lambda: None).result()  # noqa: E731

    case = None
    while case is None or case["status"] != "NEEDS_REVIEW":
        case = client.post("/api/step", json={"count": 1}).json()["processed"][0]
    flush()
    assert fake.sent and case["invoice_number"] in fake.sent[0]["content"]
    band = client.get("/api/state").json()["band"]
    assert band["status"] == "connected" and band["open"] and band["human"] == "Priya"

    for exc in case["exceptions"]:
        client.post(
            f"/api/cases/{case['invoice_id']}/resolve",
            json={"exception_type": exc, "resolution": "APPROVE", "note": "checked"},
        )
    flush()
    assert "decided in the workbench" in fake.sent[-1]["content"]
    assert client.get("/api/state").json()["band"]["open"] == []


def test_band_style_handles_with_a_slash_are_understood(world):
    sim = _first_review(world)
    applied = []
    fake = FakeBand(existing_room=True)
    bridge = _bridge(fake, apply=lambda *a: applied.append(a))
    bridge.escalate(sim.cases[-1])
    fake.inbox.append(
        {
            "id": "h1",
            "sender_name": "Rahul",
            "sender_type": "User",
            "content": "@rahulkalakoti6/clearledger hold #1 waiting for the GRN",
        }
    )
    bridge.poll_once()
    assert applied and applied[0][2] is Resolution.HOLD and applied[0][4] == "waiting for the GRN"


def test_numbering_continues_after_a_restart(world):
    sim = _first_review(world)
    fake = FakeBand(existing_room=True)
    _bridge(fake).escalate(sim.cases[-1])
    first = len(fake.sent)
    restarted = _bridge(fake)  # new process, same room
    sim2 = _first_review(world)
    assert restarted.escalate(sim2.cases[-1])[0] == first + 1
