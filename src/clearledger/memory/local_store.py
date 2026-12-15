"""In-process memory used by unit tests and the offline eval.

It mimics the parts of Hindsight's contract the agent relies on (tag scoping, metadata,
time-anchored recall, idempotent `document_id` upserts) but has none of its intelligence:
no fact extraction, no entity graph, no observations. It is a test double, not a product.
"""

from __future__ import annotations

from datetime import datetime

from clearledger.memory.base import MemoryHit, Reflection


class LocalMemory:
    name = "local"

    def __init__(self) -> None:
        self._docs: dict[str, tuple[MemoryHit, datetime]] = {}

    def retain(
        self,
        *,
        content: str,
        document_id: str,
        tags: list[str],
        metadata: dict[str, str],
        timestamp: datetime,
        context: str,
    ) -> None:
        hit = MemoryHit(
            id=f"mem-{len(self._docs) + 1}",
            text=content,
            type="world" if metadata.get("kind") == "contract" else "experience",
            document_id=document_id,
            tags=tuple(tags),
            metadata=dict(metadata),
            occurred_at=timestamp.isoformat(),
        )
        self._docs[document_id] = (hit, timestamp)  # same document_id replaces, like Hindsight

    def recall(
        self,
        *,
        query: str,
        tags: list[str],
        as_of: datetime,
        types: tuple[str, ...] = ("world", "experience"),
        max_tokens: int = 2048,
    ) -> list[MemoryHit]:
        wanted = set(tags)
        hits = [
            (hit, ts)
            for hit, ts in self._docs.values()
            if wanted.issubset(hit.tags) and ts <= as_of and hit.type in types
        ]
        hits.sort(key=lambda pair: pair[1], reverse=True)
        return [hit for hit, _ in hits]

    def reflect(self, *, query: str, tags: list[str]) -> Reflection:
        hits = [h for h, _ in self._docs.values() if set(tags).issubset(h.tags)]
        if not hits:
            return Reflection(text="Nothing has been learned about this yet.")
        lines = "\n".join(f"- {h.text}" for h in hits[-8:])
        return Reflection(text=f"Recent memories:\n{lines}", cited_ids=tuple(h.id for h in hits))

    def reset(self) -> None:
        self._docs.clear()
