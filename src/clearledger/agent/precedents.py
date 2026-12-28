"""Turn recalled memories into weighted precedents.

This is where "memory" becomes "judgement". A past decision counts for more when it is:
  * recent           - weight halves every `half_life_days`;
  * a person's       - the agent's own decisions count less, so it cannot convince itself;
  * similar          - a 0.5% rounding difference says little about a 4% overcharge;
  * still valid      - a decision made under contract v1 is *stale* once v2 is in force.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from clearledger.domain.models import ApException, Resolution
from clearledger.memory.base import MemoryHit
from clearledger.memory.records import ResolutionRecord

MIN_WEIGHT = 0.05  # precedents lighter than this did not influence the decision


@dataclass(frozen=True)
class AnalysisConfig:
    half_life_days: float = 45.0
    similarity_floor_pct: float = 0.5  # min width of the "similar variance" kernel
    similarity_relative: float = 0.25  # kernel width as a share of the current variance
    agent_weight: float = 0.5  # what the agent decided alone, against a person's decision
    detect_stale: bool = True  # ablation switch: the "naive memory" baseline turns this off
    weight_by_similarity: bool = True  # ablation switch
    # A bigger overcharge than one already disputed is at least as disputable.
    disputes_dominate: bool = True


@dataclass
class Precedent:
    record: ResolutionRecord
    memory_id: str
    weight: float = 0.0
    stale: bool = False
    stale_reason: str = ""


@dataclass
class PrecedentAnalysis:
    precedents: list[Precedent] = field(default_factory=list)
    support: dict[Resolution, float] = field(default_factory=dict)

    @property
    def valid(self) -> list[Precedent]:
        return [p for p in self.precedents if not p.stale]

    @property
    def counted(self) -> list[Precedent]:
        """The precedents that really influenced the decision."""
        return [p for p in self.valid if p.weight > MIN_WEIGHT]

    @property
    def total_weight(self) -> float:
        return sum(self.support.values())

    @property
    def leading(self) -> tuple[Resolution | None, float]:
        """The best-supported resolution and its share of the total weight."""
        if not self.support or self.total_weight <= 0:
            return None, 0.0
        best = max(self.support, key=self.support.__getitem__)
        return best, self.support[best] / self.total_weight

    @property
    def most_approved_by_a_person(self) -> float:
        """The highest variance a person accepted. The agent's own approvals must not raise it,
        or it could follow a slowly rising price up one small step at a time."""
        return max(
            (
                p.record.variance_pct
                for p in self.valid
                if p.record.resolution is Resolution.APPROVE and not p.record.by_agent
            ),
            default=0.0,
        )

    def approved_variance_trend(self) -> list[float]:
        approved = sorted(
            (p for p in self.valid if p.record.resolution is Resolution.APPROVE),
            key=lambda p: p.record.decided_on,
        )
        return [p.record.variance_pct for p in approved]


def build_precedents(hits: list[MemoryHit]) -> list[tuple[ResolutionRecord, str]]:
    """Deduplicate recalled facts into one record per past decision.

    Hindsight may return several extracted facts for one retained decision; they share a
    `document_id`, and the decision's structured fields travel in the metadata.
    """
    seen: dict[str, tuple[ResolutionRecord, str]] = {}
    for hit in hits:
        record = ResolutionRecord.from_metadata(hit.metadata)
        if record is None or record.document_id in seen:
            continue
        seen[record.document_id] = (record, hit.id)
    return list(seen.values())


def analyze(
    exception: ApException,
    records: list[tuple[ResolutionRecord, str]],
    *,
    today: date,
    current_contract_version: int,
    config: AnalysisConfig,
) -> PrecedentAnalysis:
    analysis = PrecedentAnalysis()
    support: dict[Resolution, float] = defaultdict(float)
    for record, memory_id in records:
        if record.exception_type != exception.type or record.decided_on > today:
            continue
        precedent = Precedent(record=record, memory_id=memory_id)
        if config.detect_stale and record.contract_version != current_contract_version:
            precedent.stale = True
            precedent.stale_reason = (
                f"decided under contract v{record.contract_version}; "
                f"v{current_contract_version} is now in force"
            )
        else:
            precedent.weight = _recency(record.decided_on, today, config) * _similarity(
                record, exception.variance_pct, config
            )
            if record.by_agent:
                precedent.weight *= config.agent_weight
            support[record.resolution] += precedent.weight
        analysis.precedents.append(precedent)
    analysis.precedents.sort(key=lambda p: (not p.stale, p.weight), reverse=True)
    analysis.support = dict(support)
    return analysis


def _recency(decided_on: date, today: date, config: AnalysisConfig) -> float:
    age = max((today - decided_on).days, 0)
    return 0.5 ** (age / config.half_life_days)


def _similarity(record: ResolutionRecord, current: float, config: AnalysisConfig) -> float:
    if not config.weight_by_similarity:
        return 1.0
    past = record.variance_pct
    if config.disputes_dominate and record.resolution is Resolution.DISPUTE and past <= current:
        return 1.0
    width = max(config.similarity_floor_pct, config.similarity_relative * abs(current))
    return math.exp(-abs(past - current) / width)
