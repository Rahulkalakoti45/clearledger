"""The report on a company's past bills, as JSON for the page."""

from __future__ import annotations

from collections import defaultdict

from clearledger.data.past_bills import PastBill
from clearledger.eval.past_bills import PastProblem, PastResult

MOST_ROWS = 50  # of each list; the counts are always complete
FEW_PROBLEMS = 20  # fewer than this say little about how the agent will do


def report_view(result: PastResult) -> dict:
    problems = result.problems
    alone = [p for p in problems if p.alone]
    asked = [p for p in problems if not p.alone]
    half = len(problems) // 2
    before, after = result.minutes
    different = [p for p in alone if not p.same]
    return {
        "bills": len(result.bills),
        "first_day": result.bills[0].invoice.invoice_date.isoformat(),
        "last_day": result.last_day.isoformat(),
        "clean": result.clean,
        "problems": len(problems),
        "few": len(problems) < FEW_PROBLEMS,
        "alone": len(alone),
        "alone_same": len(alone) - len(different),
        "asked": len(asked),
        "asked_right": sum(p.same for p in asked),
        "halves": [
            {"problems": len(part), "alone": sum(p.alone for p in part)}
            for part in (problems[:half], problems[half:])
        ],
        "hours": {"before": round(before / 60, 1), "after": round(after / 60, 1)},
        "without_order": sum(not bill.invoice.po_number for bill in result.bills),
        # Paid duplicates are already under "worth a look".
        "different": [_problem(p) for p in different if not p.worth_a_look][:MOST_ROWS],
        "look": _worth_a_look(problems),
        "unseen": [_bill(bill) for bill in result.unseen[:MOST_ROWS]],
        "unseen_count": len(result.unseen),
        "unclear": len(result.unclear),
        "lessons": len(result.lessons),
    }


def _bill(bill: PastBill) -> dict:
    return {
        "number": bill.invoice.invoice_number,
        "date": bill.invoice.invoice_date.isoformat(),
        "decision": bill.decision.value,
        "reason": bill.reason,
        "by": bill.by,
    }


def _problem(problem: PastProblem) -> dict:
    exc, decision = problem.found.exception, problem.found.decision
    return _bill(problem.bill) | {
        "vendor": problem.case.vendor.name,
        "type": exc.type.value,
        "summary": exc.summary,
        "amount": exc.amount_at_risk,
        "agent": decision.recommended.value if decision.recommended else None,
        "why": decision.reasons[-1] if decision.reasons else "",
    }


def _worth_a_look(problems: list[PastProblem]) -> list[dict]:
    """Grouped, because a habit of one vendor would otherwise fill the page."""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for problem in problems:
        if problem.worth_a_look:
            row = _problem(problem)
            groups[row["vendor"], row["type"]].append(row)
    found = [
        {
            "vendor": vendor,
            "type": kind,
            "count": len(rows),
            "amount": round(sum(r["amount"] for r in rows), 2),
            "bills": rows[:MOST_ROWS],
        }
        for (vendor, kind), rows in sorted(
            groups.items(), key=lambda group: -sum(r["amount"] for r in group[1])
        )
    ]
    return found[:MOST_ROWS]
