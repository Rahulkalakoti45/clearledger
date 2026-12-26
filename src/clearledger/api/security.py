"""What stands between the public internet and the workbench.

* response headers: a strict Content-Security-Policy, no framing, no MIME sniffing;
* a site open without sign-in for company data answers only to the name "localhost";
* writes are refused when they come from another website (CSRF);
* request bodies are cut off at a limit while they arrive, not after;
* calls that cost LLM or Hindsight credits share one rate limit;
* an optional access code (`CLEARLEDGER_ACCESS_CODE`) protects the whole site.
"""

from __future__ import annotations

import base64
import binascii
import secrets
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 5 * 1024 * 1024
THIS_COMPUTER = {"localhost", "127.0.0.1", "::1"}
OPEN_PATHS = {"/api/health"}  # the hosting platform calls this without credentials
HEADERS = {
    # Nothing inline, not even styles: injected markup can neither run nor disguise itself.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",  # browsers ignore it on plain http
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class SecurityMiddleware:
    def __init__(
        self, app: ASGIApp, access_code: str | None = None, *, local_only: bool = False
    ) -> None:
        self.app = app
        self.access_code = access_code
        self.local_only = local_only

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in HEADERS.items():
                    headers[name] = value
                if scope["path"].startswith("/api/"):
                    headers["Cache-Control"] = "no-store"
                    headers["Cross-Origin-Resource-Policy"] = "same-origin"
            await send(message)

        refusal = self._refuse(scope)
        if refusal is not None:
            await refusal(scope, receive, send_with_headers)
            return
        await self.app(scope, _limited(receive), send_with_headers)

    def _refuse(self, scope: Scope) -> JSONResponse | None:
        headers = Headers(scope=scope)
        if self.local_only and _host(headers) not in THIS_COMPUTER:
            # Another website can point its own name at this computer ("DNS rebinding"). The
            # browser then lets it read our pages, but still sends the name it was opened with.
            return JSONResponse({"detail": "open this site as localhost"}, status_code=403)
        if self.access_code and scope["path"] not in OPEN_PATHS:
            given = _password(headers.get("authorization", ""))
            if not secrets.compare_digest(given.encode(), self.access_code.encode()):
                return JSONResponse(
                    {"detail": "access code required"},
                    status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="ClearLedger", charset="UTF-8"'},
                )
        if scope["method"] not in ("GET", "HEAD", "OPTIONS") and _cross_site(headers):
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "files are limited to 5 MB"}, status_code=413)
        return None


def _host(headers: Headers) -> str | None:
    try:
        return urlsplit(f"//{headers.get('host', '')}").hostname
    except ValueError:
        return None


def _password(authorization: str) -> str:
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic":
        return ""
    try:
        return base64.b64decode(encoded).decode().partition(":")[2]
    except (binascii.Error, UnicodeDecodeError):
        return ""


def _cross_site(headers: Headers) -> bool:
    """Browsers always send one of these on a cross-site write; scripts like curl send neither."""
    if headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return True
    origin = headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != headers.get("host")


def _limited(receive: Receive) -> Receive:
    """Count the body as it arrives: a chunked request does not announce its size."""
    seen = 0

    async def limited() -> Message:
        nonlocal seen
        message = await receive()
        seen += len(message.get("body", b""))
        if seen > MAX_BODY_BYTES:
            raise HTTPException(413, "files are limited to 5 MB")
        return message

    return limited


class RateLimit:
    """A shared budget, not one per visitor: it caps what the public demo can cost."""

    def __init__(self, calls: int, seconds: float) -> None:
        self.calls, self.seconds = calls, seconds
        self._times: deque[float] = deque()
        self._lock = threading.Lock()

    def __call__(self) -> None:
        now = time.monotonic()
        with self._lock:
            while self._times and now - self._times[0] >= self.seconds:
                self._times.popleft()
            if len(self._times) >= self.calls:
                raise HTTPException(429, "Too many requests. Wait a minute and try again.")
            self._times.append(now)

    def reset(self) -> None:
        with self._lock:
            self._times.clear()


costly = RateLimit(calls=40, seconds=60)
# Cheap offline, but on Hindsight every step, decision and dossier is billed.
steps = RateLimit(calls=240, seconds=60)
