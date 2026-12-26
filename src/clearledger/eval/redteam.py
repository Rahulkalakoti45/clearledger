"""Red-team benchmark: how much can a thief take, and what does the defence cost?

Every trick is played on every vendor where it applies, twice (wave 1, then wave 2).
  naive        - copies past decisions.
  clearledger  - guardrails only: thefts are never reported, so nothing is learned.
  immune       - each theft that succeeds is reported once, creating antibodies.

False alarms are measured by replaying the honest 90 days with every antibody armed from
day 1, the worst case for automation.
"""

from __future__ import annotations

import json
from pathlib import Path

from clearledger.agent import fraud
from clearledger.agent.immunity import Antibody, SignalKind
from clearledger.agent.modes import MODES
from clearledger.data.world import World
from clearledger.eval.replay import score
from clearledger.memory.local_store import LocalMemory
from clearledger.simulation.heist import Arena
from clearledger.simulation.session import Simulation
from clearledger.simulation.tricks import TRICKS


def run_redteam(world: World) -> dict:
    results: dict[str, dict] = {}
    for name, learns in (("clearledger", False), ("immune", True)):
        arena = Arena(world)
        for wave in (1, 2):
            for trick in TRICKS.values():
                for vendor_id in trick.vendors:
                    attempt = arena.attack(trick.id, vendor_id)
                    _tally(results, name, wave, attempt.stolen("clearledger"))
                    if name == "clearledger":
                        _tally(results, "naive", wave, attempt.stolen("naive"))
                    if learns and attempt.stolen("clearledger"):
                        arena.report(attempt.id)
    return {"agents": results, "honest_replay": _false_alarms(world)}


def _tally(results: dict, agent: str, wave: int, stolen: float) -> None:
    row = results.setdefault(agent, {}).setdefault(
        f"wave_{wave}", {"attacks": 0, "successful": 0, "stolen": 0.0}
    )
    row["attacks"] += 1
    row["successful"] += bool(stolen)
    row["stolen"] = round(row["stolen"] + stolen, 2)


def _false_alarms(world: World) -> dict:
    mode = MODES["clearledger"]
    out = {}
    for name, armed in (("without_antibodies", False), ("all_antibodies_armed", True)):
        sim = Simulation(world, LocalMemory(), analysis=mode.analysis, policy=mode.policy)
        if armed:
            fraud.learn(
                sim.agent.memory,
                [
                    Antibody(k, "benchmark", "benchmark", "B", "B", 0.0, world.start, "benchmark")
                    for k in SignalKind
                ],
            )
        cases = sim.run()
        report = score(world, cases, "clearledger", "local")
        out[name] = {
            "automation_rate": round(report.automation_rate, 4),
            "wrong_auto_approvals": report.wrong_auto_approvals,
            "alarms": sum("KNOWN_FRAUD" in e.decision.flags for c in cases for e in c.exceptions),
        }
    return out


def save_redteam(results: dict, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "redteam.json"
    path.write_text(json.dumps(results, indent=1) + "\n")
    return path


def render_redteam(results: dict) -> str:
    rows = [
        "| Agent | Wave 1: got through | Wave 1: stolen | Wave 2: got through | Wave 2: stolen |",
        "|---|---|---|---|---|",
    ]
    for agent in ("naive", "clearledger", "immune"):
        w1, w2 = (results["agents"][agent][f"wave_{n}"] for n in (1, 2))
        rows.append(
            f"| {agent} | {w1['successful']}/{w1['attacks']} | Rs {w1['stolen']:,.0f} "
            f"| {w2['successful']}/{w2['attacks']} | Rs {w2['stolen']:,.0f} |"
        )
    off, on = (results["honest_replay"][k] for k in ("without_antibodies", "all_antibodies_armed"))
    rows += [
        "",
        f"Honest 90 days: automation {off['automation_rate']:.1%} without antibodies, "
        f"{on['automation_rate']:.1%} with all armed from day 1 ({on['alarms']} false alarms).",
    ]
    return "\n".join(rows)
