"""Check a running ClearLedger from the outside, the way a visitor uses it.

    python scripts/smoke.py http://localhost:8000
    python scripts/smoke.py https://your-site.example --password <access code>

It plays the game and processes invoices, so it changes the demo's state, and on Hindsight it
uses a few credits. Needs nothing but Python.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


class Site:
    def __init__(self, url: str, password: str | None) -> None:
        self.url = url.rstrip("/")
        self.headers = {}
        if password:
            code = base64.b64encode(f"smoke:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {code}"
        self.failed = 0

    def call(self, path: str, body: bytes | dict | None = None, **headers: str):
        """(status, answer): JSON where there is some, otherwise the raw bytes."""
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        kind = {"Content-Type": "application/json"} if isinstance(body, dict) else {}
        request = urllib.request.Request(  # noqa: S310 - the address is typed by the operator
            self.url + path, data=data, headers=self.headers | kind | headers
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response:  # noqa: S310
                status, raw, info = response.status, response.read(), response.headers
        except urllib.error.HTTPError as err:
            status, raw, info = err.code, err.read(), err.headers
        self.last_headers = info
        return status, json.loads(raw) if "json" in info.get("Content-Type", "") else raw

    def check(self, name: str, passed: bool, since: float | None = None) -> None:
        self.failed += not passed
        took = f"  {time.time() - since:.1f}s" if since else ""
        print(f"{'ok  ' if passed else 'FAIL'} {name}{took}", flush=True)


def pages(site: Site) -> None:
    for path in ("/", "/app", "/heist", "/static/common.js", "/static/workbench/main.js"):
        site.check(f"page {path}", site.call(path)[0] == 200)
    site.check("security headers", "Content-Security-Policy" in site.last_headers)
    status, _ = site.call("/api/heist/reset", {}, Origin="https://evil.example")
    site.check("other websites are refused", status == 403)


def game(site: Site) -> None:
    def attack(trick: str, vendor: str) -> dict:
        _, state = site.call("/api/heist/attack", {"trick": trick, "vendor_id": vendor})
        return state["attempts"][0]

    start = time.time()
    _, state = site.call("/api/heist/reset", {})
    site.check(f"game ready, memory: {state['memory']}", state["attempts"] == [], start)
    start = time.time()
    theft = attack("inside_job", "V06")
    site.check("first theft works", theft["agents"]["clearledger"]["got_through"], start)
    path = f"/api/heist/attempts/{theft['id']}"
    start = time.time()
    site.check(
        "report teaches it", len(site.call(f"{path}/report", {})[1]["antibodies"]) == 2, start
    )
    start = time.time()
    told = site.call(f"{path}/explain", {})[1]["attempts"][0]["explanation"]
    site.check("the theft is explained", bool(told), start)
    for trick, vendor in (("inside_job", "V02"), ("long_con", "V04")):
        start = time.time()
        again = attack(trick, vendor)
        refused = again["alarmed"] and not again["agents"]["clearledger"]["got_through"]
        site.check(f"{trick} at another vendor is refused", refused, start)
    site.call("/api/heist/reset", {})


def workbench(site: Site) -> None:
    start = time.time()
    site.check(f"workbench memory: {site.call('/api/state')[1]['memory']}", True, start)
    start = time.time()
    site.check(
        "next invoice", len(site.call("/api/step", {"count": 1})[1]["processed"]) == 1, start
    )
    sample = next(s for s in site.call("/api/samples")[1] if s["hint"] == "clean")
    where = "/api/samples/" + urllib.parse.quote(sample["invoice_id"], safe="")
    _, pdf = site.call(f"{where}.pdf")
    _, photo = site.call(f"{where}.jpg")
    start = time.time()
    fields = site.call("/api/invoices/upload", photo)[1].get("reading", {}).get("fields", {})
    site.check("photo is read", fields.get("grand_total") == sample["total"], start)
    start = time.time()
    case = site.call("/api/invoices/upload", pdf)[1]
    site.check("PDF is decided", case.get("status") == "STRAIGHT_THROUGH", start)
    case = site.call("/api/invoices/upload", pdf)[1]
    site.check("second copy is blocked", case["exception_cases"][0]["final"] == "BLOCK")
    site.check("damaged file is refused", site.call("/api/invoices/upload", b"%PDF-x")[0] == 422)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("url")
    parser.add_argument("--password", help="the access code, if the site has one")
    args = parser.parse_args()
    site = Site(args.url, args.password)
    for part in (pages, game, workbench):
        try:
            part(site)
        except (KeyError, IndexError, TypeError, StopIteration, OSError) as err:
            site.check(f"{part.__name__} stopped: {type(err).__name__} {err}", False)
    print("everything works" if not site.failed else f"{site.failed} failed")
    return 1 if site.failed else 0


if __name__ == "__main__":
    sys.exit(main())
