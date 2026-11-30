"""phaneris admin: the commands against a fake server that, like the real one, opens only the routes a command-line
token may call (BEARER_ROUTES), refuses people who are not admins, and wants the password and two-step code with
every change."""

import ast
import io
import json
import os
import pathlib
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from phaneris_cli import admin
from phaneris_cli import main as cli
from phaneris_cli import store

TOKEN = "phc_" + "a" * 43
PASSWORD = "correct horse battery"  # noqa: S105  a test value
CODE = "123456"

# The admin routes the server lets a command-line token call (phaneris_api/cli_auth.py BEARER_ROUTES); checked
# against the server's own file below when it is next to this repository.
BEARER_ADMIN = {
    ("GET", "/api/admin/people"),
    ("GET", "/api/admin/people/{username}"),
    ("GET", "/api/admin/people/{username}/activity"),
    ("PUT", "/api/admin/people/{username}/policy"),
    ("POST", "/api/admin/people/{username}/sessions/{kind}/{sid}/end"),
    ("POST", "/api/admin/people/bulk"),
    ("GET", "/api/admin/presets"),
    ("POST", "/api/admin/presets"),
    ("DELETE", "/api/admin/presets/{id}"),
    ("GET", "/api/admin/offices/{workspace}/policy"),
    ("PUT", "/api/admin/offices/{workspace}/policy"),
}
ROUTES = [(m, re.compile("^" + re.sub(r"\{[a-z]+\}", "[^/]+", p) + "$")) for m, p in BEARER_ADMIN]

FIELDS = {
    "access_level": {"kind": "access", "label": "Access", "help": ""},
    "max_disclosures_per_day": {"kind": "int", "label": "New disclosures a day", "help": ""},
    "allowed_networks": {"kind": "networks", "label": "Allowed networks", "help": ""},
    "idle_minutes": {"kind": "minutes", "label": "Sign out after idle (minutes)", "help": ""},
}
ROW = {
    "username": "casey",
    "display_name": "Casey Rowe",
    "label": "Casey Rowe, Aldermoor University",
    "role": "client",
    "office": "aldermoor",
    "office_name": "Aldermoor University",
    "status": "read only",
    "access_level": "read_only",
    "two_step": False,
    "last_active": "2026-11-30T12:00:00+00:00",
    "last_ip": "203.0.113.5",
    "last_device": "Chrome on macOS",
    "signed_in": 1,
    "usage_30d": {"disclosures": 2, "disclosure_questions": 3, "graph_questions": 1, "lookups": 9},
    "bought": 0,
    "pack_requested": False,
    "near_limit": False,
    "restricted": True,
    "overrides": ["access_level"],
}
EVENT = {
    "at": "2026-11-30T12:01:00+00:00",
    "actor": "ada",
    "actor_label": "Ada Lovelace, Phaneris Admin",
    "action": "policy_changed",
    "target": "casey",
    "target_label": "Casey Rowe, Aldermoor University",
    "detail": {"before": {}, "after": {"access_level": "read_only"}},
}
PERSON = {
    "profile": {
        "username": "casey",
        "display_name": "Casey Rowe",
        "label": "Casey Rowe, Aldermoor University",
        "role": "client",
        "active": True,
        "must_change_password": False,
        "two_step": False,
        "created_at": None,
        "last_login_at": None,
        "last_seen_at": "2026-11-30T12:00:00+00:00",
        "last_ip": "203.0.113.5",
        "last_device": "Chrome on macOS",
        "office": "aldermoor",
        "office_name": "Aldermoor University",
    },
    "policy": {
        "effective": {
            "access_level": {"value": "read_only", "source": "person"},
            "max_disclosures_per_day": {"value": 25, "source": "site"},
            "allowed_networks": {"value": None, "source": "site"},
            "idle_minutes": {"value": 10, "source": "site"},
        },
        "overrides": {"access_level": "read_only"},
        "notes": "trial",
        "updated_at": None,
        "updated_by": "ada",
        "summary": {"can": ["Read the console and reports"], "cannot": ["File, score, ask or look up anything (read only)"], "notes": []},
        "fields": FIELDS,
    },
    "sessions": [
        {
            "kind": "console",
            "id": 7,
            "started": "x",
            "last_active": "2026-11-30T12:00:00",
            "device": "Chrome",
            "where": "",
            "workspace": "aldermoor",
            "current": False,
            "ip": "203.0.113.5",
            "last_ip": "203.0.113.5",
        }
    ],  # fmt: skip
    "addresses": [{"ip": "203.0.113.5", "last_seen": "2026-11-30T12:00:00", "sign_ins": 1}],
    "usage": {"days": [{"day": "2026-11-30", "disclosures": 2, "disclosure_questions": 3, "graph_questions": 1, "lookups": 9}]},
    "activity": {"weekly": [], "latest": [EVENT]},
}


class Fake(BaseHTTPRequestHandler):
    log = []
    role = "admin"

    def log_message(self, *a):
        pass

    def _send(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self, method):
        url = urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        Fake.log.append((method, url.path, body))
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"error": "Sign in to continue.", "code": "signed_out"})
        if not any(m == method and rx.match(url.path) for m, rx in ROUTES):  # like the server: not a token route
            return self._send(403, {"error": "Do this in the console in a browser.", "code": "browser_only"})
        if Fake.role != "admin":
            return self._send(403, {"error": "Your account cannot open this."})
        if method != "GET":
            proof = body.get("reauth") or {}
            if proof.get("password") != PASSWORD or proof.get("code") != CODE:
                return self._send(401, {"error": "The password is not right.", "code": "reauth_failed"})
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path == "/api/admin/people":
            counts = {f: 0 for f in admin.FILTERS}
            counts["read_only"] = 1
            return self._send(200, {"people": [ROW] if q.get("search", "") in ("", "casey") else [], "total": 1, "page": 1, "page_size": 50,
                                    "counts": counts})  # fmt: skip
        if path == "/api/admin/people/casey":
            return self._send(200, PERSON)
        if path == "/api/admin/people/casey/activity":
            return self._send(200, {"events": [EVENT], "page": 1, "more": False})
        if path == "/api/admin/people/casey/policy":
            return self._send(200, {"overrides": body["fields"], "person": PERSON})
        if path == "/api/admin/people/bulk":
            return self._send(200, {"done": [u for u in body["usernames"] if u != "ada"],
                                    "skipped": [{"username": "ada", "why": "not yourself"}] if "ada" in body["usernames"] else []})  # fmt: skip
        if path.startswith("/api/admin/people/casey/sessions/"):
            return self._send(200, {"ok": True})
        if path == "/api/admin/presets":
            if method == "POST":
                return self._send(200, {"name": body["name"], "fields": body["fields"]})
            return self._send(200, {"presets": [{"id": 3, "name": "Viewer", "description": "Reads only.", "fields": {"access_level": "read_only"}}],
                                    "fields": FIELDS, "defaults": {}})  # fmt: skip
        if path == "/api/admin/presets/3":
            return self._send(200, {"ok": True})
        if path == "/api/admin/offices/aldermoor/policy":
            eff = {k: {"value": 5 if k == "max_disclosures_per_day" else None, "source": "office" if k == "max_disclosures_per_day" else "site"}
                   for k in FIELDS}  # fmt: skip
            return self._send(
                200, {"office": "aldermoor", "overrides": {"max_disclosures_per_day": 5}, "effective": eff, "people": 3, "fields": FIELDS}
            )
        self._send(404, {"error": "Not found."})

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")

    def do_PUT(self):  # noqa: N802
        self._handle("PUT")

    def do_DELETE(self):  # noqa: N802
        self._handle("DELETE")


@pytest.fixture
def url(tmp_path, monkeypatch):
    monkeypatch.setenv("PHANERIS_NO_KEYCHAIN", "1")
    monkeypatch.delenv("PHANERIS_TOKEN", raising=False)
    monkeypatch.setattr(store, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(store, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(store, "TOKEN_FILE", str(tmp_path / "token.json"))
    Fake.log, Fake.role = [], "admin"
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    server = f"http://127.0.0.1:{httpd.server_address[1]}"
    store.save_token(server, TOKEN)
    yield server
    httpd.shutdown()


def run(capsys, *args):
    cli.main(list(args))
    return capsys.readouterr().out


def failed(capsys, *args):
    with pytest.raises(SystemExit):
        cli.main(list(args))
    return capsys.readouterr().err


def with_proof(monkeypatch, password=PASSWORD, code=CODE):
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{password}\n{code}\n"))


def test_the_directory_names_people_with_their_office(url, capsys):
    out = run(capsys, "--server", url, "--no-color", "admin", "users")
    assert "Casey Rowe, Aldermoor University" in out and "casey" in out and "203.0.113.5" in out and "Read only 1" in out
    data = json.loads(run(capsys, "--server", url, "--json", "admin", "users", "--filter", "read_only"))
    assert data["people"][0]["username"] == "casey" and data["people"][0]["label"] == "Casey Rowe, Aldermoor University"
    assert Fake.log[-1][1] == "/api/admin/people"


def test_one_person_with_limits_sign_ins_and_who_did_what(url, capsys):
    out = run(capsys, "--server", url, "--no-color", "admin", "user", "casey")
    assert out.startswith("Casey Rowe, Aldermoor University (casey)")
    assert "set for this person" in out and "console:7" in out and "10 min" in out
    assert "Ada Lovelace, Phaneris Admin (ada) changed limits and permissions for Casey Rowe, Aldermoor University (casey)" in out
    assert "access level: default to read_only" in out
    hist = run(capsys, "--server", url, "--no-color", "admin", "user", "casey", "--history")
    assert "Ada Lovelace, Phaneris Admin (ada)" in hist


def test_a_change_carries_the_password_and_code_and_only_the_fields_given(url, capsys, monkeypatch):
    with_proof(monkeypatch)
    out = run(capsys, "--server", url, "admin", "set", "casey", "max_disclosures_per_day=2", "allowed_networks=10.0.0.0/8,203.0.113.5",
              "--reset", "access_level", "--note", "trial", "--password-stdin")  # fmt: skip
    assert "Saved for Casey Rowe, Aldermoor University (casey)" in out
    method, path, body = Fake.log[-1]
    assert (method, path) == ("PUT", "/api/admin/people/casey/policy")
    assert body["fields"] == {"max_disclosures_per_day": 2, "allowed_networks": ["10.0.0.0/8", "203.0.113.5"], "access_level": None}
    assert body["notes"] == "trial" and body["reauth"] == {"password": PASSWORD, "code": CODE}


def test_a_wrong_password_changes_nothing(url, capsys, monkeypatch):
    with_proof(monkeypatch, code="000000")
    err = failed(capsys, "--server", url, "admin", "set", "casey", "access_level=read_only", "--password-stdin")
    assert "not right" in err and "Nothing was changed" in err


def test_many_people_a_preset_sign_outs_offices_and_presets(url, capsys, monkeypatch):
    with_proof(monkeypatch)
    out = run(capsys, "--server", url, "admin", "set", "casey", "ada", "--preset", "Viewer", "--password-stdin")
    assert "Done for 1: casey" in out and "ada (not yourself)" in out
    assert Fake.log[-1][2]["preset"] == "Viewer" and Fake.log[-1][2]["action"] == "apply"
    with_proof(monkeypatch)
    run(capsys, "--server", url, "admin", "signout", "casey", "--session", "console:7", "--password-stdin")
    assert Fake.log[-1][1] == "/api/admin/people/casey/sessions/console/7/end"
    with_proof(monkeypatch)
    run(capsys, "--server", url, "admin", "signout", "casey", "--password-stdin")
    assert Fake.log[-1][2]["action"] == "sign_out"
    out = run(capsys, "--server", url, "--no-color", "admin", "office", "aldermoor")
    assert "office default" in out and "3 people" in out
    with_proof(monkeypatch)
    run(capsys, "--server", url, "admin", "office", "aldermoor", "max_disclosures_per_day=5", "--password-stdin")
    assert ("PUT", "/api/admin/offices/aldermoor/policy") in [(m, p) for m, p, _ in Fake.log]
    assert "Viewer" in run(capsys, "--server", url, "--no-color", "admin", "presets")
    with_proof(monkeypatch)
    run(capsys, "--server", url, "admin", "presets", "delete", "viewer", "--password-stdin")
    assert Fake.log[-1][:2] == ("DELETE", "/api/admin/presets/3")


def test_people_who_are_not_admins_are_told_plainly(url, capsys):
    Fake.role = "client"
    err = failed(capsys, "--server", url, "admin", "users")
    assert "for administrators" in err


def test_writes_never_take_the_password_as_an_argument(url, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))  # not a terminal and no --password-stdin
    err = failed(capsys, "--server", url, "admin", "set", "casey", "access_level=read_only")
    assert "--password-stdin" in err
    assert all(m == "GET" for m, _, _ in Fake.log)


def test_values_are_read_as_the_server_takes_them():
    f = admin.parse_assignments(["access-level=read-only", "terminal_access=no", "expires_at=2027-01-31", "idle_minutes=default"])
    assert f == {"access_level": "read_only", "terminal_access": False, "expires_at": "2027-01-31", "idle_minutes": None}
    assert admin.parse_value("::1") == ["::1"]
    assert admin.who("terminal script", "terminal") == "terminal script"


def test_the_fake_server_opens_the_same_admin_routes_as_the_real_one():
    here = pathlib.Path(__file__).resolve().parents[2]
    candidates = [os.environ.get("PHANERIS_HOST_REPO", ""), here / "Phaneris-host-users", here / "Phaneris-host"]
    for c in candidates:
        f = pathlib.Path(c) / "phaneris_api" / "cli_auth.py" if c else None
        if f and f.exists() and "/api/admin/people" in f.read_text():
            tree = ast.parse(f.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "BEARER_ROUTES":
                    routes = ast.literal_eval(node.value)
                    assert {r for r in routes if r[1].startswith("/api/admin/")} == BEARER_ADMIN
                    return
    pytest.skip("the server repository is not next to this one")


def test_the_users_screen_shows_the_directory_and_one_person(url, capsys):
    store.write_config({**store.read_config(), "role": "admin"})
    out = run(capsys, "--server", url, "--no-color", "USERS")
    assert "Casey Rowe, Aldermoor University" in out
    out = run(capsys, "--server", url, "--no-color", "casey", "USERS")
    assert "Casey Rowe, Aldermoor University (casey)" in out and "set for this person" in out


def test_the_users_screen_is_refused_to_people_who_are_not_admins(url, capsys):
    store.write_config({**store.read_config(), "role": "client"})
    err = failed(capsys, "--server", url, "USERS")
    assert "for administrators" in err
    assert not Fake.log


def test_the_window_pane_confirms_a_change_with_password_and_code(url, capsys):
    pytest.importorskip("textual")
    import argparse
    import asyncio

    from phaneris_cli import tui

    store.write_config({**store.read_config(), "role": "admin", "welcome_off": True})
    args = argparse.Namespace(server=url, json=False, no_color=False, theme=None, disclosure=None, cites=False)
    app = tui.PhanerisApp(cli.signed_in(args), args, start="casey USERS")

    async def settle(pilot):
        for _ in range(3):
            await pilot.pause()
            await app.workers.wait_for_complete()
        await pilot.pause()

    async def go():
        async with app.run_test(size=(140, 45)) as pilot:
            await settle(pilot)
            view = app.query(tui.UsersView).first()
            assert "Casey Rowe, Aldermoor University (casey)" in str(view.query_one(".body").render())
            view.focus()
            await pilot.press("r")
            await settle(pilot)
            assert isinstance(app.screen, tui.ReauthScreen)
            await pilot.press(*[("space" if ch == " " else ch) for ch in PASSWORD])  # typed into the password field
            await pilot.press("enter")
            await pilot.press(*CODE)
            await pilot.press("enter")
            await settle(pilot)
            puts = [b for m, p, b in Fake.log if m == "PUT"]
            assert puts and puts[-1]["fields"] == {"access_level": "read_only"} and puts[-1]["reauth"] == {"password": PASSWORD, "code": CODE}

    asyncio.run(go())
