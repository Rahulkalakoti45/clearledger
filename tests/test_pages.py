"""A new page must never be shown with an old stylesheet, as Safari once did."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from clearledger.api import pages
from clearledger.api.app import app

client = TestClient(app)
PAGES = ["/", "/app", "/heist"]


def files_of(html: str) -> list[str]:
    return re.findall(r'(?:href|src)="(/static/[^"]+)"', html)


@pytest.mark.parametrize("page", PAGES)
def test_every_file_is_asked_for_by_its_contents(page):
    response = client.get(page)
    assert response.headers["cache-control"] == "no-cache"
    files = files_of(response.text)
    assert any(f.split("?")[0].endswith(".css") for f in files)
    for file in files:
        assert re.search(r"\?v=[0-9a-f]{12}$", file), f"{file} could be served from an old copy"
        answer = client.get(file)
        assert answer.status_code == 200, file
        assert "immutable" in answer.headers["cache-control"]


def test_a_changed_file_gets_a_new_address(tmp_path, monkeypatch):
    (tmp_path / "landing.html").write_text('<link href="/static/x.css">')
    (tmp_path / "x.css").write_text("body { color: black }")
    monkeypatch.setattr(pages, "WEB_DIR", tmp_path)
    before = client.get("/").text
    assert client.get("/").text == before, "an unchanged file keeps its address"
    (tmp_path / "x.css").write_text("body { color: green }")
    assert client.get("/").text != before


@pytest.mark.parametrize("address", ["/static/landing.css", "/static/landing.css?v=0123456789ab"])
def test_plain_and_outdated_addresses_are_checked_every_time(address):
    assert client.get(address).headers["cache-control"] == "no-cache"


def test_missing_files_stay_missing():
    assert client.get("/static/nope.css").status_code == 404


@pytest.mark.parametrize("page", ["/", "/heist"])
def test_shared_links_show_a_picture(page, monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://example.test")
    html = client.get(page).text
    picture = re.search(r'og:image" content="https://example\.test(/static/[^"]+)"', html)
    assert picture and client.get(picture[1]).headers["content-type"] == "image/png"
