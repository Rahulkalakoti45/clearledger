"""Routes for Rob the Agent: a sandbox whose memory is separate from the workbench's."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from clearledger.agent import fraud
from clearledger.api.auth import admins_only
from clearledger.api.errors import memory_unavailable
from clearledger.api.heist_views import antibody_view, arena_view
from clearledger.api.schemas import AttackRequest
from clearledger.api.security import costly
from clearledger.api.workbench import Bench
from clearledger.config import Settings, build_memory
from clearledger.data.generator import generate_world
from clearledger.eval.replay import RESULTS_DIR
from clearledger.simulation.heist import Arena

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/heist")
spends_credits = [Depends(costly)]


class ArenaHost:
    """Owns the arena everyone plays in, builds it on first use, one player at a time."""

    def __init__(self, get_settings: Callable[[], Settings]) -> None:
        self._get_settings = get_settings
        self._lock = threading.Lock()
        self._arena: Arena | None = None

    @contextmanager
    def playing(self) -> Iterator[Arena]:
        with self._lock:
            if self._arena is None:
                self._arena = _new_arena(self._get_settings())
            yield self._arena

    def reset(self) -> None:
        with self._lock:
            if self._arena is not None:
                self._arena.close()
            self._arena = None


def _new_arena(settings: Settings) -> Arena:
    world = generate_world(settings.seed)
    if settings.memory_backend == "hindsight":
        try:
            bank = replace(settings, bank_id=f"{settings.bank_id}-heist")  # its own bank
            return Arena(world, live=build_memory(bank))
        except Exception as err:  # the page says which memory is in use
            log.warning("Hindsight unavailable, the arena uses offline memory: %s", err)
    return Arena(world)


def _host(request: Request) -> ArenaHost:
    return request.app.state.heist


Host = Annotated[ArenaHost, Depends(_host)]


@contextmanager
def _http_errors(*, invalid: str | None = None) -> Iterator[None]:
    """`invalid` explains bad input; without it, a missing key is an unknown attempt."""
    try:
        yield
    except (KeyError, ValueError) as err:
        if invalid:
            raise HTTPException(422, f"{invalid}: {err}") from err
        if isinstance(err, KeyError):
            raise HTTPException(404, "unknown attempt") from err
        raise memory_unavailable(err) from err
    except Exception as err:
        raise memory_unavailable(err) from err


@router.get("")
def state(host: Host) -> dict:
    with host.playing() as arena:
        view = arena_view(arena)
    path = RESULTS_DIR / "redteam.json"
    return view | {"benchmark": json.loads(path.read_text()) if path.exists() else None}


@router.post("/attack", dependencies=spends_credits)
def attack(host: Host, req: AttackRequest) -> dict:
    with host.playing() as arena, _http_errors(invalid="invalid attack"):
        arena.attack(req.trick, req.vendor_id, req.amount)
        return arena_view(arena)


@router.post("/attempts/{attempt_id}/report", dependencies=spends_credits)
def report(host: Host, attempt_id: int) -> dict:
    with host.playing() as arena, _http_errors():
        arena.report(attempt_id)
        return arena_view(arena)


@router.post("/attempts/{attempt_id}/explain", dependencies=spends_credits)
def explain(host: Host, attempt_id: int) -> dict:
    """Separate from the report, and outside the lock: it is slow and changes nothing."""
    with host.playing() as arena:
        pass
    with _http_errors():
        arena.explain(attempt_id)
    return arena_view(arena)


@router.post("/reset", dependencies=spends_credits)
def reset(host: Host) -> dict:
    host.reset()
    with host.playing() as arena:
        return arena_view(arena)


@router.post("/vaccinate", dependencies=[admins_only, *spends_credits])
def vaccinate(host: Host, wb: Bench) -> dict:
    """Copy the arena's antibodies into the workbench's memory (Hindsight when live)."""
    with host.playing() as arena:
        antibodies = list(arena.antibodies)
    with wb.lock, _http_errors():
        learned = [replace(a, learned_on=wb.sim.today) for a in antibodies]
        fraud.learn(wb.sim.memory, learned)
    return {"memory": wb.sim.memory.name, "antibodies": [antibody_view(a) for a in learned]}
