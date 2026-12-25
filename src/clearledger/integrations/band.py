"""BAND (band.ai) as the clerk's inbox: escalations go to a Band room, replies teach the agent.

    agent escalates ──► Band room: "@clerk #3 Venkateswara freight ₹5,000 ... reply approve/…"
                                     │
    clerk replies in Band desktop:  "@ClearLedger approve #3 contract v1 allows freight"
                                     │
    poller claims the message ──► Simulation.human_resolve ──► Hindsight retain
                                     │
    agent confirms in the room:     "Learned. Stored in memory; next time I can act alone."

Uses the Band Agent REST API directly (`X-API-Key` header) so it runs on any Python the app
runs on; the official SDK is built around LLM adapters, and this bridge needs none. The
human must start their reply with an @mention of the agent so Band delivers it.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import httpx

from clearledger.agent.service import CaseFile, ExceptionCase
from clearledger.domain.models import Resolution
from clearledger.simulation.session import ForbiddenDecision

log = logging.getLogger(__name__)

DEFAULT_URL = "https://app.band.ai/api/v1/agent"
ROOM_TITLE = "ClearLedger · AP escalations"

# "approve #3 contract allows it", "dispute 3: not on the PO", "@[[uuid]] hold #2 waiting GRN"
_REPLY = re.compile(
    r"^\s*(?P<verb>approve|approved|hold|dispute|block|reject)\b[\s:,-]*"
    r"(?:#?(?P<ref>\d+)\b)?[\s:,-]*(?P<note>.*)$",
    re.IGNORECASE | re.DOTALL,
)
_VERBS = {
    "approve": Resolution.APPROVE,
    "approved": Resolution.APPROVE,
    "hold": Resolution.HOLD,
    "dispute": Resolution.DISPUTE,
    "reject": Resolution.DISPUTE,
    "block": Resolution.BLOCK,
}
_DONE = {
    Resolution.APPROVE: "approved",
    Resolution.HOLD: "put on hold",
    Resolution.DISPUTE: "disputed",
    Resolution.BLOCK: "blocked",
}
_TICKET = re.compile(r"#(\d+) needs you")
_MENTION = re.compile(r"@\[\[[^\]]*\]\]|@[\w.-]+(?:/[\w.-]+)?")  # handles look like owner/agent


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

    def _call(self, method: str, path: str, **kw) -> dict | None:
        r = self._http.request(method, path, **kw)
        if r.status_code == 204:
            return None
        if r.status_code >= 400:
            raise BandError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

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
        reply = self._call("GET", f"/chats/{chat_id}/messages/next")
        if not reply:
            return None
        return reply.get("data") or None

    def mark(self, chat_id: str, message_id: str, status: str, error: str = "") -> None:
        kw = {"json": {"error": error}} if status == "failed" else {}
        self._call("POST", f"/chats/{chat_id}/messages/{message_id}/{status}", **kw)


Apply = Callable[[str, str, Resolution, str, str], None]  # invoice, type, resolution, by, note


@dataclass
class Ticket:
    ref: int
    invoice_id: str
    exception_type: str
    vendor: str
    open: bool = True


@dataclass
class BandBridge:
    client: BandClient
    apply: Apply
    poll_interval_s: float = 3.0
    status: str = "starting"
    error: str | None = None
    agent: dict = field(default_factory=dict)
    human: dict = field(default_factory=dict)
    chat_id: str | None = None
    tickets: dict[int, Ticket] = field(default_factory=dict)
    sent: int = 0
    learned: int = 0
    _next_ref: int = 1
    _stop: threading.Event = field(default_factory=threading.Event)
    _io: threading.Lock = field(default_factory=threading.Lock)
    _out: ThreadPoolExecutor = field(
        default_factory=lambda: ThreadPoolExecutor(1, thread_name_prefix="band-out")
    )

    # ---- setup ----------------------------------------------------------------------
    def connect(self, chat_id: str | None = None, human_id: str | None = None) -> None:
        """Find or create the escalation room and make sure the human is in it."""
        try:
            self.agent = self.client.me()
            human_id = human_id or self.agent.get("owner_uuid")
            if not human_id:
                raise BandError("no human to escalate to: set BAND_HUMAN_ID")
            if not chat_id:
                existing = [c for c in self.client.chats() if c.get("title") == ROOM_TITLE]
                chat_id = (
                    existing[0]["id"] if existing else self.client.create_chat(ROOM_TITLE)["id"]
                )
            self.chat_id = chat_id
            members = {p.get("id"): p for p in self.client.participants(chat_id)}
            self.human = members.get(human_id) or self.client.add_participant(chat_id, human_id)
            self.human.setdefault("id", human_id)
            self._next_ref = self._last_ref() + 1
            self.status, self.error = "connected", None
            log.info("Band: escalations go to room %s (%s)", chat_id, self.human.get("handle"))
        except (BandError, httpx.HTTPError, KeyError, TypeError) as err:
            self.status, self.error = "error", str(err)[:300]
            log.warning("Band unavailable, escalations stay in the workbench: %s", err)

    def _last_ref(self) -> int:
        """Continue numbering after a restart, so the room never shows two #1s."""
        try:
            recent = self.client.recent_messages(self.chat_id)
        except (BandError, httpx.HTTPError, KeyError, TypeError):
            return 0
        refs = [
            int(m.group(1))
            for msg in recent
            if msg.get("sender_id") == self.agent.get("id")
            and (m := _TICKET.search(msg.get("content") or ""))
        ]
        return max(refs, default=0)

    @property
    def ready(self) -> bool:
        return self.status == "connected"

    def snapshot(self) -> dict:
        return {
            "status": self.status,
            "error": self.error,
            "agent": self.agent.get("handle") or self.agent.get("name"),
            "human": self.human.get("name") or self.human.get("handle"),
            "room": ROOM_TITLE if self.chat_id else None,
            "sent": self.sent,
            "learned": self.learned,
            "open": sorted(t.ref for t in list(self.tickets.values()) if t.open),
        }

    def ticket_for(self, invoice_id: str, exception_type: str) -> int | None:
        """The open ticket for this exception, if one was posted."""
        for t in list(self.tickets.values()):
            if t.open and (t.invoice_id, t.exception_type) == (invoice_id, exception_type):
                return t.ref
        return None

    # ---- outbound -------------------------------------------------------------------
    def escalate(self, case: CaseFile) -> list[int]:
        """Post every open exception of `case` to the room; returns the ticket numbers."""
        if not self.ready:
            return []
        refs = []
        for exc in case.exceptions:
            if not exc.open or self.ticket_for(case.invoice.id, exc.exception.type.value):
                continue
            ref = self._next_ref
            ticket = Ticket(ref, case.invoice.id, exc.exception.type.value, case.vendor.name)
            name = self.agent.get("name") or "ClearLedger"
            if self._say(_escalation_text(ref, case, exc, name)):
                self.tickets[ref] = ticket
                self._next_ref += 1
                self.sent += 1
                refs.append(ref)
        return refs

    def closed_elsewhere(self, invoice_id: str, exception_type: str, by: str) -> None:
        """A decision made in the workbench: close the ticket so the room stays truthful."""
        ref = self.ticket_for(invoice_id, exception_type)
        if ref:
            self.tickets[ref].open = False
            self._say(f"#{ref} was decided in the workbench by {by}. Stored in memory.")

    def restarted(self) -> None:
        """The workbench was reset: open tickets refer to cases that no longer exist."""
        if any(t.open for t in self.tickets.values()):
            for t in self.tickets.values():
                t.open = False
            self._say("The workbench was restarted; earlier open cases are closed.")

    def later(self, fn: Callable, *args) -> None:
        """Run a Band call off the request thread, in order."""
        if self.ready:
            self._out.submit(fn, *args)

    def _say(self, text: str) -> bool:
        try:
            with self._io:
                self.client.send(self.chat_id, text, self.human)
            return True
        except (BandError, httpx.HTTPError) as err:
            log.warning("Band send failed: %s", err)
            self.error = str(err)[:300]
            return False

    # ---- inbound --------------------------------------------------------------------
    def poll_once(self) -> int:
        """Handle every waiting reply; returns how many were handled."""
        if not self.ready:
            return 0
        handled = 0
        while not self._stop.is_set():
            with self._io:
                msg = self.client.next_message(self.chat_id)
            if not msg:
                return handled
            mid = msg["id"]
            try:
                self.client.mark(self.chat_id, mid, "processing")
                if msg.get("sender_type") != "Agent":
                    self._say(self._handle(msg))
                self.client.mark(self.chat_id, mid, "processed")
            except (BandError, httpx.HTTPError) as err:
                log.warning("Band message %s failed: %s", mid, err)
                with contextlib.suppress(BandError, httpx.HTTPError):
                    self.client.mark(self.chat_id, mid, "failed", str(err)[:200])
                return handled
            handled += 1
        return handled

    def _handle(self, msg: dict) -> str:
        text = _MENTION.sub(" ", msg.get("content") or "").strip()
        m = _REPLY.match(text)
        if not m:
            return (
                "I did not understand that. Reply like: approve #3 contract allows freight "
                "(verbs: approve, hold, dispute, block)."
            )
        open_refs = [t.ref for t in self.tickets.values() if t.open]
        ref = int(m["ref"]) if m["ref"] else (open_refs[-1] if len(open_refs) == 1 else None)
        if ref is None:
            listed = ", ".join(f"#{r}" for r in open_refs) or "none"
            example = open_refs[-1] if open_refs else 1
            return f"Which case? Open: {listed}. Reply like: approve #{example} <reason>."
        ticket = self.tickets.get(ref)
        if ticket is None:
            return f"There is no case #{ref}."
        if not ticket.open:
            return f"#{ref} is already closed."
        note = m["note"].strip()
        if len(note) < 3:
            verb = m["verb"].lower()
            return (
                f"Please add the reason, e.g. {verb} #{ref} <why>. The reason is what I learn from."
            )
        clerk = f"{msg.get('sender_name') or 'Band user'} (via Band)"
        try:
            self.apply(
                ticket.invoice_id,
                ticket.exception_type,
                _VERBS[m["verb"].lower()],
                clerk,
                note[:500],
            )
        except ForbiddenDecision as err:
            return f"#{ref}: {err}"
        except KeyError:
            ticket.open = False
            return f"#{ref} no longer exists (the workbench was reset)."
        except Exception:  # e.g. memory is down; the ticket stays open
            log.exception("could not apply the Band decision on #%s", ref)
            return f"I could not save the decision on #{ref}. Please send it again."
        ticket.open = False
        self.learned += 1
        done = _DONE[_VERBS[m["verb"].lower()]]
        return (
            f'#{ref} {done}: "{note[:120]}". Learned and stored in memory; the next time '
            f"{ticket.vendor} has this exception I can weigh your decision."
        )

    # ---- background loop ------------------------------------------------------------
    def start(self) -> None:
        threading.Thread(target=self._run, name="band-bridge", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.poll_interval_s):
            try:
                self.poll_once()
            except Exception as err:  # never let the poller die
                log.warning("Band poll failed: %s", err)


def _escalation_text(ref: int, case: CaseFile, exc: ExceptionCase, agent_name: str) -> str:
    inv = case.invoice
    reason = exc.decision.reasons[-1] if exc.decision.reasons else "needs a human decision"
    reason = reason.rstrip(". ")
    kind = exc.exception.type.value.replace("_", " ").lower()
    stale = sum(1 for p in exc.precedents if p.stale)
    hint = (
        f" Past decisions: {len(exc.precedents)} ({stale} stale)."
        if exc.precedents
        else " No past decisions for this yet."
    )
    return (
        f"#{ref} needs you: {case.vendor.name}, invoice {inv.invoice_number} "
        f"(₹{inv.total:,.0f}, PO {inv.po_number}).\n"
        f"{kind}: {exc.exception.summary.rstrip('. ')}.\n"
        f"Why I did not decide: {reason}.{hint}\n"
        f"Reply: tag {agent_name}, then approve #{ref} <reason>   (or hold / dispute / block)"
    )
