"""The HTML pages and the icons browsers ask for by fixed path."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

WEB_DIR = Path(__file__).resolve().parents[3] / "web"
router = APIRouter()


@router.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    return FileResponse(WEB_DIR / "favicon.ico", media_type="image/x-icon")


@router.get("/apple-touch-icon.png", include_in_schema=False)
def apple_touch_icon() -> FileResponse:
    """iOS and Safari ask for this path directly, without reading the page's <link>."""
    return FileResponse(WEB_DIR / "apple-touch-icon.png", media_type="image/png")


@router.get("/")
def landing() -> FileResponse:
    return FileResponse(WEB_DIR / "landing.html")


@router.get("/app")
def workbench() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@router.get("/heist")
def heist_page() -> FileResponse:
    return FileResponse(WEB_DIR / "heist.html")
