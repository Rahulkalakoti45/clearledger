"""Upstream failures are logged in full and shown to visitors without details."""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

log = logging.getLogger(__name__)


def memory_unavailable(err: Exception) -> HTTPException:
    log.error("memory call failed", exc_info=err)
    return HTTPException(502, "Memory is unavailable right now. Nothing was saved; try again.")


def invalid_request(_request: Request, err: RequestValidationError) -> JSONResponse:
    """One readable sentence. The framework's own answer repeats the input, and crashes on
    input that is not text."""
    problems = [
        f"{'.'.join(str(p) for p in e['loc'][1:]) or 'request'}: {e['msg']}" for e in err.errors()
    ]
    return JSONResponse({"detail": "; ".join(problems[:5])}, status_code=422)
