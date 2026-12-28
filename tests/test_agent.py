"""Behaviour of the agent with memory: learning, staleness, drift, limits, outages."""

from __future__ import annotations

from datetime import date, timedelta

from conftest import TODAY, make_books, make_invoice

from clearledger.agent.case import AGENT_NAME
from clearledger.agent.compare import copying_the_past, without_memory
from clearledger.agent.policy import Outcome
from clearledger.agent.service import ApAgent
from clearledger.domain.models import Contract, ExceptionType, Resolution
from clearledger.memory.base import NullMemory
from clearledger.memory.local_store import LocalMemory


def teach(
    agent: ApAgent,
    n: int,
    resolution: Resolution,
    *,
    freight: float = 80.0,
    start: date = TODAY,
    price: float = 40.0,
) -> None:
    """Process n invoices and have a clerk resolve each escalation the same way."""
    for i in range(n):
        case = agent.process(
            make_invoice(
                number=f"T-{start}-{i}", freight=freight, price=price, on=start + timedelta(days=i)
            )
        )
        for exc in case.exceptions:
            if exc.open:
                agent.resolve(
                    case, exc, resolution, by="Priya", note="as usual", on=case.invoice.invoice_date
                )


def test_first_time_exception_is_escalated_as_novel():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    [exc] = agent.process(make_invoice(freight=80)).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED
    assert "NOVEL" in exc.decision.flags


def test_agent_learns_a_recurring_resolution_and_cites_it():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 3, Resolution.APPROVE)
    case = agent.process(make_invoice(number="NEW", freight=82, on=TODAY + timedelta(days=5)))
    [exc] = case.exceptions
    assert exc.decision.outcome is Outcome.AUTO_RESOLVED
    assert exc.final is Resolution.APPROVE and exc.resolved_by == AGENT_NAME
    assert len([p for p in exc.precedents if not p.stale]) == 3
    assert "T-" in exc.note  # the auto-resolution cites the invoices it relied on


def test_without_memory_nothing_is_ever_learned():
    agent = ApAgent(NullMemory(), make_books(received=10_000))
    teach(agent, 5, Resolution.APPROVE)
    [exc] = agent.process(make_invoice(number="NEW", freight=80)).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED


def test_contract_change_makes_old_precedents_stale():
    v2_from = TODAY + timedelta(days=10)
    v2 = Contract(
        vendor_id="V99",
        version=2,
        effective_from=v2_from,
        unit_prices={"BOX": 40.0},
        freight_included=True,
    )
    agent = ApAgent(LocalMemory(), make_books(received=10_000, extra_contracts=[v2]))
    teach(agent, 4, Resolution.APPROVE)
    [exc] = agent.process(make_invoice(number="AFTER", freight=80, on=v2_from)).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED
    assert "STALE_PRECEDENTS" in exc.decision.flags
    assert all(p.stale for p in exc.precedents)


def test_variance_above_anything_approved_is_escalated():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 4, Resolution.APPROVE, freight=60)  # 1.5%
    [exc] = agent.process(
        make_invoice(number="BIG", freight=200, on=TODAY + timedelta(5))
    ).exceptions  # 5%
    assert exc.decision.outcome is Outcome.ESCALATED


def test_rising_approved_prices_trigger_drift_guard():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    for i, price in enumerate([40.2, 40.36, 40.52, 40.68]):
        teach(agent, 1, Resolution.APPROVE, price=price, freight=0, start=TODAY + timedelta(days=i))
    [exc] = agent.process(
        make_invoice(number="CREEP", price=40.84, on=TODAY + timedelta(9))
    ).exceptions
    assert exc.exception.type is ExceptionType.PRICE_VARIANCE
    assert "DRIFT" in exc.decision.flags
    assert exc.decision.outcome is Outcome.ESCALATED


def test_a_very_slow_price_rise_cannot_climb_on_the_agents_own_approvals():
    """+0.05 points a bill is too slow for the drift guard. A person's approval sets the ceiling."""
    agent = ApAgent(LocalMemory(), make_books(received=100_000))
    teach(agent, 3, Resolution.APPROVE, price=40.20, freight=0)  # 0.5%
    alone = []
    for i in range(30):
        price = round(40.20 + 0.02 * i, 2)
        on = TODAY + timedelta(days=4 + i)
        [exc] = agent.process(make_invoice(number=f"SLOW-{i}", price=price, on=on)).exceptions
        if exc.decision.outcome is Outcome.ESCALATED:
            assert "OUTSIDE_LEARNED_RANGE" in exc.decision.flags
            break
        alone.append(exc.exception.variance_pct)
    assert alone and max(alone) <= 0.5 + agent.policy.range_tolerance_pct


def test_the_agents_own_decisions_count_less_than_a_persons():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 3, Resolution.APPROVE)
    on = TODAY + timedelta(days=3)
    agent.process(make_invoice(number="ALONE", freight=80, on=on))
    [exc] = agent.process(make_invoice(number="NEXT", freight=80, on=on)).exceptions
    [own] = [p for p in exc.precedents if p.record.by_agent]
    assert own.weight == agent.analysis.agent_weight  # same day, same charge
    assert own.weight < min(p.weight for p in exc.precedents if not p.record.by_agent)


def test_far_above_the_agreed_price_a_person_decides_whatever_was_approved_before():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 4, Resolution.APPROVE, price=41.2, freight=0)  # 3%, approved every time
    on = TODAY + timedelta(days=5)
    [exc] = agent.process(make_invoice(number="NEXT", price=41.2, on=on)).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED
    assert exc.decision.flags == ["ABOVE_PRICE_LIMIT"]
    assert exc.decision.recommended is Resolution.APPROVE  # still a suggestion


def test_conflicting_precedents_are_escalated():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 2, Resolution.APPROVE)
    teach(agent, 2, Resolution.DISPUTE, start=TODAY + timedelta(days=2))
    [exc] = agent.process(
        make_invoice(number="MIXED", freight=80, on=TODAY + timedelta(5))
    ).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED
    assert "CONFLICTING_PRECEDENTS" in exc.decision.flags


def test_duplicates_are_blocked_even_without_memory():
    agent = ApAgent(NullMemory(), make_books(received=10_000))
    agent.process(make_invoice())
    [exc] = agent.process(make_invoice(id_="again", on=TODAY + timedelta(days=6))).exceptions
    assert exc.exception.type is ExceptionType.DUPLICATE
    assert exc.final is Resolution.BLOCK


def test_overriding_a_decision_replaces_the_memory_instead_of_duplicating_it():
    memory = LocalMemory()
    agent = ApAgent(memory, make_books(received=10_000))
    case = agent.process(make_invoice(freight=80))
    [exc] = case.exceptions
    agent.resolve(case, exc, Resolution.APPROVE, by="Priya", note="ok", on=TODAY)
    agent.resolve(case, exc, Resolution.DISPUTE, by="Ravi", note="actually no", on=TODAY)
    hits = memory.recall(query="", tags=["vendor:V99"], as_of=case_end(TODAY))
    assert [h.metadata["resolution"] for h in hits] == ["DISPUTE"]


def test_memory_outage_escalates_instead_of_guessing():
    class Down(LocalMemory):
        def recall(self, **_):
            raise ConnectionError("hindsight unreachable")

    agent = ApAgent(Down(), make_books(received=10_000))
    [exc] = agent.process(make_invoice(freight=80)).exceptions
    assert exc.decision.outcome is Outcome.ESCALATED
    assert "MEMORY_DOWN" in exc.decision.flags


def case_end(day: date):
    from clearledger.memory.records import end_of_day

    return end_of_day(day)


def test_the_same_bill_without_memory_goes_to_a_person():
    agent = ApAgent(LocalMemory(), make_books(received=10_000))
    teach(agent, 3, Resolution.APPROVE)
    on = TODAY + timedelta(days=5)
    [exc] = agent.process(make_invoice(number="NEW", freight=82, on=on)).exceptions
    off, copy = without_memory(exc, on, 1), copying_the_past(exc, on, 1)
    assert exc.decision.outcome is Outcome.AUTO_RESOLVED
    assert off.outcome is Outcome.ESCALATED and off.recommended is None
    assert copy.outcome is Outcome.AUTO_RESOLVED  # nothing changed, so copying is right too


def test_copying_the_past_pays_after_the_contract_changed_and_comparing_changes_nothing():
    second = Contract(
        vendor_id="V99",
        version=2,
        effective_from=TODAY + timedelta(days=10),
        unit_prices={"BOX": 40.0},
        freight_included=True,
    )
    agent = ApAgent(LocalMemory(), make_books(received=10_000, extra_contracts=[second]))
    teach(agent, 4, Resolution.APPROVE)
    on = TODAY + timedelta(days=12)
    [exc] = agent.process(make_invoice(number="NEW", freight=80, on=on)).exceptions
    before = [(p.stale, p.weight) for p in exc.precedents]
    off, copy = without_memory(exc, on, 2), copying_the_past(exc, on, 2)
    assert exc.decision.outcome is Outcome.ESCALATED
    assert off.outcome is Outcome.ESCALATED
    assert copy.outcome is Outcome.AUTO_RESOLVED and copy.recommended is Resolution.APPROVE
    assert [(p.stale, p.weight) for p in exc.precedents] == before
