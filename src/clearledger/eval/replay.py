"""Replay 90 days of invoices under three agents and score them against the ground truth.

  stateless     - no memory: every exception goes to a human (today's AP reality).
  naive-memory  - remembers past decisions and copies the majority. Fast, but blind to
                  contract changes and price creep.
  clearledger   - Hindsight memory + recency/similarity weighting + staleness and drift
                  guards + autonomy limits.

Headline metrics: automation rate, accuracy of autonomous decisions, rupees wrongly
approved, and clerk hours saved.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from clearledger.agent.policy import Outcome, PolicyConfig
from clearledger.agent.precedents import AnalysisConfig
from clearledger.agent.service import CaseFile
from clearledger.data.generator import World
from clearledger.domain.models import Resolution
from clearledger.memory.base import MemoryStore, NullMemory
from clearledger.simulation.session import Simulation

MINUTES_PER_MANUAL_EXCEPTION = 12.0  # read PO, GRN, contract, email vendor, note
MINUTES_PER_AUTO_REVIEW = 0.5  # glance at the agent's resolution at payment release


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
        AnalysisConfig(detect_stale=False, weight_by_similarity=False),
        PolicyConfig(detect_drift=False, range_tolerance_pct=1e9, max_amount_at_risk=1e12),
    ),
    "clearledger": Mode("clearledger", AnalysisConfig(), PolicyConfig()),
}


@dataclass
class WeekStats:
    week: int
    exceptions: int = 0
    auto: int = 0
    auto_correct: int = 0

    @property
    def automation_rate(self) -> float:
        return self.auto / self.exceptions if self.exceptions else 0.0


@dataclass
class Report:
    mode: str
    memory_backend: str
    invoices: int = 0
    exceptions: int = 0
    auto_resolved: int = 0
    auto_correct: int = 0
    wrong_auto_approvals: int = 0
    wrong_approved_rupees: float = 0.0
    escalations: int = 0
    escalations_with_right_suggestion: int = 0
    clerk_minutes: float = 0.0
    baseline_minutes: float = 0.0
    weeks: list[WeekStats] = field(default_factory=list)
    mistakes: list[str] = field(default_factory=list)

    @property
    def automation_rate(self) -> float:
        return self.auto_resolved / self.exceptions if self.exceptions else 0.0

    @property
    def auto_accuracy(self) -> float:
        return self.auto_correct / self.auto_resolved if self.auto_resolved else 1.0

    @property
    def hours_saved(self) -> float:
        return (self.baseline_minutes - self.clerk_minutes) / 60

    def to_dict(self) -> dict:
        data = asdict(self)
        data["weeks"] = [asdict(w) | {"automation_rate": w.automation_rate} for w in self.weeks]
        data |= {
            "automation_rate": self.automation_rate,
            "auto_accuracy": self.auto_accuracy,
            "hours_saved": self.hours_saved,
        }
        return data


def score(world: World, cases: list[CaseFile], mode: str, backend: str) -> Report:
    report = Report(mode=mode, memory_backend=backend, invoices=len(cases))
    weeks: dict[int, WeekStats] = {}
    for case in cases:
        week = (case.invoice.invoice_date - world.start).days // 7 + 1
        stats = weeks.setdefault(week, WeekStats(week))
        for exc_case in case.exceptions:
            truth = world.expected(case.invoice.id, exc_case.exception.type)
            decision = exc_case.decision
            report.exceptions += 1
            stats.exceptions += 1
            report.baseline_minutes += MINUTES_PER_MANUAL_EXCEPTION
            if decision.outcome is Outcome.AUTO_RESOLVED:
                report.auto_resolved += 1
                stats.auto += 1
                report.clerk_minutes += MINUTES_PER_AUTO_REVIEW
                if decision.recommended == truth.resolution:
                    report.auto_correct += 1
                    stats.auto_correct += 1
                else:
                    report.mistakes.append(
                        f"{case.invoice.invoice_date} {case.vendor.name} "
                        f"{exc_case.exception.type.value}: agent "
                        f"{decision.recommended.value if decision.recommended else '-'}, "
                        f"clerk {truth.resolution.value}"
                    )
                    if decision.recommended is Resolution.APPROVE:
                        report.wrong_auto_approvals += 1
                        report.wrong_approved_rupees += exc_case.exception.amount_at_risk
            else:
                report.escalations += 1
                report.clerk_minutes += MINUTES_PER_MANUAL_EXCEPTION
                if decision.recommended == truth.resolution:
                    report.escalations_with_right_suggestion += 1
    report.weeks = [weeks[k] for k in sorted(weeks)]
    report.wrong_approved_rupees = round(report.wrong_approved_rupees, 2)
    return report


def run_mode(
    world: World,
    mode: Mode,
    memory_factory: Callable[[], MemoryStore],
    on_case: Callable[[CaseFile, Simulation], None] | None = None,
) -> Report:
    memory = memory_factory() if mode.uses_memory else NullMemory()
    memory.reset()
    sim = Simulation(world, memory, mode.analysis, mode.policy)
    cases = sim.run(on_case=on_case)
    return score(world, cases, mode.name, memory.name)


def save_reports(reports: list[Report], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "results.json"
    path.write_text(json.dumps([r.to_dict() for r in reports], indent=2))
    (out_dir / "learning_curve.svg").write_text(render_learning_curve(reports))
    (out_dir / "summary.md").write_text(render_summary(reports))
    return path


def render_summary(reports: list[Report]) -> str:
    rows = [
        "| Agent | Automation | Autonomous accuracy | Wrong auto-approvals | Rs wrongly approved "
        "| Clerk hours saved |",
        "|---|---|---|---|---|---|",
    ]
    for r in reports:
        rows.append(
            f"| {r.mode} | {r.automation_rate:.0%} | {r.auto_accuracy:.1%} | "
            f"{r.wrong_auto_approvals} | {r.wrong_approved_rupees:,.0f} | {r.hours_saved:.1f} |"
        )
    total = reports[0].exceptions if reports else 0
    return f"Exceptions replayed: {total}\n\n" + "\n".join(rows) + "\n"


def render_learning_curve(reports: list[Report]) -> str:
    """A dependency-free SVG line chart of weekly automation rate per agent."""
    width, height, pad_l, pad_b, pad_t, pad_r = 720, 320, 56, 44, 40, 150
    colors = {"stateless": "#9aa0a6", "naive-memory": "#e8710a", "clearledger": "#1a73e8"}
    weeks = max((len(r.weeks) for r in reports), default=1)
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b

    def x(i: int) -> float:
        return pad_l + plot_w * (i / max(weeks - 1, 1))

    def y(v: float) -> float:
        return pad_t + plot_h * (1 - v)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        'font-family="Inter, system-ui, sans-serif" font-size="12">',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        f'<text x="{pad_l}" y="24" font-size="15" font-weight="600" fill="#202124">'
        "Exceptions resolved without a human, by week</text>",
    ]
    for tick in (0, 0.25, 0.5, 0.75, 1.0):
        parts.append(
            f'<line x1="{pad_l}" x2="{pad_l + plot_w}" y1="{y(tick)}" y2="{y(tick)}" '
            'stroke="#e8eaed"/>'
        )
        parts.append(
            f'<text x="{pad_l - 8}" y="{y(tick) + 4}" text-anchor="end" '
            f'fill="#5f6368">{tick:.0%}</text>'
        )
    for i in range(weeks):
        parts.append(
            f'<text x="{x(i)}" y="{height - pad_b + 18}" text-anchor="middle" '
            f'fill="#5f6368">W{i + 1}</text>'
        )
    for idx, r in enumerate(reports):
        color = colors.get(r.mode, "#202124")
        points = " ".join(f"{x(i):.1f},{y(w.automation_rate):.1f}" for i, w in enumerate(r.weeks))
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2.5" points="{points}"/>'
        )
        ly = pad_t + 16 + idx * 22
        parts.append(
            f'<rect x="{width - pad_r + 16}" y="{ly - 9}" width="12" height="12" '
            f'rx="2" fill="{color}"/>'
        )
        parts.append(f'<text x="{width - pad_r + 34}" y="{ly + 1}" fill="#202124">{r.mode}</text>')
    parts.append("</svg>")
    return "\n".join(parts)
