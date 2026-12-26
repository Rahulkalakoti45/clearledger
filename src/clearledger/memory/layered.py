"""Past decisions held locally, everything new written to and recalled from a live store.

The heist arena starts from 62 days of history. Writing that to Hindsight takes minutes, so
the history stays in process and only what happens in the arena goes to the live bank.
"""

from __future__ import annotations

from datetime import datetime

from clearledger.memory.base import MemoryHit, MemoryStore, Reflection
from clearledger.memory.local_store import LocalMemory


class LayeredMemory:
    def __init__(self, history: MemoryStore, live: MemoryStore) -> None:
        self.name = live.name
        self._history = history
        self._live = live
        self._rewritten: set[str] = set()

    def retain(self, *, document_id: str, **kw) -> None:
        self._live.retain(document_id=document_id, **kw)
        self._rewritten.add(document_id)

    def retain_many(self, items: list[dict]) -> None:
        self._live.retain_many(items)
        self._rewritten.update(item["document_id"] for item in items)

    def recall(self, *, query: str, tags: list[str], as_of: datetime, **kw) -> list[MemoryHit]:
        live = self._live.recall(query=query, tags=tags, as_of=as_of, **kw)
        # A rewritten decision (say, quarantined) must never come back from history, even if
        # the live store did not return its new version for this query.
        old = self._history.recall(query=query, tags=tags, as_of=as_of, **kw)
        return live + [h for h in old if h.document_id not in self._rewritten]

    def reflect(self, *, query: str, tags: list[str]) -> Reflection:
        return self._live.reflect(query=query, tags=tags)

    def playbook(self, *, vendor_id: str, vendor_name: str) -> Reflection:
        return self._live.playbook(vendor_id=vendor_id, vendor_name=vendor_name)

    def reset(self) -> None:
        self._live.reset()
        self._rewritten.clear()

    def close(self) -> None:
        self._live.close()


class WriteBuffer(LocalMemory):
    """Holds new memories so that they can be stored together with one `retain_many`.

    Layer it over the real store (`LayeredMemory(store, buffer)`) and recalls see the
    buffered memories too, exactly as if each had been stored at once.
    """

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict] = []

    def retain(self, **item) -> None:
        super().retain(**item)
        self.items.append(item)
