"""phaneris ticket, notifications and support: the commands against a fake server with the same routes and answers as
the real one (no network)."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from phaneris_cli import main as cli
from phaneris_cli import store, tickets

TOKEN = "phc_" + "k" * 43

JANE = {"username": "jane", "name": "Jane Doe"}
ADA = {"username": "ada", "name": "Ada Lovelace"}
T = {
    "key": "PHX-42",
    "title": "Report PDF is blank",
    "category": "bug",
    "priority": "high",
    "status": "open",
    "status_label": "Open",
    "office": "aldermoor",
    "office_name": "Aldermoor University",
    "reporter": JANE,
    "assignee": None,
    "disclosure_id": "T-000003",
    "created_at": "2026-11-30T09:00:00+00:00",
    "updated_at": "2026-11-30T10:00:00+00:00",
    "comments": 1,
    "following": True,
    "mine": True,
}
EVENTS = [  # out of order on purpose: the thread is shown in time order
    {"id": 3, "kind": "status", "actor": ADA, "body": "Looking at it", "detail": {"from": "open", "to": "in_progress"},
     "created_at": "2026-11-30T11:00:00+00:00"},
    {"id": 1, "kind": "created", "actor": JANE, "body": "", "detail": {}, "created_at": "2026-11-30T09:00:00+00:00"},
    {"id": 2, "kind": "comment", "actor": JANE, "body": "It happens on every disclosure\n@ada can you look?", "detail": {},
     "created_at": "2026-11-30T10:00:00+00:00"},
    {"id": 4, "kind": "participant", "actor": None, "body": "", "detail": {"name": "Ada Lovelace", "reason": "mention"},
     "created_at": "2026-11-30T10:00:01+00:00"},
]  # fmt: skip
FULL = {
    **T,
    "description": "The PDF downloads but every page is white.",
    "participants": [{**JANE, "reason": "reporter", "following": True}, {**ADA, "reason": "mention", "following": True}],
    "events": EVENTS,
    "attachments": [{"id": 1, "filename": "blank.pdf", "size": 20480, "content_type": "application/pdf", "expired": False}],
}
COUNTS = {"open": 1, "in_progress": 0, "waiting": 0, "resolved": 2, "closed": 0}
NOTES = {
    "unread": 1,
    "items": [
        {"id": 7, "kind": "comment", "ticket": "PHX-42", "title": T["title"], "text": "Ada Lovelace replied on PHX-42", "actor": "ada",
         "created_at": "2026-11-30T11:00:00+00:00", "read": False},
        {"id": 6, "kind": "status", "ticket": "PHX-41", "title": "Old", "text": "PHX-41 was resolved", "actor": "ada",
         "created_at": "2026-11-29T11:00:00+00:00", "read": True},
    ],
}  # fmt: skip
SUPPORT = {
    "person": {"username": "casey", "display_name": "Casey Rowe", "label": "Casey Rowe, Aldermoor University", "role": "client",
               "office": "aldermoor", "office_name": "Aldermoor University", "active": True, "two_step": False,
               "last_seen_at": "2026-11-30T12:00:00+00:00"},
    "errors": {
        "total_7d": 5,
        "groups": [
            {"method": "GET", "route": "/api/reports/{id}/pdf", "status": 500, "code": "render_failed", "message": "The PDF could not be made.",
             "count": 4, "last_at": "2026-11-30T11:58:00+00:00"},
            {"method": "POST", "route": "/api/explore/ask", "status": 429, "code": "question_limit", "message": "No questions left.",
             "count": 1, "last_at": "2026-11-29T08:00:00+00:00"},
        ],
        "recent": [{"at": "2026-11-30T11:58:00+00:00", "method": "GET", "route": "/api/reports/{id}/pdf", "status": 500,
                    "code": "render_failed", "message": "The PDF could not be made.", "via": "terminal", "subject": "T-000003"}],
    },
    "tickets": [T, {**T, "key": "PHX-40", "title": "An old one", "status": "closed", "status_label": "Closed"}],
    "disclosures": [
        {"disclosure_id": "T-000003", "title": "Cancer T-cell therapy", "office_name": "Aldermoor University",
         "submitted_at": "2026-11-28T09:00:00+00:00",
         "status": "scoring", "job": {"id": 9, "status": "running", "stage": "enrich", "stage_progress": 0.4, "attempts": 2, "error": None,
                                      "finished_at": None}},
        {"disclosure_id": "T-000004", "title": "Scaffolds", "office_name": "Aldermoor University",
         "submitted_at": "2026-11-27T09:00:00+00:00",
         "status": "failed", "job": {"id": 8, "status": "failed", "stage": "score", "stage_progress": None, "attempts": 3,
                                     "error": "timed out", "finished_at": "2026-11-27T10:00:00+00:00"}},
    ],
    "activity": [{"at": "2026-11-30T11:50:00+00:00", "actor": "casey", "actor_label": "Casey Rowe, Aldermoor University",
                  "action": "sign_in", "target": None, "via": "terminal"}],
    "now": "2026-11-30T12:00:00+00:00",
}  # fmt: skip


class Fake(BaseHTTPRequestHandler):
    log = []
    desk = True  # signed in to the Phaneris Admin workspace as staff or an admin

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
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        Fake.log.append((method, url.path, q, body, self.headers.get("X-Phaneris-Background")))
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self._send(401, {"error": "Sign in to continue.", "code": "signed_out"})
        path = url.path
        if path == "/api/tickets" and method == "GET":
            if q.get("scope") == "queue" and not Fake.desk:
                return self._send(403, {"error": "The queue is for Phaneris staff."})
            rows = [T] if q.get("scope") == "queue" else [T]
            return self._send(200, {"tickets": rows, "counts": COUNTS, "desk": Fake.desk, "page": 1, "more": q.get("scope") == "queue"})
        if path == "/api/tickets" and method == "POST":
            return self._send(201, {"ticket": {**FULL, "key": "PHX-43", "title": body["title"], "events": []}})
        if path in ("/api/tickets/PHX-42", "/api/tickets/42") and method == "GET":
            return self._send(200, {"ticket": FULL, "can": {"comment": True, "status": ["closed"], "assign": Fake.desk, "priority": Fake.desk,
                                                            "add_participant": True, "follow": True}})  # fmt: skip
        if path == "/api/tickets/PHX-42/comments":
            return self._send(201, {"event": {"id": 9, "kind": "comment", "actor": JANE, "body": body["body"], "detail": {}, "created_at": "x"}})
        if path == "/api/tickets/PHX-42/status":
            if body["status"] != "closed" and not Fake.desk:
                return self._send(403, {"error": "Only an administrator can move a ticket to that status."})
            return self._send(200, {"ticket": {**FULL, "status": body["status"], "status_label": tickets.STATUS_LABEL[body["status"]]}})
        if path == "/api/tickets/PHX-42/assign":
            if not Fake.desk:
                return self._send(403, {"error": "Only an administrator can assign a ticket."})
            return self._send(200, {"ticket": {**FULL, "assignee": ADA if body["username"] == "ada" else None}})
        if path == "/api/tickets/PHX-42/priority":
            return self._send(200, {"ticket": {**FULL, "priority": body["priority"]}})
        if path == "/api/tickets/PHX-42/follow":
            return self._send(200, {"following": body["follow"]})
        if path == "/api/tickets/PHX-42/participants":
            return self._send(200, {"ticket": FULL})
        if path == "/api/notifications":
            return self._send(200, NOTES)
        if path == "/api/notifications/read":
            return self._send(200, {"unread": 0})
        if path.startswith("/api/support/"):
            if not Fake.desk:
                return self._send(403, {"error": "The support view is for Phaneris staff and admins."})
            if path == "/api/support/people":
                return self._send(200, {"people": [{"username": "casey", "display_name": "Casey Rowe", "label": "Casey Rowe, Aldermoor University",
                                                    "role": "client", "office_name": "Aldermoor University", "errors_7d": 5, "open_tickets": 1,
                                                    "last_seen_at": "2026-11-30T12:00:00+00:00"}]})  # fmt: skip
            if path == "/api/support/people/casey":
                return self._send(200, SUPPORT)
        self._send(404, {"error": "Not found."})

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")


@pytest.fixture
def url(tmp_path, monkeypatch):
    monkeypatch.setenv("PHANERIS_NO_KEYCHAIN", "1")
    monkeypatch.setenv("PHANERIS_NO_UPDATE", "1")
    monkeypatch.delenv("PHANERIS_TOKEN", raising=False)
    monkeypatch.setattr(store, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(store, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(store, "TOKEN_FILE", str(tmp_path / "token.json"))
    Fake.log, Fake.desk = [], True
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    server = f"http://127.0.0.1:{httpd.server_address[1]}"
    store.save_token(server, TOKEN)
    yield server
    httpd.shutdown()


class Pipe(io.StringIO):
    def isatty(self):
        return False


class Tty(io.StringIO):
    def isatty(self):
        return True


def run(capsys, url, *args):
    cli.main(["--server", url, "--no-color", *args])
    return capsys.readouterr().out


def failed(capsys, url, *args):
    with pytest.raises(SystemExit):
        cli.main(["--server", url, "--no-color", *args])
    return capsys.readouterr().err


def test_my_open_tickets_by_default_and_the_queue_for_staff(url, capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "160")
    out = run(capsys, url, "ticket")
    assert "PHX-42" in out and "Report PDF is blank" in out and "Open 1" in out and "Resolved 2" in out
    m, path, q, _, _ = Fake.log[-1]
    assert (m, path) == ("GET", "/api/tickets") and q["scope"] == "mine" and q["status"] == "open,in_progress,waiting"
    run(capsys, url, "ticket", "list", "--all", "--sort", "created")
    assert "status" not in Fake.log[-1][2] and Fake.log[-1][2]["sort"] == "created"
    run(capsys, url, "ticket", "--status", "in-progress,resolved")
    assert Fake.log[-1][2]["status"] == "in_progress,resolved"
    out = run(capsys, url, "ticket", "list", "--queue", "--assignee", "none", "--priority", "urgent")
    q = Fake.log[-1][2]
    assert q["scope"] == "queue" and q["assignee"] == "none" and q["priority"] == "urgent"
    assert "Aldermoor University" in out and "Jane Doe" in out and "--queue --page 2" in out
    data = json.loads(cli.main(["--server", url, "--json", "ticket"]) or capsys.readouterr().out)
    assert data["tickets"][0]["key"] == "PHX-42"


def test_the_queue_is_refused_to_people_outside_the_desk(url, capsys):
    Fake.desk = False
    err = failed(capsys, url, "ticket", "list", "--queue")
    assert "The queue is for Phaneris staff." in err and "phaneris login --office phaneris" in err


def test_a_new_ticket_from_flags_and_from_standard_input(url, capsys, monkeypatch):
    out = run(capsys, url, "ticket", "new", "--title", "Report PDF is blank", "--category", "bug", "--priority", "high",
              "--disclosure", "T-000003", "--description", "Every page is white.")  # fmt: skip
    assert "Opened PHX-43" in out
    m, path, _, body, _ = Fake.log[-1]
    assert (m, path) == ("POST", "/api/tickets")
    assert body == {"title": "Report PDF is blank", "description": "Every page is white.", "category": "bug", "priority": "high",
                    "disclosure_id": "T-000003"}  # fmt: skip
    monkeypatch.setattr("sys.stdin", Pipe("Line one\nLine two\n"))
    run(capsys, url, "ticket", "new", "--title", "Data looks wrong", "--category", "data", "--description-stdin")
    body = Fake.log[-1][3]
    assert body["description"] == "Line one\nLine two" and body["priority"] == "normal" and "disclosure_id" not in body


def test_a_new_ticket_without_a_terminal_says_what_is_missing(url, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", Pipe(""))
    err = failed(capsys, url, "ticket", "new", "--title", "Only a title")
    assert "--category" in err and "--description" in err and "--description-stdin" in err
    assert not [x for x in Fake.log if x[0] == "POST"]


def test_a_new_ticket_on_a_terminal_asks_for_what_is_missing(url, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", Tty(""))
    answers = iter(["Cannot sign in", "", "urgent", "It says my code is wrong.", "Twice.", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    out = run(capsys, url, "ticket", "new")
    assert "Opened PHX-43" in out
    body = Fake.log[-1][3]
    assert body == {"title": "Cannot sign in", "description": "It says my code is wrong.\nTwice.", "category": "question", "priority": "urgent"}


def test_one_ticket_with_people_and_the_thread_in_time_order(url, capsys):
    out = run(capsys, url, "ticket", "show", "phx-42")
    assert Fake.log[-1][1] == "/api/tickets/PHX-42"
    assert out.startswith("PHX-42  Report PDF is blank")
    assert "Open, high priority, bug, Aldermoor University" in out and "Jane Doe (jane)" in out and "Not assigned." in out
    assert "every page is white" in out and "blank.pdf" in out and "20 KB" in out and "You follow this ticket." in out
    assert "Ada Lovelace (ada)  mentioned" in out
    opened, replied, added, moved = (out.index(x) for x in ("opened the ticket", "replied", "added Ada Lovelace", "changed the status"))
    assert opened < replied < added < moved
    assert "from Open to In progress" in out and "    @ada can you look?" in out
    assert "phaneris ticket comment PHX-42 TEXT" in out and "phaneris ticket status PHX-42 closed" in out
    run(capsys, url, "ticket", "show", "42")
    assert Fake.log[-1][1] == "/api/tickets/PHX-42"
    assert "not a ticket key" in failed(capsys, url, "ticket", "show", "T-000003")


def test_a_ticket_no_one_can_see(url, capsys):
    err = failed(capsys, url, "ticket", "show", "PHX-9")
    assert "no ticket PHX-9" in err and "phaneris ticket list" in err


def test_replies_from_words_and_from_standard_input(url, capsys, monkeypatch):
    out = run(capsys, url, "ticket", "comment", "PHX-42", "Still", "blank", "@ada")
    assert "Replied on PHX-42" in out and Fake.log[-1][1:4:2] == ("/api/tickets/PHX-42/comments", {"body": "Still blank @ada"})
    monkeypatch.setattr("sys.stdin", Pipe("From a file\n"))
    run(capsys, url, "ticket", "comment", "PHX-42")
    assert Fake.log[-1][3] == {"body": "From a file"}
    monkeypatch.setattr("sys.stdin", Pipe(""))
    assert "the reply is empty" in failed(capsys, url, "ticket", "comment", "PHX-42")


def test_follow_and_unfollow(url, capsys):
    assert "You follow PHX-42" in run(capsys, url, "ticket", "follow", "PHX-42")
    assert Fake.log[-1][3] == {"follow": True}
    assert "You no longer follow PHX-42" in run(capsys, url, "ticket", "unfollow", "PHX-42")
    assert Fake.log[-1][3] == {"follow": False}


def test_status_assign_priority_and_add(url, capsys):
    out = run(capsys, url, "ticket", "status", "PHX-42", "in-progress", "--note", "Looking at the logs")
    assert "PHX-42 is now In progress." in out and Fake.log[-1][3] == {"status": "in_progress", "note": "Looking at the logs"}
    assert "is not a status" in failed(capsys, url, "ticket", "status", "PHX-42", "done")
    assert "assigned to Ada Lovelace" in run(capsys, url, "ticket", "assign", "PHX-42", "ada")
    assert Fake.log[-1][3] == {"username": "ada"}
    assert "not assigned to anyone" in run(capsys, url, "ticket", "assign", "PHX-42", "--none")
    assert Fake.log[-1][3] == {"username": None}
    assert "now urgent priority" in run(capsys, url, "ticket", "priority", "PHX-42", "urgent")
    assert "Added casey to PHX-42" in run(capsys, url, "ticket", "add", "PHX-42", "casey")
    assert Fake.log[-1][1:4:2] == ("/api/tickets/PHX-42/participants", {"username": "casey"})


def test_the_server_says_who_may(url, capsys):
    Fake.desk = False
    assert "Only an administrator can assign a ticket." in failed(capsys, url, "ticket", "assign", "PHX-42", "ada")
    assert "Only an administrator can move" in failed(capsys, url, "ticket", "status", "PHX-42", "resolved")
    assert "is now Closed" in run(capsys, url, "ticket", "status", "PHX-42", "closed")


def test_notifications_unread_first_and_read_all(url, capsys):
    out = run(capsys, url, "notifications")
    assert "1 unread notification." in out and "Ada Lovelace replied on PHX-42" in out and "PHX-41" not in out
    assert "PHX-41 was resolved" in run(capsys, url, "notifications", "--all")
    assert "Marked every notification read." in run(capsys, url, "notifications", "--read-all")
    assert Fake.log[-1][1:4:2] == ("/api/notifications/read", {"all": True})


def test_the_support_view_is_grouped_and_says_it_is_recorded(url, capsys):
    out = run(capsys, url, "support", "casey")
    assert Fake.log[-1][1] == "/api/support/people/casey" and Fake.log[-1][4] is None
    assert out.startswith("Casey Rowe, Aldermoor University (casey)")
    assert "client, Aldermoor University, active, two-step off" in out
    assert "Errors in the last 7 days (5)" in out and "GET /api/reports/{id}/pdf" in out and "500 render_failed" in out
    assert "Open tickets (1)" in out and "PHX-42" in out and "and 1 resolved or closed" in out and "PHX-40" not in out
    assert "running, enrich 40%, attempt 2" in out and "failed, score, attempt 3: timed out" in out
    assert "signed in" in out and "(terminal)" in out
    assert "Opening this view is recorded in the audit log." in out
    first_group = out.index("render_failed")
    assert out.index("question_limit") > first_group
    data = json.loads(cli.main(["--server", url, "--json", "support", "casey"]) or capsys.readouterr().out)
    assert data["errors"]["recent"][0]["via"] == "terminal"


def test_the_people_search_and_who_may_open_it(url, capsys):
    out = run(capsys, url, "support", "--search", "rowe")
    assert Fake.log[-1][1:3] == ("/api/support/people", {"q": "rowe"})
    assert "Casey Rowe, Aldermoor University" in out and "casey" in out
    Fake.desk = False
    err = failed(capsys, url, "support", "casey")
    assert "for Phaneris staff and admins" in err and "phaneris login --office phaneris" in err


def test_watch_refreshes_in_the_background_until_ctrl_c(url, capsys, monkeypatch):
    sleeps = []

    def sleep(n):
        sleeps.append(n)
        if len(sleeps) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", sleep)
    out = run(capsys, url, "support", "casey", "--watch")
    reads = [x for x in Fake.log if x[1] == "/api/support/people/casey"]
    assert len(reads) == 3 and sleeps == [5, 5, 5]
    assert reads[0][4] is None and reads[1][4] == "1" and reads[2][4] == "1"  # only the first one counts as activity
    assert out.count("Opening this view is recorded") == 3 and "Ctrl-C stops" in out
    sleeps.clear()
    run(capsys, url, "support", "casey", "--watch", "15")
    assert sleeps[0] == 15
    assert "--watch does not go with --json" in failed(capsys, url, "--json", "support", "casey", "--watch")


def test_tickets_in_the_bar_and_a_key_alone(url, capsys):
    out = run(capsys, url, "TICKETS")
    assert "PHX-42" in out and "Report PDF is blank" in out
    out = run(capsys, url, "PHX-42")
    assert "PHX-42  Report PDF is blank" in out and "Thread (4)" in out
    out = run(capsys, url, "PHX-42", "TICKETS")
    assert "Thread (4)" in out


def test_the_tickets_pane_renders_in_the_window(url, capsys):
    pytest.importorskip("textual")
    import argparse
    import asyncio

    from phaneris_cli import tui

    store.write_config({**store.read_config(), "role": "client", "welcome_off": True})
    args = argparse.Namespace(server=url, json=False, no_color=False, theme=None, disclosure=None, cites=False)
    app = tui.PhanerisApp(cli.signed_in(args), args, start="PHX-42")

    async def settle(pilot):
        for _ in range(3):
            await pilot.pause()
            await app.workers.wait_for_complete()
        await pilot.pause()

    async def go():
        async with app.run_test(size=(140, 45)) as pilot:
            await settle(pilot)
            view = app.query(tui.TicketsView).first()
            text = str(view.query_one(".body").render())
            assert "PHX-42  Report PDF is blank" in text and "Thread (4)" in text
            assert "PHX-42 TICKETS" in [str(t.label) for t in app.query("Tab")]

    asyncio.run(go())
