"""Item rows and totals from bills laid out differently from ours, such as Tally's.

Column order differs from bill to bill, so nothing depends on it. Arithmetic decides: in a row,
quantity times rate is the amount printed next. What does not work out is left for the person,
who sees everything found here as something to check.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from clearledger.domain.books import GST_RATES

MAX_LINE = 300
_HSN = re.compile(r"(?<!\S)(\d{4}(?:\d{2}){0,2})(?=\s)")
_NUMBER = re.compile(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?")
_PERCENT = re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*%")
_ORDINAL = re.compile(r"^\W*\d{1,3}[\s.|)]+(?=\D|\d+\s*[a-z])", re.IGNORECASE)


def item_rows(text: str) -> list[dict[str, Any]]:
    """Description, HSN, quantity and rate; `gst_rate` is empty where the row does not say."""
    return [row for line in text.splitlines() if (row := _row(line[:MAX_LINE]))]


def _row(line: str) -> dict[str, Any] | None:
    for hsn in _HSN.finditer(line):
        name = _ORDINAL.sub("", line[: hsn.start()]).strip(" |*[]'’‘")
        values = line[hsn.end() :]
        # A rate of GST may stand anywhere, also between the price and the amount.
        percents = [float(p) for p in _PERCENT.findall(values)]
        numbers = _numbers(_PERCENT.sub(" ", values))
        at = _product_at(numbers)
        if at is None or len(name) < 2 or not re.search(r"[^\W\d_]", name):
            continue
        quantity, rate, amount = numbers[at : at + 3]
        rest = numbers[:at] + numbers[at + 3 :]
        return {
            "description": name[:200],
            "hsn": hsn.group(1),
            "qty": quantity,
            "unit_price": rate,
            "gst_rate": _gst(percents, rest, amount),
        }
    return None


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in _NUMBER.findall(text) if len(n) < 18]


def _product_at(numbers: list[float]) -> int | None:
    for i in range(len(numbers) - 2):
        quantity, rate, amount = numbers[i : i + 3]
        if quantity > 0 and rate > 0 and abs(quantity * rate - amount) < 0.02:
            return i
    return None


def _gst(percents: list[float], rest: list[float], amount: float) -> float | str:
    """Printed with a % sign. Without one, a rate counts only if its tax is in the row too."""
    # Not a discount: quantity times rate would not be the amount.
    if len(percents) == 2 and percents[0] == percents[1] and 2 * percents[0] in GST_RATES:
        return 2 * percents[0]  # half CGST, half SGST
    if len(percents) == 1 and percents[0] in GST_RATES:
        return percents[0]
    for rate in rest:
        times = sum(abs(amount * rate / 100 - n) < 0.02 for n in rest) if rate else 0
        if times == 2 and 2 * rate in GST_RATES:
            return 2 * rate  # half CGST, half SGST
        if times == 1 and rate in GST_RATES:
            return rate
    return ""


def fill_in(fields: dict[str, Any], text: str) -> None:
    """GST rate and total, where the amounts on the page leave only one answer."""
    lines = fields["lines"]
    goods = sum(li["qty"] * li["unit_price"] for li in lines)
    tax = sum(fields[k] for k in ("cgst", "sgst", "igst"))
    if not goods or not tax:  # without the tax, the price before tax would pass for the total
        return
    same = next((r for r in GST_RATES if abs(goods * r / 100 - tax) < 0.05), "")
    for line in lines:
        if line["gst_rate"] == "":  # 0 is a rate
            line["gst_rate"] = same
    if not fields["grand_total"]:
        due = goods + tax + fields["freight"]
        printed = [n for n in _totals(text) if abs(n - due) <= 1]  # bills are often rounded
        fields["grand_total"] = max(printed, default=0.0)


def _totals(text: str) -> Iterator[float]:
    for line in text.splitlines():
        yield from _numbers(line[:MAX_LINE])
