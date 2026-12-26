"""Personal sign-in. Off unless `CLEARLEDGER_USERS` names a users file: the public demo has none.

With sign-in on, the name on a decision is the signed-in person's, whatever the browser sends.
A session is a random token in a cookie that scripts cannot read; the server keeps the rest.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from clearledger.api.security import RateLimit
from clearledger.users import User, UserFile

COOKIE = "clearledger_session"
SESSION_S = 8 * 60 * 60  # a working day
MAX_SESSIONS = 1000
FAILURES, FAILURES_S = 10, 5 * 60  # for one login
MAX_FAILED = 500  # logins to keep count of; the limit on sign-ins allows 150 in that time

sign_ins = RateLimit(calls=30, seconds=60)


@dataclass(frozen=True)
class Session:
    login: str
    password_hash: str  # a changed password ends the session
    ends: float


class Auth:
    def __init__(self, users_file: Path | None) -> None:
        self.users = UserFile(users_file) if users_file else None
        if self.users:
            self.users.check()
        self._sessions: dict[str, Session] = {}
        self._failed: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def sign_in(self, login: str, password: str) -> tuple[str, User]:
        key, now = login.strip().casefold(), time.monotonic()
        with self._lock:
            if len(self._failed) >= MAX_FAILED:  # made-up logins must not fill the memory
                live = {k: t for k, t in self._failed.items() if t and now - t[-1] <= FAILURES_S}
                self._failed = defaultdict(deque, live)
            recent = self._failed[key]
            while recent and now - recent[0] > FAILURES_S:
                recent.popleft()
            if len(recent) >= FAILURES:
                raise HTTPException(429, "Too many wrong passwords. Try again in a few minutes.")
            recent.append(now)  # taken back below if the password is right
        user = self.users.authenticate(login, password) if self.users else None
        if user is None:
            raise HTTPException(401, "That login and password do not match.")
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._failed.pop(key, None)
            self._sessions = {t: s for t, s in self._sessions.items() if s.ends > now}
            while len(self._sessions) >= MAX_SESSIONS:
                self._sessions.pop(next(iter(self._sessions)))
            self._sessions[token] = Session(user.login, user.password_hash, now + SESSION_S)
        return token, user

    def user_of(self, token: str | None) -> User | None:
        session = self._sessions.get(token or "")
        if session is None or self.users is None or session.ends < time.monotonic():
            return None
        user = self.users.all().get(session.login)
        return user if user and user.password_hash == session.password_hash else None

    def sign_out(self, token: str | None) -> None:
        with self._lock:
            self._sessions.pop(token or "", None)


def _auth(request: Request) -> Auth:
    return request.app.state.auth


def _person(request: Request, auth: Annotated[Auth, Depends(_auth)]) -> User | None:
    """Who is acting. None only in the login-free demo; otherwise refuses strangers."""
    if auth.users is None:
        return None
    user = auth.user_of(request.cookies.get(COOKIE))
    if user is None:
        raise HTTPException(401, "Please sign in.")
    return user


Person = Annotated[User | None, Depends(_person)]


def _admin(person: Person) -> None:
    if person is not None and not person.admin:
        raise HTTPException(403, "Only an administrator can do this.")


members_only = Depends(_person)
admins_only = Depends(_admin)


# ---- routes ---------------------------------------------------------------------------------
router = APIRouter(prefix="/api/session")


class SignIn(BaseModel):
    login: str = Field(max_length=64)
    password: str = Field(max_length=200)


def _view(on: bool, user: User | None) -> dict:
    who = {"login": user.login, "name": user.name, "admin": user.admin} if user else None
    return {"sign_in": on, "user": who}


@router.get("")
def session(request: Request, auth: Annotated[Auth, Depends(_auth)]) -> dict:
    return _view(auth.users is not None, auth.user_of(request.cookies.get(COOKIE)))


@router.post("", dependencies=[Depends(sign_ins)])
def sign_in(
    req: SignIn, request: Request, response: Response, auth: Annotated[Auth, Depends(_auth)]
) -> dict:
    if auth.users is None:
        raise HTTPException(404, "This site has no sign-in.")
    auth.sign_out(request.cookies.get(COOKIE))
    token, user = auth.sign_in(req.login, req.password)
    # Behind a hosting platform the app itself sees plain http.
    secure = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
    response.set_cookie(
        COOKIE, token, max_age=SESSION_S, httponly=True, samesite="strict", secure=secure
    )
    return _view(True, user)


@router.delete("")
def sign_out(request: Request, response: Response, auth: Annotated[Auth, Depends(_auth)]) -> dict:
    auth.sign_out(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE)
    return _view(auth.users is not None, None)
