"""FastAPI app: the AP clerk's workbench, backed by the agent and Hindsight.

Run: `clearledger serve` (or `uvicorn --factory clearledger.api.app:create_app`).

  cases.py       the workbench: step, decide, ask       workbench.py  its state
  documents.py   sample PDFs and uploads                schemas.py    request bodies
  company.py     a company's own vendors and orders
  heist.py       Rob the Agent                          views.py      JSON for the UI
  pages.py       HTML and icons                         security.py   what guards all of it
  status.py      health and measured results            auth.py       personal sign-in
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from clearledger.api import auth, cases, company, documents, heist, pages, status
from clearledger.api.errors import invalid_request
from clearledger.api.security import SecurityMiddleware
from clearledger.api.workbench import BenchHost
from clearledger.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """A complete site. Everything it remembers hangs on `app.state`, nothing on this module."""
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="ClearLedger", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(
        SecurityMiddleware,
        access_code=settings.access_code,
        local_only=settings.own_data and settings.users_file is None,
    )
    app.exception_handler(RequestValidationError)(invalid_request)
    app.state.auth = auth.Auth(settings.users_file)
    app.state.bench = BenchHost(settings)
    app.state.heist = heist.ArenaHost(settings)
    for module in (auth, pages, status):
        app.include_router(module.router)
    for module in (cases, company, documents, heist):
        app.include_router(module.router, dependencies=[auth.members_only])
    app.mount("/static", pages.PageFiles(directory=pages.WEB_DIR), name="static")
    return app
