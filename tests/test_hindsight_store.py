"""Contract test for the Hindsight adapter: the calls it makes and how it maps results.

Uses the real client's response models, so a breaking change in `hindsight-client`
shows up here even without a running server.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from hindsight_client_api.models.recall_response import RecallResponse
from hindsight_client_api.models.recall_result import RecallResult

from clearledger.memory.hindsight_store import DIRECTIVES, HindsightMemory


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
