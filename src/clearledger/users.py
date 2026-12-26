"""The people who may sign in, kept in a JSON file that only `clearledger user` writes.

Passwords are not in it: only a salted scrypt hash, which is slow to guess on purpose. The file
is read again whenever it changes, so removing someone or changing a password signs them out
at once.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from clearledger.agent.case import AGENT_NAME

MIN_PASSWORD = 10
LOGIN = re.compile(r"[a-z0-9][a-z0-9._-]{1,31}")
_N, _R, _P = 2**15, 8, 1  # about 32 MB and a tenth of a second for each guess
_one_at_a_time = threading.Lock()  # 40 sign-ins at once would need over a gigabyte


class UsersError(ValueError):
    """The users file or a new user is not acceptable."""


@dataclass(frozen=True)
class User:
    login: str
    name: str  # what decisions are signed with
    password_hash: str = field(repr=False)
    admin: bool = False  # may also wipe the memory and copy lessons from the game


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    with _one_at_a_time:
        key = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, maxmem=2**26, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"


def matches(password: str, stored: str) -> bool:
    salt = base64.b64decode(stored.split("$")[1])
    return secrets.compare_digest(hash_password(password, salt), stored)


_NOBODY = hash_password(secrets.token_urlsafe())  # so that unknown names take as long to refuse


class UserFile:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._stamp: tuple[int, int] | None = None
        self._users: dict[str, User] = {}
        self._lock = threading.Lock()

    def all(self) -> dict[str, User]:
        """Everyone by login. A file that cannot be read lets nobody in."""
        with self._lock:
            try:
                info = self.path.stat()
                stamp = (info.st_mtime_ns, info.st_size)
                if stamp != self._stamp:
                    self._users = _parse(self.path.read_text())
                    self._stamp = stamp
            except (OSError, UsersError):
                self._users, self._stamp = {}, None
            return self._users

    def check(self) -> None:
        """Say at start-up what is wrong, instead of refusing everyone later."""
        try:
            users = _parse(self.path.read_text())
        except OSError as err:
            raise UsersError(f"cannot read the users file {self.path}: {err.strerror}") from err
        if not users:
            raise UsersError(f"{self.path} has no users; add one with: clearledger user add")

    def authenticate(self, login: str, password: str) -> User | None:
        user = self.all().get(login.strip().casefold())
        correct = matches(password, user.password_hash if user else _NOBODY)
        return user if user and correct else None

    def add(self, login: str, name: str, password: str, *, admin: bool = False) -> User:
        """Add someone, or replace their name, role and password."""
        login, name = login.strip().casefold(), " ".join(name.split())
        if not LOGIN.fullmatch(login):
            raise UsersError("a login is 2 to 32 letters, digits, dots, dashes or underscores")
        if not 1 <= len(name) <= 80 or name.casefold() == AGENT_NAME.casefold():
            raise UsersError("this name cannot be used")
        if len(password) < MIN_PASSWORD or password.casefold() in (login, name.casefold()):
            raise UsersError(f"a password needs {MIN_PASSWORD} characters and cannot be the name")
        users = dict(_parse(self.path.read_text())) if self.path.exists() else {}
        if any(u.name.casefold() == name.casefold() for u in users.values() if u.login != login):
            raise UsersError(f"{name} already has another login; decisions must name one person")
        users[login] = User(login, name, hash_password(password), admin)
        self._save(users)
        return users[login]

    def remove(self, login: str) -> bool:
        users = dict(_parse(self.path.read_text()))
        if users.pop(login.strip().casefold(), None) is None:
            return False
        self._save(users)
        return True

    def _save(self, users: dict[str, User]) -> None:
        """Written beside the file and swapped in, readable by its owner only."""
        content = json.dumps([asdict(u) for u in users.values()], indent=1) + "\n"
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".users-")
        with os.fdopen(handle, "w") as out:
            out.write(content)
        os.replace(temporary, self.path)


def _parse(text: str) -> dict[str, User]:
    try:
        users = [User(**entry) for entry in json.loads(text)]
        if not all(re.fullmatch(r"scrypt\$[\w+/=]+\$[\w+/=]+", u.password_hash) for u in users):
            raise UsersError("the users file has a damaged password entry")
        return {u.login: u for u in users}
    except (TypeError, AttributeError, json.JSONDecodeError) as err:
        raise UsersError("the users file is damaged") from err
