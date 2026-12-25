"""Routes for Rob the Agent: a sandbox whose memory is separate from the workbench's."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from clearledger.api.errors import memory_unavailable
from clearledger.api.security import costly
from clearledger.api.views import antibody_view, arena_view
from clearledger.config import Settings, build_memory
from clearledger.data.generator import generate_world
from clearledger.simulation.heist import Arena

if TYPE_CHECKING:
    from clearledger.api.app import Workbench

log = logging.getLogger(__name__)


class AttackRequest(BaseModel):
    trick: str = Field(max_length=40)
    vendor_id: str = Field(max_length=40)
    amount: float | None = Field(None, gt=0)


def new_arena(settings: Settings) -> Arena:
    world = generate_world(settings.seed)
    if settings.memory_backend == "hindsight":
        try:
            bank = replace(settings, bank_id=f"{settings.bank_id}-heist")  # its own bank
            return Arena(world, live=build_memory(bank))
        except Exception as err:  # the page says which memory is in use
            log.warning("Hindsight unavailable, the arena uses offline memory: %s", err)
    return Arena(world)


def heist_router(
    get_settings: Callable[[], Settings], get_bench: Callable[[], Workbench], benchmark: Path
) -> APIRouter:
    router = APIRouter(prefix="/api/heist")
    lock = threading.Lock()
    arena: Arena | None = None

    def current() -> Arena:
        """Call with `lock` held."""
        nonlocal arena
        if arena is None:
            arena = new_arena(get_settings())
        return arena

    @router.get("")
    def state() -> dict:
        with lock:
            view = arena_view(current())
        results = json.loads(benchmark.read_text()) if benchmark.exists() else None
        return view | {"benchmark": results}

    @router.post("/attack", dependencies=[Depends(costly)])
    def attack(req: AttackRequest) -> dict:
        with lock:
            try:
                current().attack(req.trick, req.vendor_id, req.amount)
            except (KeyError, ValueError) as err:
                raise HTTPException(422, f"invalid attack: {err}") from err
            except Exception as err:
                raise memory_unavailable(err) from err
            return arena_view(current())

    @router.post("/attempts/{attempt_id}/report", dependencies=[Depends(costly)])
    def report(attempt_id: int) -> dict:
        with lock:
            try:
                current().report(attempt_id)
            except KeyError as err:
                raise HTTPException(404, "unknown attempt") from err
            except Exception as err:  # nothing was marked as learned: retry
                raise memory_unavailable(err) from err
            return arena_view(current())

    @router.post("/attempts/{attempt_id}/explain", dependencies=[Depends(costly)])
    def explain(attempt_id: int) -> dict:
        """Separate from the report, and outside the lock: it is slow and changes nothing."""
        with lock:
            playing = current()
        try:
            playing.explain(attempt_id)
        except KeyError as err:
            raise HTTPException(404, "unknown attempt") from err
        except Exception as err:
            raise memory_unavailable(err) from err
        return arena_view(playing)

    @router.post("/reset", dependencies=[Depends(costly)])
    def reset() -> dict:
        nonlocal arena
        with lock:
            arena = None
            return arena_view(current())

    @router.post("/vaccinate", dependencies=[Depends(costly)])
    def vaccinate() -> dict:
        """Copy the arena's antibodies into the workbench's memory (Hindsight when live)."""
        with lock:
            antibodies = list(current().antibodies)
        bench = get_bench()
        with bench.lock:
            sim = bench.sim
            learned = [replace(a, learned_on=sim.today) for a in antibodies]
            try:
                sim.agent.learn_antibodies(learned)
            except Exception as err:
                raise memory_unavailable(err) from err
        return {"memory": sim.memory.name, "antibodies": [antibody_view(a) for a in learned]}

    return router
