"""With sign-in on: nobody gets in without a password, and nobody signs with another's name."""

from __future__ import annotations

import base64
import json
import stat

import pytest
from conftest import offline
from fastapi import HTTPException
from fastapi.testclient import TestClient

from clearledger.api import auth as auth_module
from clearledger.api.app import create_app
from clearledger.cli import main
from clearledger.data.company_template import template
from clearledger.users import UserFile, UsersError

CLERK, ADMIN = ("asha", "clerk-pass-word"), ("bala", "admin-pass-word")


@pytest.fixture
def people(tmp_path) -> UserFile:
    people = UserFile(tmp_path / "users.json")
    people.add(CLERK[0], "Asha Rao", CLERK[1])
    people.add(ADMIN[0], "Bala Iyer", ADMIN[1], admin=True)
    return people


@pytest.fixture
def site(people):
    """A function that gives a new browser on a site with sign-in."""
    app = create_app(offline(users_file=people.path))

    def browser(who: tuple[str, str] | None = None) -> TestClient:
        client = TestClient(app)
        if who:
            body = {"login": who[0], "password": who[1]}
            assert client.post("/api/session", json=body).status_code == 200
        return client

    return browser


def waiting_case(client) -> tuple[str, str]:
    """The first invoice of the world always needs a person."""
    case = client.post("/api/step", json={}).json()["processed"][0]
    return f"/api/cases/{case['invoice_id']}/resolve", case["exceptions"][0]


# ---- the demo stays open ---------------------------------------------------------------------
def test_without_a_users_file_nothing_asks_for_a_login(client):
    assert client.get("/api/session").json() == {"sign_in": False, "user": None}
    assert client.post("/api/step", json={"count": 3, "autopilot": True}).status_code == 200
    assert client.post("/api/session", json={"login": "a", "password": "b"}).status_code == 404


# ---- strangers -------------------------------------------------------------------------------
def test_every_data_route_is_locked_unless_listed_here(site):
    """A route added later is covered without anyone remembering to protect it."""
    public = {"/api/health", "/api/eval", "/api/session", "/", "/app", "/heist"}
    stranger = site()
    locked = 0
    for path, methods in stranger.app.openapi()["paths"].items():
        for method in methods:
            url = path.replace("{invoice_id}", "x").replace("{vendor_id}", "V01")
            url = url.replace("{attempt_id}", "1")
            response = stranger.request(method.upper(), url, json={})
            if path not in public:
                assert response.status_code == 401, f"{method} {path} is open to strangers"
                locked += 1
    assert locked >= 15


@pytest.mark.parametrize(
    ("login", "password"),
    [("asha", "wrong-pass-word"), ("nobody", CLERK[1]), ("", ""), ("asha", ""), ("a\x00", "x")],
)
def test_wrong_logins_all_get_the_same_answer(site, login, password):
    answer = site().post("/api/session", json={"login": login, "password": password})
    assert answer.status_code == 401
    assert answer.json()["detail"] == "That login and password do not match."


def test_guessing_one_password_is_slowed_down(site, monkeypatch):
    monkeypatch.setattr(auth_module, "FAILURES", 3)
    client = site()
    wrong = {"login": "asha", "password": "wrong-pass-word"}
    codes = [client.post("/api/session", json=wrong).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    assert site(ADMIN), "other people are not affected"


def test_made_up_and_stolen_then_ended_sessions_are_refused(site):
    client = site()
    client.cookies.set(auth_module.COOKIE, "made-up")
    assert client.get("/api/state").status_code == 401
    signed = site(CLERK)
    token = signed.cookies[auth_module.COOKIE]
    signed.delete("/api/session")
    thief = site()
    thief.cookies.set(auth_module.COOKIE, token)
    assert thief.get("/api/state").status_code == 401


def test_the_cookie_is_out_of_reach_of_scripts_and_other_sites(site):
    body = {"login": CLERK[0], "password": CLERK[1]}
    plain = site().post("/api/session", json=body).headers["set-cookie"]
    assert "HttpOnly" in plain and "SameSite=strict" in plain
    proxied = {"X-Forwarded-Proto": "https"}
    assert "Secure" in site().post("/api/session", json=body, headers=proxied).headers["set-cookie"]


def test_sessions_end(site, monkeypatch):
    monkeypatch.setattr(auth_module, "SESSION_S", -1)
    client = site()
    client.post("/api/session", json={"login": CLERK[0], "password": CLERK[1]})
    assert client.get("/api/state").status_code == 401


# ---- who decided -----------------------------------------------------------------------------
def test_nobody_can_sign_with_another_name(site):
    clerk = site(CLERK)
    url, kind = waiting_case(clerk)
    body = {"exception_type": kind, "resolution": "APPROVE", "note": "ok by me"}
    case = clerk.post(url, json=body | {"clerk": "Bala Iyer"}).json()
    assert case["exception_cases"][0]["resolved_by"] == "Asha Rao"


def test_an_override_keeps_the_first_decision_on_record(site):
    clerk, admin = site(CLERK), site(ADMIN)
    url, kind = waiting_case(clerk)
    body = {"exception_type": kind, "note": "looked at it"}
    clerk.post(url, json=body | {"resolution": "APPROVE"})
    case = admin.post(url, json=body | {"resolution": "DISPUTE"}).json()
    history = case["exception_cases"][0]["history"]
    assert [(h["resolution"], h["by"]) for h in history] == [
        ("APPROVE", "Asha Rao"),
        ("DISPUTE", "Bala Iyer"),
    ]


def test_clerks_cannot_wipe_memory_and_nobody_can_play_other_clerks(site):
    clerk, admin = site(CLERK), site(ADMIN)
    assert clerk.post("/api/reset", json={}).status_code == 403
    assert clerk.post("/api/heist/vaccinate", json={}).status_code == 403
    assert admin.post("/api/reset", json={}).status_code == 200
    for person in (clerk, admin):
        assert person.post("/api/step", json={"autopilot": True}).status_code == 403


# ---- the users file --------------------------------------------------------------------------
def test_removing_someone_or_changing_a_password_signs_them_out(site, people):
    clerk, admin = site(CLERK), site(ADMIN)
    people.remove(CLERK[0])
    people.add(ADMIN[0], "Bala Iyer", "another-pass-word", admin=True)
    assert clerk.get("/api/state").status_code == admin.get("/api/state").status_code == 401


def test_a_damaged_or_missing_file_lets_nobody_in(site, people):
    clerk = site(CLERK)
    people.path.write_text("[{]")
    assert clerk.get("/api/state").status_code == 401
    people.path.unlink()
    assert clerk.get("/api/state").status_code == 401
    with pytest.raises(UsersError):
        people.check()


def test_the_file_holds_no_password_and_is_private(people):
    text = people.path.read_text()
    assert CLERK[1] not in text and ADMIN[1] not in text
    assert stat.S_IMODE(people.path.stat().st_mode) == 0o600
    hashes = {u["password_hash"] for u in json.loads(text)}
    assert len(hashes) == 2


@pytest.mark.parametrize(
    ("login", "name", "password"),
    [
        ("chitra", "Chitra", "short"),
        ("chitra", "Chitra Devi", "chitra devi"),
        ("no spaces", "Chitra", "long-enough-word"),
        ("chitra", "clearledger AGENT", "long-enough-word"),
        ("chitra", "asha  RAO", "long-enough-word"),  # two people, one signature
    ],
)
def test_unsafe_users_are_refused(people, login, name, password):
    with pytest.raises(UsersError):
        people.add(login, name, password)


def test_the_command_adds_lists_and_removes(tmp_path, monkeypatch, capsys):
    path = tmp_path / "team.json"
    monkeypatch.setattr("getpass.getpass", lambda _: "typed-by-a-person")
    main(["user", "add", "Dev", "--name", "Dev Patel", "--file", str(path)])
    main(["user", "list", "--file", str(path)])
    assert "Dev Patel" in (out := capsys.readouterr().out) and "typed-by" not in out
    assert UserFile(path).authenticate("dev", "typed-by-a-person")
    main(["user", "remove", "dev", "--file", str(path)])
    assert UserFile(path).all() == {}


def test_made_up_logins_do_not_fill_the_memory(people, monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_FAILED", 5)
    monkeypatch.setattr(auth_module, "FAILURES_S", -1)  # every failure is already old
    auth = auth_module.Auth(people.path)
    for n in range(12):
        with pytest.raises(HTTPException):
            auth.sign_in(f"nobody{n}", "some-pass-word")
    assert len(auth._failed) <= 5


def test_a_broken_users_file_stops_the_start(tmp_path):
    with pytest.raises(UsersError):
        create_app(offline(users_file=tmp_path / "missing.json"))


def test_only_an_administrator_loads_the_companys_data(site):
    file = {"name": "company.xlsx", "content": base64.b64encode(template()).decode()}
    assert site().post("/api/company", json={"files": [file]}).status_code == 401
    assert site(CLERK).post("/api/company", json={"files": [file]}).status_code == 403
    admin = site(ADMIN)
    loaded = admin.post("/api/company", json={"files": [file], "keep": True})
    assert loaded.json()["vendors"] == 2
    assert admin.get("/api/state").json()["company"]
