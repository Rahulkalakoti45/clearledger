"""The three agents that are compared everywhere: in the eval, the red team and the arena."""

from __future__ import annotations

from dataclasses import dataclass

from clearledger.agent.policy import PolicyConfig
from clearledger.agent.precedents import AnalysisConfig


@dataclass(frozen=True)
class Mode:
    name: str
    analysis: AnalysisConfig
    policy: PolicyConfig
    uses_memory: bool = True


MODES: dict[str, Mode] = {
    "stateless": Mode("stateless", AnalysisConfig(), PolicyConfig(), uses_memory=False),
    "naive-memory": Mode(
        "naive-memory",
        AnalysisConfig(detect_stale=False, weight_by_similarity=False, agent_weight=1.0),
        PolicyConfig(
            detect_drift=False,
            range_tolerance_pct=1e9,
            max_price_rise_pct=1e9,
            max_amount_at_risk=1e12,
        ),
    ),
    "clearledger": Mode("clearledger", AnalysisConfig(), PolicyConfig()),
}
