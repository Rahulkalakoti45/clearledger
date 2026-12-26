"""Contract test for the Hindsight adapter: the calls it makes and how it maps results.

Uses the real client's response models, so a breaking change in `hindsight-client`
shows up here even without a running server.
"""

from __future__ import annotations

import threading
from datetime import datetime
from types import SimpleNamespace

from hindsight_client_api.models.recall_response import RecallResponse
from hindsight_client_api.models.recall_result import RecallResult

from clearledger.memory.hindsight_store import DIRECTIVES, HindsightMemory
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.session import Simulation


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name == "list_directives":
                return SimpleNamespace(items=[SimpleNamespace(name="cite-precedents")])
            if name == "recall":
                return RecallResponse(
                    results=[
                        RecallResult(
                            id="m1",
                            text="Priya approved freight",
                            type="experience",
                            document_id="resolution:X:FREIGHT_CHARGE",
                            tags=["vendor:V01"],
                            metadata={"kind": "resolution"},
                            occurred_start="2026-10-01T23:59:00",
                        )
                    ]
                )
            if name == "reflect":
                return SimpleNamespace(
                    text="They bill freight.",
                    based_on=SimpleNamespace(memories=[SimpleNamespace(id="m1")]),
                )
            return None

        return record


def test_bank_is_configured_with_mission_disposition_and_missing_directives():
    client = FakeClient()
    HindsightMemory(client, "bank").ensure_bank()
    names = [c[0] for c in client.calls]
    assert names[0] == "create_bank"
    assert client.calls[0][2]["disposition_skepticism"] == 4
    created = [c[2]["name"] for c in client.calls if c[0] == "create_directive"]
    assert sorted(created) == sorted(set(DIRECTIVES) - {"cite-precedents"})


def test_retain_is_timestamped_tagged_idempotent_and_scoped_per_vendor():
    client = FakeClient()
    when = datetime(2026, 10, 1, 23, 59)
    HindsightMemory(client, "bank").retain(
        content="c",
        document_id="resolution:X:FREIGHT_CHARGE",
        tags=["vendor:V01", "exception:FREIGHT_CHARGE"],
        metadata={"kind": "resolution"},
        timestamp=when,
        context="ctx",
    )
    name, args, kwargs = client.calls[0]
    assert (name, args) == ("retain", ("bank", "c"))
    assert kwargs["timestamp"] == when
    assert kwargs["document_id"] == "resolution:X:FREIGHT_CHARGE"
    assert kwargs["observation_scopes"] == [["vendor:V01"]]


def test_recall_is_strictly_scoped_and_anchored_in_time():
    client = FakeClient()
    [hit] = HindsightMemory(client, "bank").recall(
        query="q", tags=["vendor:V01"], as_of=datetime(2026, 10, 2, 23, 59)
    )
    kwargs = client.calls[0][2]
    assert kwargs["tags_match"] == "all_strict"
    assert kwargs["query_timestamp"] == "2026-10-02T23:59:00"
    assert hit.document_id == "resolution:X:FREIGHT_CHARGE"
    assert hit.metadata == {"kind": "resolution"}


def test_reflect_returns_text_and_citations():
    reflection = HindsightMemory(FakeClient(), "bank").reflect(query="q", tags=["vendor:V01"])
    assert reflection.text == "They bill freight."
    assert reflection.cited_ids == ("m1",)


class MentalModelClient(FakeClient):
    """Mental model does not exist until created; then it has content."""

    def __init__(self) -> None:
        super().__init__()
        self.created = False

    def refresh_mental_model(self, bank_id, mm_id):
        self.calls.append(("refresh_mental_model", (bank_id, mm_id), {}))
        if not self.created:
            raise RuntimeError("404 not found")

    def create_mental_model(self, bank_id, **kwargs):
        self.calls.append(("create_mental_model", (bank_id,), kwargs))
        self.created = True

    def get_mental_model(self, bank_id, mm_id, detail=None):
        return SimpleNamespace(content="Venkateswara: dispute freight since contract v2.")


def test_playbook_creates_a_vendor_scoped_mental_model_once_then_refreshes():
    client = MentalModelClient()
    memory = HindsightMemory(client, "bank")
    first = memory.playbook(vendor_id="V01", vendor_name="Sri Venkateswara Packaging")
    assert "contract v2" in first.text
    [create] = [c for c in client.calls if c[0] == "create_mental_model"]
    assert create[2]["id"] == "playbook-v01"
    assert create[2]["tags"] == ["vendor:V01"]

    memory.playbook(vendor_id="V01", vendor_name="Sri Venkateswara Packaging")
    assert [c[0] for c in client.calls].count("create_mental_model") == 1


def test_playbook_falls_back_to_reflect_when_mental_models_fail():
    client = FakeClient()  # every mental-model call returns None: no content
    text = HindsightMemory(client, "bank").playbook(vendor_id="V01", vendor_name="X").text
    assert text == "They bill freight."
    reflect = [c for c in client.calls if c[0] == "reflect"][-1]
    assert reflect[2]["tags"] == ["vendor:V01"]


def test_pinned_client_runs_every_call_on_one_thread():
    """Web workers and the Band poller call memory from different threads."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from clearledger.memory.hindsight_store import PinnedClient

    class Recorder:
        def __init__(self):
            self.threads = set()

        def retain(self, **_):
            self.threads.add(threading.get_ident())
            return "ok"

    inner = Recorder()
    client = PinnedClient(inner)
    with ThreadPoolExecutor(4) as pool:
        assert set(pool.map(lambda _: client.retain(x=1), range(20))) == {"ok"}
    assert client.retain() == "ok"
    assert len(inner.threads) == 1 and threading.get_ident() not in inner.threads


def test_retain_many_is_one_request_with_the_same_fields_as_retain():
    client = FakeClient()
    memory = HindsightMemory(client, "bank")
    memory.retain_many([])
    assert client.calls == []
    item = {
        "content": "c",
        "document_id": "d1",
        "tags": ["vendor:V01"],
        "metadata": {"kind": "resolution"},
        "timestamp": datetime(2026, 10, 1, 23, 59),
        "context": "ctx",
    }
    memory.retain_many([item, item | {"document_id": "d2", "tags": ["antibody"]}])
    [(name, args, kwargs)] = client.calls
    assert (name, args) == ("retain_batch", ("bank",))
    first, second = kwargs["items"]
    assert first == item | {"observation_scopes": [["vendor:V01"]]}
    assert second["document_id"] == "d2" and "observation_scopes" not in second


def test_all_contracts_are_stored_in_one_request_and_retried_after_an_outage(world):
    memory = LocalMemory()
    store, batches, down = memory.retain_many, [], [True]

    def retain_many(items):
        if down.pop() if down else False:
            raise ConnectionError("Hindsight is down")
        batches.append([i["document_id"] for i in items])
        store(items)

    memory.retain_many = retain_many
    sim = Simulation(world, memory)
    assert sim.step(autopilot=True), "an outage must not stop the invoice"
    assert batches == []
    sim.step(autopilot=True)
    sim.step(autopilot=True)
    assert [len(b) for b in batches] == [8]
    sim.run()
    assert batches[1:] == [["contract:V01:v2"]], "a renewed contract is stored when it starts"


def test_starting_over_closes_the_old_connection(world):
    """Each "Start over" used to leave a connection and a thread behind."""
    from clearledger.memory.hindsight_store import PinnedClient
    from clearledger.simulation.heist import Arena

    class Client(FakeClient):
        closed_on = None

        def close(self):
            Client.closed_on = threading.get_ident()

    memory = HindsightMemory(PinnedClient(Client()), "bank")
    owner = memory._client._ident
    Arena(world, live=memory).close()
    assert Client.closed_on == owner
