"""Upstream failures are logged in full and shown to visitors without details."""

from __future__ import annotations

import logging

from fastapi import HTTPException

log = logging.getLogger(__name__)


def memory_unavailable(err: Exception) -> HTTPException:
    log.error("memory call failed", exc_info=err)
    return HTTPException(502, "Memory is unavailable right now. Nothing was saved; try again.")
