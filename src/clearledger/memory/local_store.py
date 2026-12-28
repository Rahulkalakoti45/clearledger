"""In-process memory used by unit tests and the offline eval.

It mimics the parts of Hindsight's contract the agent relies on (tag scoping, metadata,
time-anchored recall, idempotent `document_id` upserts) but has none of its intelligence:
no fact extraction, no entity graph, no observations. It is a test double, not a product.
"""

from __future__ import annotations

from datetime import datetime

from clearledger.memory.base import MemoryHit, Reflection

MOST_HITS = 200  # the newest; Hindsight returns a limited amount as well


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

    def retain_many(self, items: list[dict]) -> None:
        for item in items:
            self.retain(**item)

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
            for hit, ts in list(self._docs.values())
            if wanted.issubset(hit.tags) and ts <= as_of and hit.type in types
        ]
        hits.sort(key=lambda pair: pair[1], reverse=True)
        return [hit for hit, _ in hits[:MOST_HITS]]

    def reflect(self, *, query: str, tags: list[str]) -> Reflection:
        hits = [h for h, _ in list(self._docs.values()) if set(tags).issubset(h.tags)]
        if not hits:
            return Reflection(text="Nothing has been learned about this yet.")
        if all(h.metadata.get("kind") == "antibody" for h in hits):
            return Reflection(text=_fraud_summary(hits), cited_ids=tuple(h.id for h in hits))
        lines = "\n".join(f"- {h.text}" for h in hits[-8:])
        return Reflection(text=f"Recent memories:\n{lines}", cited_ids=tuple(h.id for h in hits))

    def playbook(self, *, vendor_id: str, vendor_name: str) -> Reflection:
        """Deterministic stand-in for a Hindsight mental model: group decisions by type."""
        from collections import Counter, defaultdict

        groups: dict[str, list[MemoryHit]] = defaultdict(list)
        for hit, _ in sorted(self._docs.values(), key=lambda pair: pair[1]):
            if f"vendor:{vendor_id}" in hit.tags and hit.metadata.get("kind") == "resolution":
                groups[hit.metadata["exception_type"]].append(hit)
        if not groups:
            return Reflection(text=f"Nothing has been learned about {vendor_name} yet.")
        lines = [f"{vendor_name}: how AP handles this vendor (offline summary)"]
        for etype, hits in groups.items():
            outcomes = Counter(h.metadata["resolution"] for h in hits)
            latest = hits[-1].metadata
            mix = ", ".join(f"{n} {r.lower()}" for r, n in outcomes.most_common())
            lines.append(
                f"- {etype.replace('_', ' ').lower()}: {len(hits)} decisions ({mix}). Latest "
                f"({latest['decided_on']}, {latest['decided_by']}): {latest['note']}"
            )
        return Reflection(
            text="\n".join(lines), cited_ids=tuple(h.id for g in groups.values() for h in g)
        )

    def reset(self) -> None:
        self._docs.clear()

    def close(self) -> None:
        return None


def _fraud_summary(hits: list[MemoryHit]) -> str:
    """Offline stand-in for Hindsight's explanation: the evidence as recorded, no insight."""
    latest = hits[-1].metadata
    evidence = [
        h.metadata["evidence"] for h in hits if h.metadata["invoice_id"] == latest["invoice_id"]
    ]
    earlier = {
        h.metadata["vendor_name"] for h in hits if h.metadata["invoice_id"] != latest["invoice_id"]
    }
    text = f"How it got through at {latest['vendor_name']}: {'. '.join(evidence)}."
    return text + (f" Earlier thefts: {', '.join(sorted(earlier))}." if earlier else "")
