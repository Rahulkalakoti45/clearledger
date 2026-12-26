"""Is the site up, and how well does the agent do. Neither touches memory or the LLM."""

from __future__ import annotations

import json

from fastapi import APIRouter

from clearledger.eval.replay import RESULTS_DIR

router = APIRouter()


@router.get("/api/health")
async def health() -> dict:
    """Async on purpose: it answers even when every worker thread is busy. Otherwise the hosting
    platform would take a busy site for a dead one and restart it."""
    return {"ok": True}


@router.get("/api/eval")
def eval_results() -> list[dict]:
    path = RESULTS_DIR / "results.json"
    return json.loads(path.read_text()) if path.exists() else []
