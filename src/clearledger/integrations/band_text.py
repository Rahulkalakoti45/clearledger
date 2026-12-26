"""What is said in the Band room, and how a clerk's reply is understood."""

from __future__ import annotations

import re

from clearledger.agent.case import CaseFile, ExceptionCase
from clearledger.domain.models import Resolution

# "approve #3 contract allows it", "dispute 3: not on the PO", "@[[uuid]] hold #2 waiting GRN"
REPLY = re.compile(
    r"^\s*(?P<verb>approve|approved|hold|dispute|block|reject)\b[\s:,-]*"
    r"(?:#?(?P<ref>\d+)\b)?[\s:,-]*(?P<note>.*)$",
    re.IGNORECASE | re.DOTALL,
)
VERBS = {
    "approve": Resolution.APPROVE,
    "approved": Resolution.APPROVE,
    "hold": Resolution.HOLD,
    "dispute": Resolution.DISPUTE,
    "reject": Resolution.DISPUTE,
    "block": Resolution.BLOCK,
}
DONE = {
    Resolution.APPROVE: "approved",
    Resolution.HOLD: "put on hold",
    Resolution.DISPUTE: "disputed",
    Resolution.BLOCK: "blocked",
}
TICKET = re.compile(r"#(\d+) needs you")
MENTION = re.compile(r"@\[\[[^\]]*\]\]|@[\w.-]+(?:/[\w.-]+)?")  # handles look like owner/agent


def escalation_text(ref: int, case: CaseFile, exc: ExceptionCase, agent_name: str) -> str:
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
