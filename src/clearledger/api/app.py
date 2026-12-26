"""FastAPI app: the AP clerk's workbench, backed by the agent and Hindsight.

Run: `clearledger serve` (or `uvicorn clearledger.api.app:app`).

  cases.py       the workbench: step, decide, ask       workbench.py  its state
  documents.py   sample PDFs and uploads                schemas.py    request bodies
  heist.py       Rob the Agent                          views.py      JSON for the UI
  pages.py       HTML and icons                         security.py   what guards all of it
"""

from __future__ import annotations

import json
import threading

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from clearledger.api import auth, cases, documents, heist, pages
from clearledger.api.errors import invalid_request
from clearledger.api.security import SecurityMiddleware
from clearledger.api.workbench import Workbench
from clearledger.config import Settings
from clearledger.eval.replay import RESULTS_DIR

settings = Settings.from_env()
_bench: Workbench | None = None
_bench_lock = threading.Lock()


def bench() -> Workbench:
    global _bench
    with _bench_lock:  # two first visitors must not both build it (each build wipes the bank)
        if _bench is None:
            _bench = Workbench(settings)
        return _bench


app = FastAPI(title="ClearLedger", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SecurityMiddleware, access_code=settings.access_code)
app.add_exception_handler(RequestValidationError, invalid_request)
app.state.auth = auth.Auth(lambda: settings)
if settings.users_file:
    app.state.auth.users.check()
app.state.bench = lambda: bench()
app.state.heist = heist.ArenaHost(lambda: settings)
app.include_router(auth.router)
app.include_router(pages.router)
for module in (cases, documents, heist):
    app.include_router(module.router, dependencies=[auth.members_only])
app.mount("/static", StaticFiles(directory=pages.WEB_DIR), name="static")


@app.get("/api/eval")
def eval_results() -> list[dict]:
    path = RESULTS_DIR / "results.json"
    if not path.exists():
        return []
    return json.loads(path.read_text())


@app.get("/api/health")
def health() -> dict:
    """Liveness for the hosting platform; does not touch memory or the LLM."""
    return {"ok": True}
