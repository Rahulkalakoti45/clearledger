"""The same problem, judged again without memory and by an AI that only copies the past.

Nothing here is written for show: both answers come from the rules the eval uses, applied to
exactly what was recalled when the bill came in. No memory is read or changed.
"""

from __future__ import annotations

from datetime import date

from clearledger.agent.case import ExceptionCase
from clearledger.agent.modes import MODES
from clearledger.agent.policy import Decision, decide
from clearledger.agent.precedents import analyze


def without_memory(exc_case: ExceptionCase, today: date, contract_version: int) -> Decision:
    return _judge("stateless", exc_case, today, contract_version)


def copying_the_past(exc_case: ExceptionCase, today: date, contract_version: int) -> Decision:
    return _judge("naive-memory", exc_case, today, contract_version)


def _judge(name: str, exc_case: ExceptionCase, today: date, contract_version: int) -> Decision:
    mode = MODES[name]
    recalled = [(p.record, p.memory_id) for p in exc_case.precedents] if mode.uses_memory else []
    analysis = analyze(
        exc_case.exception,
        recalled,
        today=today,
        current_contract_version=contract_version,
        config=mode.analysis,
    )
    return decide(exc_case.exception, analysis, mode.policy)
