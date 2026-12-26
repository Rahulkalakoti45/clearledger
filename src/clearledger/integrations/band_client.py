"""The Band Agent REST API: the few calls that the bridge in band.py needs."""

from __future__ import annotations

import httpx

DEFAULT_URL = "https://app.band.ai/api/v1/agent"


class BandError(RuntimeError):
    pass


class BandClient:
    """The handful of Band Agent API calls the bridge needs."""

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"X-API-Key": api_key},
            timeout=20.0,
            transport=transport,
        )

    def _call(self, method: str, path: str, **kw) -> dict:
        """The answer, or {} when there is none."""
        r = self._http.request(method, path, **kw)
        if r.status_code == 204:
            return {}
        if r.status_code >= 400:
            raise BandError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else {}

    def me(self) -> dict:
        return self._call("GET", "/me")["data"]

    def chats(self) -> list[dict]:
        return self._call("GET", "/chats", params={"page_size": 100})["data"]

    def create_chat(self, title: str) -> dict:
        return self._call("POST", "/chats", json={"chat": {"title": title}})["data"]

    def participants(self, chat_id: str) -> list[dict]:
        return self._call("GET", f"/chats/{chat_id}/participants")["data"]

    def add_participant(self, chat_id: str, participant_id: str) -> dict:
        body = {"participant": {"participant_id": participant_id, "role": "member"}}
        return self._call("POST", f"/chats/{chat_id}/participants", json=body)["data"]

    def send(self, chat_id: str, content: str, mention: dict) -> None:
        body = {
            "message": {
                "content": f"@{mention['handle']} {content}",
                "mentions": [{k: mention[k] for k in ("id", "handle", "name") if k in mention}],
            }
        }
        self._call("POST", f"/chats/{chat_id}/messages", json=body)

    def recent_messages(self, chat_id: str) -> list[dict]:
        """The room's history, the agent's own posts included (`/messages` lists only
        messages addressed to the agent)."""
        return self._call("GET", f"/chats/{chat_id}/context")["data"] or []

    def next_message(self, chat_id: str) -> dict | None:
        return self._call("GET", f"/chats/{chat_id}/messages/next").get("data") or None

    def mark(self, chat_id: str, message_id: str, status: str, error: str = "") -> None:
        kw = {"json": {"error": error}} if status == "failed" else {}
        self._call("POST", f"/chats/{chat_id}/messages/{message_id}/{status}", **kw)
