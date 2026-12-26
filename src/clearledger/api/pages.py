"""The HTML pages, their files, and the icons browsers ask for by fixed path.

A page and its styles must come from the same version. Without instructions a browser may keep
an old stylesheet and apply it to a new page, which looks broken. So pages are always checked
for changes, and they ask for each file by a fingerprint of its contents (`?v=...`): a changed
file has a new address, and an unchanged one never needs to be fetched again.
"""

from __future__ import annotations

import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

WEB_DIR = Path(__file__).resolve().parents[3] / "web"
router = APIRouter()
CHECK_FIRST = "no-cache"  # keep a copy, but ask whether it is still current
KEEP = "public, max-age=31536000, immutable"
_STATIC = re.compile(r'(?<=")/static/([\w./-]+)(?=")')


@lru_cache(maxsize=256)
def _fingerprint(path: Path, _changed: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def version_of(name: str) -> str:
    path = WEB_DIR / name
    return _fingerprint(path, path.stat().st_mtime_ns)


def _page(name: str) -> HTMLResponse:
    html = (WEB_DIR / name).read_text()
    html = _STATIC.sub(lambda m: f"{m[0]}?v={version_of(m[1])}", html)
    # Chat apps need the full address of the preview picture. Render tells us our own.
    site = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    html = html.replace('content="/static/', f'content="{site}/static/')
    return HTMLResponse(html, headers={"Cache-Control": CHECK_FIRST})


class PageFiles(StaticFiles):
    """Kept for good under the current fingerprint, checked every time under any other address."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        current = (
            response.status_code in (200, 304)
            and scope["query_string"].decode("latin-1") == f"v={version_of(path)}"
        )
        response.headers["Cache-Control"] = KEEP if current else CHECK_FIRST
        return response


@router.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "favicon.ico", media_type="image/x-icon")


@router.get("/apple-touch-icon.png", include_in_schema=False)
def apple_touch_icon() -> FileResponse:
    """iOS and Safari ask for this path directly, without reading the page's <link>."""
    return FileResponse(WEB_DIR / "apple-touch-icon.png", media_type="image/png")


@router.get("/")
def landing() -> HTMLResponse:
    return _page("landing.html")


@router.get("/app")
def workbench() -> HTMLResponse:
    return _page("index.html")


@router.get("/heist")
def heist_page() -> HTMLResponse:
    return _page("heist.html")
