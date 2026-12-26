"""The example workbook a company fills in. It loads as it is, so it can also be tried."""

from __future__ import annotations

import io
from datetime import date

from clearledger.data.company import SHEETS

EXAMPLES: dict[str, list[tuple]] = {
    "Vendors": [
        ("Example Packaging", "36AAACE1234F1Z5", "Telangana"),
        ("Example Oils", "36AAACE5678K1Z2", "Telangana"),
    ],
    "Orders": [
        ("PO-101", "Example Packaging", date(2026, 12, 1), "Carton box", "4819", 500, 40, 18, 500),
        ("PO-101", "Example Packaging", date(2026, 12, 1), "Label roll", "4821", 20, 250, 18, 20),
        ("PO-102", "Example Oils", date(2026, 12, 3), "Sunflower oil 15 L", "1512", 60, 1900, 5, 0),
    ],
    "Contracts": [
        ("Example Packaging", date(2026, 4, 1), "Carton box", 40, "no"),
        ("Example Packaging", date(2026, 4, 1), "Label roll", 250, "no"),
    ],
}
WIDTH = 24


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
