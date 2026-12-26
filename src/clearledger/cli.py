"""Command line: generate data, run the eval, serve the workbench.

clearledger generate            write the synthetic world to data/synthetic/world.json
clearledger eval [--memory M]   replay 90 days under three agents, write eval/results/
clearledger redteam             attack the agent, write eval/results/redteam.json
clearledger user add priya      let a person sign in (also: user remove, user list)
clearledger serve               start the web workbench on :8000
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

from clearledger.agent.modes import MODES
from clearledger.config import Settings, build_memory
from clearledger.data.generator import generate_world
from clearledger.eval.redteam import render_redteam, run_redteam, save_redteam
from clearledger.eval.replay import RESULTS_DIR, render_summary, run_mode, save_reports
from clearledger.users import UserFile, UsersError

ROOT = Path(__file__).resolve().parents[2]


def load_env_file(path: Path) -> None:
    """Read KEY=value lines. Variables already set in the environment win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _parser() -> argparse.ArgumentParser:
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
        default=RESULTS_DIR,
        help="where to write results.json, summary.md and the learning curve",
    )
    red = sub.add_parser("redteam", help="attack the agent and measure what gets through")
    red.add_argument("--seed", type=int, default=None)
    red.add_argument("--out", type=Path, default=RESULTS_DIR)
    usr = sub.add_parser("user", help="manage who may sign in")
    usr.add_argument("action", choices=["add", "remove", "list"])
    usr.add_argument("login", nargs="?")
    usr.add_argument("--name", help="full name, used to sign decisions")
    usr.add_argument("--admin", action="store_true", help="may also wipe the memory")
    usr.add_argument("--file", type=Path, default=None, help="default: CLEARLEDGER_USERS")
    srv = sub.add_parser("serve", help="run the web workbench")
    srv.add_argument("--port", type=int, default=8000)
    srv.add_argument(
        "--host",
        default="127.0.0.1",
        help="0.0.0.0 lets other devices on the network in (containers need it)",
    )
    return parser


def _generate(args: argparse.Namespace, settings: Settings) -> None:
    path = ROOT / "data" / "synthetic" / "world.json"
    world = generate_world(args.seed or settings.seed)
    world.save(path)
    print(f"wrote {len(world.invoices)} invoices, {len(world.truth)} labelled exceptions to {path}")


def _eval(args: argparse.Namespace, settings: Settings) -> None:
    world = generate_world(args.seed or settings.seed)
    backend = args.memory or settings.memory_backend
    total = len(world.invoices)

    def progress(case, sim) -> None:
        if sim.cursor % 20 == 0:
            print(f"  {sim.cursor}/{total} invoices", file=sys.stderr)

    reports = []
    for name in args.modes:
        print(f"replaying {total} invoices as '{name}' ({backend})...", file=sys.stderr)
        memory = partial(build_memory, settings, backend)
        reports.append(run_mode(world, MODES[name], memory, on_case=progress))
    out = save_reports(reports, args.out)
    print(render_summary(reports))
    print(f"results: {out}")


def _redteam(args: argparse.Namespace, settings: Settings) -> None:
    results = run_redteam(generate_world(args.seed or settings.seed))
    print(render_redteam(results))
    print(f"results: {save_redteam(results, args.out)}")


def _user(args: argparse.Namespace, settings: Settings) -> None:
    people = UserFile(args.file or settings.users_file or ROOT / "users.json")
    try:
        if args.action == "list":
            for user in people.all().values():
                print(f"{user.login:<16} {user.name}{'  (administrator)' if user.admin else ''}")
            return
        if not args.login:
            raise UsersError("which login? For example: clearledger user add priya")
        if args.action == "remove":
            print("removed" if people.remove(args.login) else "there is no such login")
            return
        name = args.name or input("Full name: ")
        password = getpass.getpass("Password (not shown): ")
        if password != getpass.getpass("Again: "):
            raise UsersError("the two passwords differ")
        user = people.add(args.login, name, password, admin=args.admin)
        print(f"{user.name} can now sign in as {user.login!r}.")
        if settings.users_file is None:
            print(f"To switch sign-in on, add to .env: CLEARLEDGER_USERS={people.path}")
    except (UsersError, OSError) as err:
        raise SystemExit(f"error: {err}") from err


def _serve(args: argparse.Namespace, settings: Settings) -> None:
    import uvicorn  # only this command needs a web server

    from clearledger.api.app import create_app

    if args.host in ("127.0.0.1", "localhost", "::1"):  # only this computer can open it
        settings = replace(settings, own_data=True)
    uvicorn.run(create_app(settings), host=args.host, port=args.port)


COMMANDS = {
    "generate": _generate,
    "eval": _eval,
    "redteam": _redteam,
    "user": _user,
    "serve": _serve,
}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.cmd in ("serve", "user"):
        load_env_file(ROOT / ".env")
    COMMANDS[args.cmd](args, Settings.from_env())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
