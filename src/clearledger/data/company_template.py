"""The example workbook a company fills in. It loads as it is, so it can also be tried."""

from __future__ import annotations

import io
from datetime import date

from clearledger.data.company import PAST_BILLS, SHEETS
from clearledger.data.tables import Table

EXAMPLES: dict[str, list[tuple]] = {
    "Vendors": [
        ("Example Packaging", "36AAACE1234F1Z5", "Telangana"),
        ("Example Oils", "36AAACE5678K1Z2", "Telangana"),
    ],
    "Orders": [
        ("PO-88", "Example Packaging", date(2026, 9, 1), "Carton box", "4819", 3000, 40, 18, 3000),
        ("PO-88", "Example Packaging", date(2026, 9, 1), "Label roll", "4821", 100, 250, 18, 100),
        (
            "PO-89",
            "Example Oils",
            date(2026, 9, 2),
            "Sunflower oil 15 L",
            "1512",
            200,
            1900,
            5,
            200,
        ),
        ("PO-101", "Example Packaging", date(2026, 12, 1), "Carton box", "4819", 500, 40, 18, 500),
        ("PO-101", "Example Packaging", date(2026, 12, 1), "Label roll", "4821", 20, 250, 18, 20),
        ("PO-102", "Example Oils", date(2026, 12, 3), "Sunflower oil 15 L", "1512", 60, 1900, 5, 0),
    ],
    "Contracts": [
        ("Example Packaging", date(2026, 4, 1), "Carton box", 40, "no"),
        ("Example Packaging", date(2026, 4, 1), "Label roll", 250, "no"),
    ],
}
PACKAGING, OILS = ("Example Packaging", "PO-88"), ("Example Oils", "PO-89")
CARTON, LABEL, OIL = "Carton box", "Label roll", "Sunflower oil 15 L"
AGREED = ("Paid", "Delivery is charged separately, as agreed")
PAID = ("Paid", None)
_PAST = [  # item, quantity, rate, GST %, delivery charge
    ("EP-201", PACKAGING, date(2026, 9, 5), (CARTON, 300, 40, 18, 180), *AGREED, "Asha"),
    ("EO-31", OILS, date(2026, 9, 8), (OIL, 30, 1900, 5, None), *PAID, "Asha"),
    ("EP-207", PACKAGING, date(2026, 9, 12), (CARTON, 250, 40, 18, 150), *AGREED, "Vikram"),
    ("EP-215", PACKAGING, date(2026, 9, 19), (CARTON, 300, 40, 18, 180), *AGREED, "Asha"),
    ("EO-36", OILS, date(2026, 9, 22), (OIL, 40, 1900, 12, None), "Disputed", "Oil is 5%", "Asha"),
    ("EP-222", PACKAGING, date(2026, 9, 26), (CARTON, 280, 40, 18, 170), *AGREED, "Asha"),
    ("EO-36R", OILS, date(2026, 9, 29), (OIL, 40, 1900, 5, None), "Paid", "Corrected", "Asha"),
    ("EP-230", PACKAGING, date(2026, 10, 3), (CARTON, 320, 43, 18, 190), *PAID, "Vikram"),
    ("EP-236", PACKAGING, date(2026, 10, 10), (CARTON, 300, 40, 18, 180), *AGREED, "Asha"),
    ("EO-42", OILS, date(2026, 10, 13), (OIL, 50, 1900, 5, None), *PAID, "Vikram"),
    (
        "EP-241",
        PACKAGING,
        date(2026, 10, 17),
        (LABEL, 40, 250, 18, None),
        "Held",
        "Came wet",
        "Asha",
    ),
    ("EO-42", OILS, date(2026, 10, 20), (OIL, 50, 1900, 5, None), *PAID, "Asha"),
    ("EP-248", PACKAGING, date(2026, 10, 24), (CARTON, 300, 40, 18, 180), *AGREED, "Asha"),
    ("EP-255", PACKAGING, date(2026, 10, 31), (CARTON, 260, 40, 18, 160), *AGREED, "Vikram"),
]
EXAMPLES[PAST_BILLS] = [
    (number, vendor, on, order, *goods, None, decision, reason, who)
    for number, (vendor, order), on, goods, decision, reason, who in _PAST
]
WIDTH = 24


def example_tables() -> list[Table]:
    """The same rows without going through a file."""

    def text(value: object) -> str:
        return "" if value is None else str(value)

    return [
        Table(
            name,
            [
                (1, [c.label for c in columns]),
                *((n, [text(v) for v in row]) for n, row in enumerate(EXAMPLES[name], 2)),
            ],
        )
        for name, columns in SHEETS.items()
    ]


def template() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    book.remove(book.active)
    for name, columns in SHEETS.items():
        sheet = book.create_sheet(name)
        sheet.append([c.label for c in columns])
        for example in EXAMPLES[name]:
            sheet.append(example)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            sheet.column_dimensions[cell.column_letter].width = WIDTH
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, date):
                    cell.number_format = "dd-mm-yyyy"
        sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
