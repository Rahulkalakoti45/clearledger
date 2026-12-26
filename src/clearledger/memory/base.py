"""The memory port. The agent depends on this interface, never on a concrete backend.

Backends:
  * `HindsightMemory` - the real thing (Hindsight Cloud or self-hosted).
  * `LocalMemory`     - an in-process test double for unit tests and offline CI.
  * `NullMemory`      - "no memory", used for the stateless baseline in the eval.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class MemoryHit:
    id: str
    text: str
    type: str  # world | experience | observation
    document_id: str | None = None
    tags: tuple[str, ...] = ()
    metadata: dict[str, str] = field(default_factory=dict)
    occurred_at: str | None = None


@dataclass(frozen=True)
class Reflection:
    text: str
    cited_ids: tuple[str, ...] = ()


class MemoryStore(Protocol):
    name: str

    def retain(
        self,
        *,
        content: str,
        document_id: str,
        tags: list[str],
        metadata: dict[str, str],
        timestamp: datetime,
        context: str,
    ) -> None: ...

    def retain_many(self, items: list[dict]) -> None:
        """Store several memories in one call. Each item holds the arguments of `retain`."""
        ...

    def recall(
        self,
        *,
        query: str,
        tags: list[str],
        as_of: datetime,
        types: tuple[str, ...] = ("world", "experience"),
        max_tokens: int = 2048,
    ) -> list[MemoryHit]: ...

    def reflect(self, *, query: str, tags: list[str]) -> Reflection: ...

    def playbook(self, *, vendor_id: str, vendor_name: str) -> Reflection:
        """A living, self-updating summary of how AP handles this vendor."""
        ...

    def reset(self) -> None: ...

    def close(self) -> None:
        """Let go of connections. The store is not used afterwards."""
        ...


class NullMemory:
    """Remembers nothing. The agent behaves like a stateless LLM workflow."""

    name = "none"

    def retain(self, **_: object) -> None:
        return None

    def retain_many(self, items: list[dict]) -> None:
        return None

    def recall(self, **_: object) -> list[MemoryHit]:
        return []

    def reflect(self, **_: object) -> Reflection:
        return Reflection(text="No memory is configured, so there is nothing to reflect on.")

    def playbook(self, **_: object) -> Reflection:
        return Reflection(text="No memory is configured, so nothing has been learned.")

    def reset(self) -> None:
        return None

    def close(self) -> None:
        return None
