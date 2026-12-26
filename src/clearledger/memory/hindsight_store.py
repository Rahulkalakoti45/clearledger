"""Hindsight-backed memory: the production backend.

What this uses from Hindsight, and why:
  * retain with `timestamp`      - each decision is anchored to the day it was made, so
                                   recall can be run "as of" any day in a replay.
  * retain with `document_id`    - re-deciding an exception upserts instead of duplicating.
  * tags + `all_strict` matching - one bank serves every vendor without cross-talk.
  * `observation_scopes`         - Hindsight consolidates per-vendor *observations*
                                   ("Godavari always rounds prices up to the rupee"), which
                                   the UI shows as what the agent has learned.
  * bank mission, disposition and directives - shape `reflect` into a cautious AP analyst
                                   that never talks itself into paying a duplicate.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from hindsight_client import Hindsight

from clearledger.memory.base import MemoryHit, Reflection

log = logging.getLogger(__name__)

BANK_MISSION = (
    "You are the institutional memory of an Accounts Payable team at an Indian food "
    "manufacturer. You remember how each invoice exception was resolved, by whom and why, "
    "and which vendor contracts were in force at the time, so that recurring exceptions "
    "can be resolved the same way and changed circumstances are noticed."
)
RETAIN_MISSION = (
    "Extract who decided, which vendor, which exception type, the resolution, the "
    "variance, the contract version, and the reason. Keep vendor names and GSTINs exact."
)
OBSERVATIONS_MISSION = (
    "Form durable beliefs about each vendor's billing habits (freight, rounding, split "
    "deliveries, GSTIN branches, price drift) and how the AP team treats them."
)
DIRECTIVES = {
    "no-duplicate-payments": "Never recommend paying an invoice flagged as a duplicate.",
    "contracts-win": (
        "If a precedent was decided under an older contract version than the one now in "
        "force, say so and do not rely on it."
    ),
    "cite-precedents": "Always cite the specific past decisions you relied on, with dates.",
}


def _vendor_scopes(tags: list[str]) -> list[list[str]] | None:
    return [[t] for t in tags if t.startswith("vendor:")] or None


class PinnedClient:
    """Runs every call of the wrapped client on one dedicated thread.

    The Hindsight sync client drives an aiohttp session on an event loop of the thread that
    first used it; a call from any other thread (a web worker, the Band poller) fails with
    "Timeout context manager should be used inside a task". Pinning keeps it on one loop.
    """

    def __init__(self, client: Any) -> None:
        self._client = client
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="hindsight")
        self._ident = self._thread.submit(threading.get_ident).result()

    def close(self) -> None:
        """Close the connection on the thread that owns it, then end that thread."""
        self._thread.submit(self._client.close).result()
        self._thread.shutdown(wait=False)

    def __getattr__(self, name: str):
        attr = getattr(self._client, name)
        if not callable(attr):
            return attr

        def call(*args, **kwargs):
            if threading.get_ident() == self._ident:  # already on the pinned thread
                return attr(*args, **kwargs)
            return self._thread.submit(attr, *args, **kwargs).result()

        return call


class HindsightMemory:
    name = "hindsight"

    def __init__(self, client: Hindsight | PinnedClient, bank_id: str) -> None:
        self._client = client
        self.bank_id = bank_id

    @classmethod
    def connect(cls, base_url: str, api_key: str | None, bank_id: str) -> HindsightMemory:
        client = PinnedClient(Hindsight(base_url=base_url, api_key=api_key, timeout=120.0))
        memory = cls(client, bank_id)
        memory.ensure_bank()
        return memory

    def ensure_bank(self) -> None:
        self._client.create_bank(
            self.bank_id,
            name="ClearLedger AP memory",
            mission=BANK_MISSION,
            retain_mission=RETAIN_MISSION,
            observations_mission=OBSERVATIONS_MISSION,
            enable_observations=True,
            disposition_skepticism=4,
            disposition_literalism=4,
            disposition_empathy=2,
        )
        existing = {d.name for d in self._client.list_directives(self.bank_id).items}
        for name, content in DIRECTIVES.items():
            if name not in existing:
                self._client.create_directive(self.bank_id, name=name, content=content)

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
        self._client.retain(
            self.bank_id,
            content,
            timestamp=timestamp,
            context=context,
            document_id=document_id,
            metadata=metadata,
            tags=tags,
            observation_scopes=_vendor_scopes(tags),
        )

    def retain_many(self, items: list[dict]) -> None:
        """One request, so it takes about as long as a single `retain`."""
        if not items:
            return
        batch = []
        for item in items:
            scopes = _vendor_scopes(item["tags"])
            batch.append(item | ({"observation_scopes": scopes} if scopes else {}))
        self._client.retain_batch(self.bank_id, items=batch)

    def recall(
        self,
        *,
        query: str,
        tags: list[str],
        as_of: datetime,
        types: tuple[str, ...] = ("world", "experience"),
        max_tokens: int = 2048,
    ) -> list[MemoryHit]:
        response = self._client.recall(
            self.bank_id,
            query,
            types=list(types),
            max_tokens=max_tokens,
            budget="mid",
            query_timestamp=as_of.isoformat(),
            tags=tags,
            tags_match="all_strict",
        )
        return [
            MemoryHit(
                id=r.id,
                text=r.text,
                type=r.type or "world",
                document_id=r.document_id,
                tags=tuple(r.tags or ()),
                metadata=dict(r.metadata or {}),
                occurred_at=r.occurred_start or r.mentioned_at,
            )
            for r in response.results
        ]

    def reflect(self, *, query: str, tags: list[str]) -> Reflection:
        response = self._client.reflect(
            self.bank_id,
            query,
            budget="mid",
            tags=tags,
            tags_match="all_strict",
            include_facts=True,
        )
        cited: list[str] = []
        based_on = getattr(response, "based_on", None)
        memories = getattr(based_on, "memories", None) or []
        for m in memories:
            if getattr(m, "id", None):
                cited.append(m.id)
        return Reflection(text=response.text or "", cited_ids=tuple(cited))

    def playbook(self, *, vendor_id: str, vendor_name: str) -> Reflection:
        """Per-vendor Hindsight mental model, created on first use and refreshed on demand.

        A mental model is a curated summary Hindsight keeps up to date from the bank, so the
        playbook grows with every retained decision. If it has not been computed yet, fall
        back to a live `reflect` with the same question.
        """
        mm_id = f"playbook-{vendor_id.lower()}"
        question = (
            f"Write the accounts-payable playbook for {vendor_name}: for each kind of invoice "
            "exception, how is it normally resolved, why, under which contract version, what "
            "has changed over time, and what should a new clerk watch out for? Cite dates."
        )
        try:
            try:
                self._client.refresh_mental_model(self.bank_id, mm_id)
            except Exception:  # not created yet
                self._client.create_mental_model(
                    self.bank_id,
                    name=f"AP playbook: {vendor_name}",
                    source_query=question,
                    tags=[f"vendor:{vendor_id}"],
                    id=mm_id,
                )
            model = self._client.get_mental_model(self.bank_id, mm_id, detail="content")
            if getattr(model, "content", None):
                return Reflection(text=model.content)
        except Exception as err:
            log.info("mental model unavailable for %s, using reflect: %s", vendor_id, err)
        return self.reflect(query=question, tags=[f"vendor:{vendor_id}"])

    def close(self) -> None:
        try:
            self._client.close()
        except Exception as err:  # it is being thrown away in any case
            log.info("closing the Hindsight connection failed: %s", err)

    def reset(self) -> None:
        try:
            self._client.delete_bank(self.bank_id)
        except Exception:  # a missing bank is fine
            log.info("bank %s did not exist", self.bank_id)
        self.ensure_bank()
