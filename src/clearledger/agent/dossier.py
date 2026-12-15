"""Vendor dossier: everything memory knows about one vendor, as of a date.

Built only from what Hindsight recalls (decisions, with their metadata) plus contract
master data, so the dossier is a direct view of the agent's memory: wipe the bank and the
dossier is empty again.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from clearledger.agent.precedents import build_precedents
from clearledger.agent.service import AGENT_NAME, end_of_day
from clearledger.domain.books import Books
from clearledger.memory.base import MemoryStore
from clearledger.memory.records import ResolutionRecord, vendor_tag

AUTONOMOUS, LEARNING = "autonomous", "learning"


@dataclass
class TypeHistory:
    exception_type: str
    decisions: list[ResolutionRecord] = field(default_factory=list)

    @property
    def status(self) -> str:
        """Autonomous once the agent made the latest decision on this exception type."""
        return (
            AUTONOMOUS
            if self.decisions and self.decisions[-1].decided_by == AGENT_NAME
            else LEARNING
        )

    @property
    def agent_share(self) -> float:
        if not self.decisions:
            return 0.0
        return sum(d.decided_by == AGENT_NAME for d in self.decisions) / len(self.decisions)

    @property
    def habit(self) -> str:
        """The latest human reason: what the agent is imitating."""
        human = [d for d in self.decisions if d.decided_by != AGENT_NAME]
        return human[-1].note if human else ""


def build_dossier(memory: MemoryStore, books: Books, vendor_id: str, as_of: date) -> dict:
    vendor = books.vendor(vendor_id)
    hits = memory.recall(
        query=f"Every invoice exception decision about {vendor.name}, with reasons.",
        tags=[vendor_tag(vendor_id)],
        as_of=end_of_day(as_of),
        max_tokens=8192,
    )
    histories: dict[str, TypeHistory] = defaultdict(lambda: TypeHistory(""))
    for record, _memory_id in build_precedents(hits):
        history = histories[record.exception_type.value]
        history.exception_type = record.exception_type.value
        history.decisions.append(record)
    for history in histories.values():
        history.decisions.sort(key=lambda r: r.decided_on)

    contracts = [c for c in books.contracts_for(vendor_id) if c.effective_from <= as_of]
    current = contracts[-1].version if contracts else 0
    all_decisions = [d for h in histories.values() for d in h.decisions]
    return {
        "vendor": vendor.model_dump(),
        "as_of": as_of.isoformat(),
        "contracts": [
            {
                "version": c.version,
                "effective_from": c.effective_from.isoformat(),
                "freight_included": c.freight_included,
                "notes": c.notes,
            }
            for c in contracts
        ],
        "totals": {
            "decisions": len(all_decisions),
            "by_agent": sum(d.decided_by == AGENT_NAME for d in all_decisions),
            "rupees_at_risk": round(sum(d.amount_at_risk for d in all_decisions), 2),
            "clerks": sorted({d.decided_by for d in all_decisions if d.decided_by != AGENT_NAME}),
        },
        "types": [
            {
                "exception_type": h.exception_type,
                "status": h.status,
                "agent_share": h.agent_share,
                "count": len(h.decisions),
                "outcomes": dict(Counter(d.resolution.value for d in h.decisions)),
                "habit": h.habit,
                "decisions": [
                    {
                        "date": d.decided_on.isoformat(),
                        "invoice_number": d.invoice_number,
                        "resolution": d.resolution.value,
                        "variance_pct": d.variance_pct,
                        "decided_by": d.decided_by,
                        "contract_version": d.contract_version,
                        "stale": d.contract_version != current,
                        "note": d.note,
                    }
                    for d in h.decisions
                ],
            }
            for h in sorted(histories.values(), key=lambda h: -len(h.decisions))
        ],
    }
