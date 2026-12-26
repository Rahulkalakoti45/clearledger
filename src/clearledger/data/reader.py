"""Open an uploaded file in a separate, limited process.

Files come from strangers, and PDF and image parsers are a classic way in. The helper process
gets the file and nothing else: no API keys in its environment, a memory limit, and a deadline
after which it and everything it started are killed. The worst a hostile file can do is stop
its own reading.

    python -m clearledger.data.reader < invoice.pdf          -> one line of JSON
    python -m clearledger.data.reader tables < orders.xlsx   -> the same, with rows
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess  # noqa: S404 - fixed command, see _run
import sys
import threading

from clearledger.data import ocr
from clearledger.data.ocr import Scan, ScanError
from clearledger.data.pdf import pdf_to_text
from clearledger.data.tables import Rows, TableError, read_workbook

COMMAND = [sys.executable, "-m", "clearledger.data.reader"]
DEADLINE_S = 100
MEMORY_BYTES = 900 * 1024 * 1024  # address space, on Linux
WAIT_S = 25  # for the file before this one
BUSY = "Another document is being read. Please try again in a moment."
PASS_ON = ("PATH", "LANG", "PYTHONPATH", "TESSDATA_PREFIX", "SYSTEMROOT")
_turn = threading.Semaphore(1)  # reading is heavy; two at once would starve the site
# One being read and three waiting. Each holds one of the 40 threads that serve every visitor,
# so without this a stranger with 40 files could freeze the site.
_queue = threading.Semaphore(4)


class ReaderBusy(ScanError):
    """Someone else's file is being read."""


def read(data: bytes) -> str | Scan:
    """Text for a PDF that has some; otherwise what could be read from its pictures."""
    answer = _in_turn(data)
    if "confidence" in answer:
        return Scan(answer["text"], answer["confidence"])
    return answer["text"]


def read_tables(data: bytes) -> list[tuple[str, Rows]]:
    """The visible sheets of an Excel workbook."""
    return [
        (name, [(n, cells) for n, cells in rows])
        for name, rows in _in_turn(data, "tables")["sheets"]
    ]


def _in_turn(data: bytes, *how: str) -> dict:
    if not _queue.acquire(blocking=False):
        raise ReaderBusy(BUSY)
    try:
        if not _turn.acquire(timeout=WAIT_S):
            raise ReaderBusy(BUSY)
        try:
            answer = _run(data, *how)
        finally:
            _turn.release()
    finally:
        _queue.release()
    if "error" in answer:
        raise ScanError(answer["error"])
    return answer


def _run(data: bytes, *how: str) -> dict:
    env = {k: os.environ[k] for k in PASS_ON if k in os.environ}  # no keys, no settings
    process = subprocess.Popen(  # noqa: S603 - our own module, no user input in the command
        [*COMMAND, *how],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,  # its own group, so that Tesseract is stopped with it
    )
    try:
        out, _ = process.communicate(data, timeout=DEADLINE_S)
        return json.loads(out)
    except subprocess.TimeoutExpired:
        return {"error": "Reading this file took too long. Please try a clearer or smaller one."}
    except ValueError:  # it died without an answer: out of memory, or a parser crashed
        return {"error": "This file could not be read. Please try another copy."}
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def _limit_memory() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))


def _answer(data: bytes, how: str = "") -> dict:
    try:
        if how == "tables":
            return {"sheets": read_workbook(data)}
        if ocr.is_image(data):
            scan = ocr.read_image(data)
        else:
            text = pdf_to_text(data)
            if text.strip():
                return {"text": text}
            scan = ocr.read_scanned_pdf(data)
        return {"text": scan.text, "confidence": scan.confidence}
    except (ScanError, TableError) as err:
        return {"error": str(err)}
    except Exception:  # parsers raise anything at all on damaged files
        return {"error": "This file is damaged or of a kind that cannot be read."}


if __name__ == "__main__":
    _limit_memory()
    json.dump(_answer(sys.stdin.buffer.read(), *sys.argv[1:2]), sys.stdout)
