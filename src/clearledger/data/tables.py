"""Rows out of an Excel or CSV file, as text. What they mean is decided in `company.py`.

Excel files are opened by the same separate, limited process that opens PDFs (`reader.py`).
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date, datetime

MAX_ROWS = 20_000  # rows with something in them, over all sheets
MAX_BLANK_ROWS = 100_000
MAX_COLUMNS = 40
MAX_UNPACKED_BYTES = 60 * 1024 * 1024
OLD_EXCEL = b"\xd0\xcf\x11\xe0"

Rows = list[tuple[int, list[str]]]  # the row number as the person sees it, and its cells


class TableError(ValueError):
    """The file cannot be opened as a table. The message is shown to the person."""


@dataclass(frozen=True)
class Table:
    name: str
    rows: Rows


def is_workbook(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def read_csv(data: bytes) -> Rows:
    if data[:4] == OLD_EXCEL:
        raise TableError("This is an old .xls file. In Excel, save it as .xlsx and try again.")
    text = _decode(data)
    first = text.split("\n", 1)[0]
    separator = max(",;\t", key=first.count)
    try:
        return _limited(enumerate(csv.reader(io.StringIO(text), delimiter=separator), 1))
    except csv.Error as err:
        raise TableError("This CSV file is damaged.") from err


def _decode(data: bytes) -> str:
    if b"\x00" in data:
        raise TableError("This is not an Excel (.xlsx) or CSV file.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # what older Excel versions write


def read_workbook(data: bytes) -> list[tuple[str, Rows]]:
    """Runs in the helper process only: the file comes from outside."""
    from openpyxl import load_workbook

    with zipfile.ZipFile(io.BytesIO(data)) as packed:
        if sum(entry.file_size for entry in packed.infolist()) > MAX_UNPACKED_BYTES:
            raise TableError("This workbook is too large.")
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    sheets = []
    for sheet in book.worksheets:
        if sheet.sheet_state != "visible":
            continue
        sheet.reset_dimensions()  # the size written in the file can be wrong
        rows = ([_text(value) for value in row] for row in sheet.iter_rows(values_only=True))
        sheets.append((sheet.title, _limited(enumerate(rows, 1))))
    if sum(len(rows) for _, rows in sheets) > MAX_ROWS:
        raise TableError(f"There are more than {MAX_ROWS:,} rows.")
    return sheets


def _limited(numbered) -> Rows:
    kept: Rows = []
    for number, cells in numbered:
        if number > MAX_BLANK_ROWS + len(kept) or len(kept) > MAX_ROWS:
            raise TableError(f"There are more than {MAX_ROWS:,} rows.")
        cells = [cell.strip() for cell in cells[:MAX_COLUMNS]]
        if any(cells):
            kept.append((number, cells))
    return kept


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.10g}"  # 18.0 is typed as 18, and 0.1 + 0.2 as 0.3
    return str(value)
