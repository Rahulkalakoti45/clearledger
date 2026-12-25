"""Command line: generate data, run the eval, serve the workbench.

clearledger generate            write the synthetic world to data/synthetic/world.json
clearledger eval [--memory M]   replay 90 days under three agents, write eval/results/
clearledger redteam             attack the agent, write eval/results/redteam.json
clearledger serve               start the web workbench on :8000
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from clearledger.config import Settings, build_memory
from clearledger.data.generator import generate_world
from clearledger.eval.replay import MODES, render_summary, run_mode, save_reports

ROOT = Path(__file__).resolve().parents[2]


def load_env_file(path: Path) -> None:
    """Read KEY=value lines. Variables already set in the environment win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clearledger",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("generate", help="write the synthetic world to JSON")
    gen.add_argument("--seed", type=int, default=None)
    ev = sub.add_parser("eval", help="replay the world: stateless vs naive memory vs ClearLedger")
    ev.add_argument(
        "--memory",
        choices=["hindsight", "local"],
        default=None,
        help="memory backend for the memory-using agents (default: env)",
    )
    ev.add_argument("--modes", nargs="+", choices=list(MODES), default=list(MODES))
    ev.add_argument("--seed", type=int, default=None)
    ev.add_argument(
        "--out",
        type=Path,
        default=ROOT / "eval" / "results",
        help="where to write results.json, summary.md and the learning curve",
    )
    red = sub.add_parser("redteam", help="attack the agent and measure what gets through")
    red.add_argument("--seed", type=int, default=None)
    red.add_argument("--out", type=Path, default=ROOT / "eval" / "results")
    srv = sub.add_parser("serve", help="run the web workbench")
    srv.add_argument("--port", type=int, default=8000)
    srv.add_argument(
        "--host",
        default="127.0.0.1",
        help="0.0.0.0 lets other devices on the network in (containers need it)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.cmd == "serve":
        load_env_file(ROOT / ".env")
    settings = Settings.from_env()
    seed = getattr(args, "seed", None) or settings.seed

    if args.cmd == "generate":
        path = ROOT / "data" / "synthetic" / "world.json"
        world = generate_world(seed)
        world.save(path)
        print(
            f"wrote {len(world.invoices)} invoices, {len(world.truth)} labelled exceptions "
            f"to {path}"
        )
        return 0

    if args.cmd == "eval":
        world = generate_world(seed)
        backend = args.memory or settings.memory_backend

        def progress(case, sim) -> None:
            if sim.cursor % 20 == 0:
                print(f"  {sim.cursor}/{len(world.invoices)} invoices", file=sys.stderr)

        reports = []
        for name in args.modes:
            print(
                f"replaying {len(world.invoices)} invoices as '{name}' ({backend})...",
                file=sys.stderr,
            )
            reports.append(
                run_mode(
                    world, MODES[name], lambda: build_memory(settings, backend), on_case=progress
                )
            )
        out = save_reports(reports, args.out)
        print(render_summary(reports))
        print(f"results: {out}")
        return 0

    if args.cmd == "redteam":
        from clearledger.eval.redteam import render_redteam, run_redteam, save_redteam

        results = run_redteam(generate_world(seed))
        print(render_redteam(results))
        print(f"results: {save_redteam(results, args.out)}")
        return 0

    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("clearledger.api.app:app", host=args.host, port=args.port)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
