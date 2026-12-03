"""phaneris: use Phaneris from a terminal with your own account.

What you can see and do is exactly what the console allows your account. The server decides every limit; this
program shows what it answers.
"""

import argparse
import getpass
import json
import shutil
import os
import platform
import re
import sys
import time
import webbrowser
from urllib.parse import quote

from . import __version__, store
from . import admin as admin_view
from . import tickets as tickets_view
from . import usage as usage_view
from .api import Api, ApiError
from .style import Style, pct

DEFAULT_SERVER = "https://www.phaneris.co"
STAGE_WIDTH = 28
NOT_MEASURED_SHOWN = 10

HELP = """\
Use Phaneris from a terminal with your own account.

Type phaneris with no words to open the Phaneris window: type any name, disclosure or question in its bar; /kg or
Ctrl-G asks the whole knowledge graph. See: phaneris guide window.

Account
  login                 sign in with your username and password (--passkey: with a passkey, in the browser)
  logout                end this sign-in
  whoami [--banner]     who you are signed in as
  version               this program's version and the server's
  history [--clear]     what you ran in the command bar, used for Tab suggestions
  tui [SUBJECT CODE]    full-screen mode: panes, tabs, a walkable map (needs the optional extra)
  welcome [--on]        the welcome phaneris shows first (--on: show it again after "don't show this again")
  guide [TOPIC]         the full guide in the terminal (help TOPIC too; --search WORD)
  doctor                check Python, the server, your sign-in and where it is kept

Disclosures and reports
  disclosures           your office's disclosures
  disclosures show ID   one disclosure's report: every score marked Real or Inferred
  report ID [--pdf F]   the same report; --pdf saves the designed report PDF
  score FILE            enter a new disclosure from a JSON file and follow its scoring
  jobs                  your scoring jobs

Questions
  ask "Q" --disclosure ID   ask about one of your disclosures and what it connects to
  ask "Q" --graph           ask across the whole knowledge graph (metered)
  ask -i                    a conversation, keeping the earlier questions
  usage                     questions you have left
  buy                       request 100 more questions ($5)

Knowledge graph (Phaneron)
  graph search TEXT --disclosure ID    records around your disclosure that match
  graph record NODE --disclosure ID    one record and what it links to
  graph related NODE --disclosure ID   the records one step from it

Admins (signed in to the Phaneris Admin workspace; changes ask for your password and two-step code)
  admin users [--search T] [--filter F,F] [--sort KEY]   everyone, with access, address and 30 days of use
  admin user NAME [--history]                            one person: limits and where each comes from, sign-ins
  admin set NAME [NAME...] FIELD=VALUE... [--preset P]   limits for one person or many (VALUE default clears it)
  admin signout NAME [NAME...] [--session KIND:ID]       end every sign-in, or one
  admin office OFFICE [FIELD=VALUE...]                   an office's defaults, shown or changed
  admin presets [apply P NAME... | save P FIELD=VALUE... | delete P]

Support tickets
  ticket [list] [--all] [--status S,S] [--queue]   your tickets (--queue: every ticket, Phaneris staff)
  ticket new [--title T] [--category C]            report a problem; asks for what is missing
  ticket show PHX-42                               who is on it and the whole thread
  ticket comment PHX-42 TEXT                       reply (@username brings someone in)
  ticket follow|unfollow PHX-42                    be told about replies and changes, or stop
  ticket status PHX-42 STATUS [--note T]           open, in_progress, waiting, resolved, closed
  ticket assign PHX-42 NAME|--none                 admins; also: ticket priority PHX-42 P
  ticket add PHX-42 NAME                           add someone to the ticket
  notifications [--all] [--read-all]               replies and changes on your tickets
  support USERNAME [--watch [S]]                   admins: one person's errors, tickets, disclosures, activity
  support --search TEXT                            admins: find the person first

Functions: phaneris <SUBJECT> <CODE>, or phaneris go "<SUBJECT> <CODE>"
  A subject is a disclosure id, a patent number (US 8916381), a "person or owner", a patent class (A61K),
  or a record id from another screen. With no words, phaneris opens the command bar.
  DES   what it is              SCR   scores, deal stages, Real or Inferred
  WHY   what moves the score    CMP   comparables and how far they got
  GRF   neighbourhood map       ASK   a conversation about it
  OWN   ownership and timeline  CLS   patent class trends
  HIST  score history           PORT  my office's board
  HELP  what applies to a subject
  Examples: phaneris T-000003 SCR    phaneris "Carl H. June" GRF    phaneris PORT

Options for every command: --json (machine-readable), --no-color, --theme phaneris|amber, --server URL.
Run "phaneris COMMAND --help" for a command's options. Documentation: https://www.phaneris.co/docs/terminal
"""


# ------------------------------------------------------------------ output


class Out:
    def __init__(self, args):
        self.as_json = args.json
        self.no_color = args.json or args.no_color
        self.s = Style(color=False if self.no_color else None, theme=getattr(args, "theme", None))

    def data(self, value, text=None):
        """JSON with --json, otherwise the readable text (a string, or a function that prints it)."""
        if self.as_json:
            print(json.dumps(value, indent=2, default=str))
        elif callable(text):
            text()
        elif text is not None:
            print(text)


class Fail(Exception):
    def __init__(self, message, hint=None, code=1):
        super().__init__(message)
        self.message, self.hint, self.code = str(message), hint, code  # always text, whatever the server sent


def fail(message, hint=None, code=1):
    raise Fail(message, hint, code)


# ------------------------------------------------------------------ setup


def server_of(args):
    return (args.server or os.environ.get("PHANERIS_URL") or store.read_config().get("server") or DEFAULT_SERVER).rstrip("/")


def check_server(server):
    if not (server.startswith("https://") or re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", server)):
        fail("the server must use https (or be this computer).", "Use --server https://...")


def signed_in(args):
    server = server_of(args)
    token = store.load_token(server)
    if not token:
        fail(f"not signed in to {server}.", "Run: phaneris login")
    return Api(server, token)


def remember(**values):
    cfg = store.read_config()
    cfg.update({k: v for k, v in values.items() if v is not None})
    store.write_config(cfg)


HINTS = {
    "browser_only": "Open the console in a browser for this.",
    "question_limit": "Buy 100 more for $5: phaneris buy (Ctrl-B in the window). See what is left: phaneris usage",
    "not_your_disclosure": "Open one of yours (phaneris disclosures), or ask the whole knowledge graph: phaneris ask --graph (/kg in the window)",
    "lookup_limit": "The limit resets within the hour.",
    "disclosure_required": "Add --disclosure ID (see: phaneris disclosures).",
    "password_change_required": "Sign in once at the console in a browser, choose your password, then run: phaneris login",
    "out_of_reach": "Lookups reach what your disclosure connects to. Ask across the graph: phaneris ask --graph (/kg in the window)",
    "update_required": "Update the command line: pipx upgrade phaneris-cli",
    "not_uploader": "Ask an admin to allow graph uploads for your account.",
    "two_step_required": "Turn on two-step sign-in in the console (Settings), then run: phaneris login",
    "terminal_only": "Run: phaneris push-graph FILE.graphml",
    "upload_busy": "See what is arriving: phaneris push-graph --status",
    "upload_limit": "See today's uploads: phaneris push-graph --status",
    "graph_shrank": "Check the export. If it is right, an admin loads it with scripts/update_graph.sh.",
    "upload_rejected": "Nothing went live. Run phaneris push-graph again; it starts over.",
    "test_out_of_date": "Test the file again: phaneris push-graph FILE --test",
    "not_a_test": "See the uploads: phaneris push-graph --status",
}


def explain(e):
    """A server error as a message and the next step."""
    if e.code == "timeout" or e.status == 504:
        return Fail(e.message, None)  # the message already says what happened and that nothing was counted
    if e.status == 0:
        return Fail(e.message, "Check your network, then run: phaneris doctor")
    if e.status == 401 and e.code == "idle_signed_out":
        return Fail(e.message, None if "phaneris login" in e.message else "Run: phaneris login")
    if e.status == 401:
        return Fail(e.message, "Your sign-in may have ended. Run: phaneris login")
    if e.status == 503 and "not switched on" in e.message:
        return Fail(e.message, "Nothing was counted. Questions are being set up on this site; try again later.")
    if e.status in (502, 503):  # the answer service busy or failing: nothing was counted
        return Fail(e.message, None if "Nothing was counted" in e.message else "Nothing was counted. Try again in a minute.")
    if e.code == "two_step_setup_required":
        return Fail(e.message, "Sign in to the console in a browser, set up two-step sign-in, then run: phaneris login")
    return Fail(e.message, HINTS.get(e.code))


def api_errors(fn):
    def run(args, out):
        try:
            fn(args, out)
        except ApiError as e:
            raise explain(e) from None

    return run


# ------------------------------------------------------------------ console data


def disclosure_rows(data):
    """The office's disclosures as the console lists them. While the console lists only knowledge-graph disclosures
    (graph_only), those: each with its two scored metrics; its full report is the console page."""
    if data.get("graph_only"):
        states = data.get("states") or {}
        return [
            {
                "key": g["id"],
                "id": g["id"],
                "name": g.get("name") or g.get("title") or "",
                "title": g.get("title") or "",
                "institution": g.get("institution") or "",
                "patent": str(g.get("patent") or ""),
                "as_of": g.get("disclosure_date") or "",
                "deal_chance": None,
                "full_estimate": None,
                "recommendation": None,
                "scored_live": False,
                "state": states.get(g["id"], "active"),
                "graph": True,
                "ipd": (g.get("scores") or {}).get("ipd"),
                "ms": (g.get("scores") or {}).get("ms"),
            }  # fmt: skip
            for g in data.get("graph_examples") or []
            if states.get(g["id"]) != "deleted"
        ]
    run = data["run"]
    names = (run.get("ui") or {}).get("names") or {}
    complete = (run.get("complete") or {}).get("ideas") or {}
    states = data.get("states") or {}
    rows = []
    for key, idea in run["ideas"].items():
        if idea.get("opened") or states.get(idea["id"]) == "deleted":
            continue
        c = complete.get(key) or {}
        rows.append(
            {
                "key": key,
                "id": idea["id"],
                "name": (names.get(key) or {}).get("name") or idea.get("title", ""),
                "title": idea.get("title", ""),
                "institution": idea.get("inst", ""),
                "patent": idea.get("patent", ""),
                "as_of": idea.get("asof", ""),
                "deal_chance": (c.get("real") or {}).get("p_out"),
                "full_estimate": (c.get("complete") or {}).get("p_out"),
                "recommendation": (c.get("complete") or {}).get("verdict"),
                "scored_live": bool(idea.get("live")),
                "state": states.get(idea["id"], "active"),
            }
        )
    return rows


def find_row(data, ident):
    want = ident.strip().lower()
    for r in disclosure_rows(data):
        if want in (r["id"].lower(), r["key"].lower(), r["name"].lower(), str(r["patent"]).lower()):
            return r
    return None


def resolve_disclosure(api, ident):
    r = find_row(api.get("/console"), ident)
    if not r:
        fail(f"no disclosure {ident} in your office.", "List them with: phaneris disclosures")
    remember(last_disclosure=r["id"])
    return r


# ------------------------------------------------------------------ account


@api_errors
def cmd_login(args, out):
    server = server_of(args)
    check_server(server)
    api = Api(server)
    name = args.name or f"{os.environ.get('USER') or os.environ.get('USERNAME') or 'user'} on {platform.node()}"[:60]
    if args.browser:
        token = browser_login(api, server, name, args, out)
    else:
        token = password_login(api, name, args, out)
    where = store.save_token(server, token)
    me = Api(server, token).get("/auth/me")["user"]
    remember(server=server, role=me["role"], username=me["username"])
    s = out.s

    def text():
        print()
        s.wordmark()
        print(f"Signed in as {s.bold(me['display_name'])} ({me['username']}, {me['role']}) in {s.bold(me['workspace'])}.")
        if where == "keychain":
            print(s.dim("The sign-in is kept in the macOS keychain and lasts 30 days."))
        else:
            print(s.warn("No keychain was found, so the sign-in is in a file only your account can read: " + where))

    out.data({"signed_in": True, "server": server, "user": me, "kept_in": "keychain" if where == "keychain" else "file"}, text)


def password_login(api, name, args, out):
    username = args.username or os.environ.get("PHANERIS_USERNAME")
    if args.password_stdin:
        if not username:
            fail("--password-stdin needs --username or PHANERIS_USERNAME.")
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            fail("no terminal to ask for the password.", "Use --password-stdin with a secrets manager, or --browser.")
        if not username:
            username = input("Username: ").strip()
        password = getpass.getpass("Password: ")
    if not username or not password:
        fail("enter your username and password.")
    office = args.office
    if office is None and sys.stdin.isatty() and not args.password_stdin and not out.as_json:
        office = choose_office(api, out)
    body = {"username": username, "password": password, "workspace": office or None, "client_name": name}
    if args.code:
        body["code"] = args.code
    try:
        try:
            got = api.post("/cli/login/password", body)
        except ApiError as e:
            if e.code != "two_step_required":
                raise
            if not sys.stdin.isatty() or args.password_stdin:
                fail(e.message, "Add --code with the 6-digit code from your authenticator app, or use --browser.")
            body["code"] = input("Two-step code from your authenticator app (or a recovery code): ").strip()
            got = api.post("/cli/login/password", body)
    except ApiError as e:
        if e.code == "two_step_invalid":
            fail(e.message, "Codes change every 30 seconds; enter the newest one, or a recovery code.")
        if e.code == "two_step_setup_required":
            fail(e.message, "Admins set up two-step sign-in in the console first (Settings).")
        if e.status == 401:
            fail(e.message, "Check the username and password. After 5 wrong tries the username waits 15 minutes.")
        if e.status == 429:
            fail(e.message)
        if e.code == "workspace_not_allowed":
            fail(e.message, "Leave out --office to use your own office.")
        raise
    finally:
        password = None  # noqa: F841  dropped as soon as it is sent
        body = None
    return got["token"]


def choose_office(api, out):
    try:
        offices = [w for w in api.get("/workspaces")["workspaces"]]
    except ApiError:
        return None
    if len(offices) < 2:
        return None
    print("Office (Enter for your own):")
    for i, w in enumerate(offices, 1):
        note = "  (Phaneris staff only)" if w.get("kind") == "admin" else ""
        print(f"  {i}. {w['name']}{note}")
    pick = input("Number: ").strip()
    if pick.isdigit() and 1 <= int(pick) <= len(offices):
        return offices[int(pick) - 1]["id"]
    return None


def browser_login(api, server, name, args, out):
    start = api.post("/cli/login/start", {"client_name": name})
    url = f"{server}/console/cli?code={start['user_code']}"
    if not out.as_json:
        print(f"To sign in, open {url}")
        if args.passkey:
            print("choose Sign in with a passkey there (fingerprint, face or PIN), then approve the code "
                  f"{out.s.bold(start['user_code'])}.")  # fmt: skip
        else:
            print(f"and approve the code {out.s.bold(start['user_code'])} while signed in to the console.")
        print("Waiting for approval (Ctrl-C to stop)...", flush=True)
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001  the printed link still works
            pass
    interval = max(2, int(start.get("interval", 4)))
    deadline = time.time() + int(start.get("expires_in", 600))
    while time.time() < deadline:
        time.sleep(interval)
        got = api.post("/cli/login/poll", {"device_code": start["device_code"]})
        if got.get("status") == "slow_down":
            interval += 2
        elif got.get("status") == "approved":
            return got["token"]
    fail("the code expired before it was approved.", "Run: phaneris login --browser")


@api_errors
def cmd_logout(args, out):
    server = server_of(args)
    token = store.load_token(server)
    if token:
        try:
            Api(server, token).post("/cli/logout")
        except ApiError:
            pass  # already ended on the server; forget it here anyway
    store.delete_token(server)
    out.data({"signed_out": True, "server": server}, f"Signed out of {server}.")


@api_errors
def cmd_whoami(args, out):
    api = signed_in(args)
    me = api.get("/auth/me")["user"]
    remember(role=me["role"], username=me["username"])
    s = out.s

    def text():
        if args.banner:
            s.wordmark()
        print(f"{s.bold(me['display_name'])} ({me['username']}), {me['role']}, office {me['workspace']}, on {api.server}")

    out.data({"server": api.server, "user": me}, text)


@api_errors
def cmd_config(args, out):
    cfg = store.read_config()
    if args.setting == "auto-update" and args.value:
        cfg["auto_update"] = args.value == "on"
        store.write_config(cfg)
    on = cfg.get("auto_update", True) is not False
    env_off = os.environ.get("PHANERIS_NO_UPDATE", "") not in ("", "0")
    note = " (PHANERIS_NO_UPDATE is set, so it is off here anyway)" if on and env_off else ""
    out.data(
        {"auto_update": on and not env_off},
        f"auto-update {'on' if on else 'off'}{note}: at most once a day, a newer client is installed with pipx before a command runs."
        + ("" if on else " Turn it on: phaneris config auto-update on"),
    )


def cmd_version(args, out):
    server = server_of(args)
    try:
        health = Api(server).get("/health")
        server_version = health.get("version", "unknown")
    except ApiError as e:
        server_version = f"unreachable ({e.message})"
    out.data(
        {"client": __version__, "server": server, "server_version": server_version, "python": platform.python_version()},
        f"phaneris {__version__} (Python {platform.python_version()})\nserver {server}: {server_version}",
    )


@api_errors
def cmd_doctor(args, out):
    s = out.s
    server = server_of(args)
    checks = []

    def check(name, ok, detail, hint=None):
        checks.append({"check": name, "ok": ok, "detail": detail, **({"next": hint} if hint and not ok else {})})

    v = sys.version_info
    check("Python", v >= (3, 10), platform.python_version(), "Install Python 3.10 or newer.")
    try:
        t0 = time.time()
        health = Api(server).get("/health")
        check("Server", bool(health.get("ok")), f"{server} answered in {int((time.time() - t0) * 1000)} ms, version {health.get('version', '?')}")
    except ApiError as e:
        check("Server", False, f"{server}: {e.message}", "Check your network or --server.")
    token = store.load_token(server)
    if not token:
        check("Sign-in", False, "not signed in", "Run: phaneris login")
    else:
        try:
            me = Api(server, token).get("/auth/me")["user"]
            check("Sign-in", True, f"{me['username']} ({me['role']}) in {me['workspace']}")
        except ApiError as e:
            check("Sign-in", False, e.message, "Run: phaneris login")
    kept = store.where_kept(server)
    check(
        "Kept in",
        kept != "file-open",
        {
            "keychain": "the macOS keychain",
            "file": store.TOKEN_FILE + " (only you can read it)",
            "file-open": store.TOKEN_FILE + " can be read by others",
            "none": "nothing stored",
        }[kept],  # fmt: skip
        "Run: chmod 600 " + store.TOKEN_FILE,
    )

    def text():
        for c in checks:
            line = f"{s.mark(c['ok'])}  {c['check']:<9} {c['detail']}"
            print(line)
            if c.get("next"):
                print(f"   {s.dim('next:')} {c['next']}")

    out.data(checks, text)
    if not all(c["ok"] for c in checks if c["check"] != "Sign-in"):
        sys.exit(1)


def cmd_history(args, out):
    from . import history

    if args.clear:
        history.clear()
        return out.data({"cleared": True}, "The command bar history is empty.")
    lines = history.load()
    ranked = history.ranked(lines)
    out.data(
        {"file": history.path(), "lines": lines, "most_used_first": ranked},
        lambda: (
            print("\n".join(lines[-20:]) if lines else "Nothing yet. The command bar keeps what you run there (never your questions)."),
            lines and print(out.s.dim(f"\n{len(lines)} kept in {history.path()}, at most 500. Empty it with: phaneris history --clear")),
        ),
    )


# ------------------------------------------------------------------ disclosures and reports


@api_errors
def cmd_disclosures(args, out):
    api = signed_in(args)
    if args.action == "show":
        if not args.id:
            fail("give a disclosure id.", "Example: phaneris disclosures show T-000003")
        return show_report(api, args.id, args, out)
    rows = disclosure_rows(api.get("/console"))
    s = out.s

    def text():
        if any(r.get("graph") for r in rows):
            print(s.table([[r["id"], r["name"], r["as_of"], _n(r.get("ipd")), _n(r.get("ms"))] for r in rows],
                          ["ID", "Name", "Disclosed", "IP defensibility", "Market signal"]))  # fmt: skip
            print(s.dim(f"\n{len(rows)} disclosure{'s' if len(rows) != 1 else ''}. Open one with: phaneris ID DES, or phaneris ID GRF"))
            return
        print(
            s.table(
                [[r["id"], r["name"], r["as_of"], pct(r["deal_chance"]), r["recommendation"] or ""] for r in rows],
                ["ID", "Name", "As of", "Deal chance", "Recommendation"],
            )
        )
        print(s.dim(f"\n{len(rows)} disclosure{'s' if len(rows) != 1 else ''}. Open one with: phaneris disclosures show ID"))

    out.data(rows, text)


def _n(v):
    return "n/a" if v is None else str(v)


def graph_brief(s, r, server):
    """A knowledge-graph disclosure's brief: what the list knows of it and its two scored metrics, as lines."""
    patent = f"US {int(r['patent']):,}" if str(r.get("patent") or "").isdigit() else "none recorded"
    facts = [("Institution", r["institution"]), ("Patent", patent), ("Disclosed", r["as_of"]),
             ("IP defensibility", "not scored" if r.get("ipd") is None else f"{r['ipd']} of 100"),
             ("Market signal", "not scored" if r.get("ms") is None else f"{r['ms']} of 100")]  # fmt: skip
    out = [f"  {s.dim(k.ljust(18))}{v}" for k, v in facts]
    out.append(s.dim("  The other seven metrics are being worked on."))
    out.append("")
    out.append(s.dim("Full report: ") + f"{server}/console/disclosures/{r['id']}")
    return out


def show_report(api, ident, args, out):
    r = resolve_disclosure(api, ident)
    if r.get("graph"):
        s = out.s
        return out.data(r, lambda: print(s.bold(r["name"]) + "  " + s.dim(r["id"]) + "\n" + "\n".join(graph_brief(s, r, api.server))))
    summary = api.get(f"/disclosures/{quote(r['id'], safe='')}/summary")["summary"]
    s = out.s

    def text():
        print(s.bold(summary["name"]) + "  " + s.dim(summary["id"]))
        if summary.get("title") and summary["title"] != summary["name"]:
            print(s.wrap(summary["title"]))
        bits = [b for b in (summary.get("institution"), summary.get("patent") and f"patent {summary['patent']}", f"as of {summary.get('as_of')}",
                            f"scored {summary.get('scored')}") if b]  # fmt: skip
        print(s.dim(" · ".join(bits) if s.color else ", ".join(bits)))
        print()
        print(s.rule("Outlook"))
        d, f = summary["deal_chance"], summary["full_estimate"]
        rng = d.get("range") or []
        extra = []
        if len(rng) == 2:
            extra.append(f"range {pct(rng[0])} to {pct(rng[1])}")
        if d.get("percentile") is not None:
            extra.append(f"{d['percentile']:.0f}th percentile")
        if d.get("times_average") is not None:
            extra.append(f"{d['times_average']}× average")
        print(f"  {'Deal chance, real data':<26}{s.bold(pct(d.get('real_data'))):<8}  {s.dim(', '.join(extra))}")
        fe = [f"{f['percentile']:.0f}th percentile"] if f.get("percentile") is not None else []
        print(f"  {'Full estimate':<26}{s.bold(pct(f.get('p_out'))):<8}  {s.dim(', '.join(fe + ['adds the metrics with no history']))}")
        print(f"  {'Recommendation':<26}{s.bold(summary.get('recommendation') or 'not set')}")
        if summary.get("flags_raised"):
            print(f"  {'Flags raised':<26}{s.bad(', '.join(summary['flags_raised']))}")
        for g in summary.get("gates") or []:
            state = s.bad(g["state"]) if g["state"] == "raised" else g["state"]
            print(f"  {'Check: ' + g['name']:<26}{state}")
            if g.get("why"):
                print(s.dim(s.wrap(g["why"], indent=" " * 28)))
        print()
        print(s.rule("Metrics"))
        middle = "middle (0.5), nothing usable"
        rows = [[m["name"], f"{m['score']:.2f}", m["kind"], f"{m['facts_measured']} of {m['facts_total']}", middle if m.get("middle") else ""]
                for m in summary["metrics"]]  # fmt: skip
        print(s.table(rows, ["Metric", "Score", "Basis", "Facts found", "Note"], {2: lambda c: s.kind(c.strip()) + c[len(c.strip()) :]}))
        facts = summary["facts"]
        print(s.dim(f"\n{facts['measured']} of {facts['total']} facts measured for this disclosure. {summary['scale']}"))
        nm = summary.get("not_measured") or []
        if nm:
            print()
            print(s.rule(f"Not measured ({len(nm)})"))
            shown = nm if args.all else nm[:NOT_MEASURED_SHOWN]
            for x in shown:
                print(s.wrap(f"{x['metric']}: {x['fact']}, {x['reason']}", indent="  "))
            if len(nm) > len(shown):
                print(s.dim(f"  and {len(nm) - len(shown)} more; add --all to list every one"))
        print()
        print(s.dim("Real: found for this disclosure. Inferred: a stand-in where nothing usable was found; never evidence."))
        print(f"Full report: {s.accent(api.server + '/console/disclosures/' + summary['id'])}")

    out.data(summary, text)


@api_errors
def cmd_report(args, out):
    api = signed_in(args)
    if args.pdf:
        r = resolve_disclosure(api, args.id)
        name = f"Phaneris_Report_{r['id']}.pdf"
        if r["scored_live"]:  # scored after the data import: the server makes the same designed report (a few seconds the first time)
            if not out.as_json and sys.stderr.isatty():
                print(out.s.dim("Preparing the PDF..."), file=sys.stderr)
            path = f"/jobs/{quote(r['key'])}/report.pdf"
        else:
            path = f"/reports/{quote(name)}"
        try:
            content, ctype = api.get(path, raw=True)
        except ApiError as e:
            if e.status == 404:
                fail(f"there is no PDF for {r['id']}.", f"Open it in the console: {api.server}/console/disclosures/{r['id']}")
            raise
        if not ctype.startswith("application/pdf"):
            fail("the server did not send a PDF.")
        with open(args.pdf, "wb") as fh:
            fh.write(content)
        out.data({"saved": args.pdf, "bytes": len(content)}, f"Saved {args.pdf} ({len(content) // 1024} KB).")
        return
    show_report(api, args.id, args, out)


EXAMPLE = {
    "id": "OTV-2026-001",
    "title": "A sensor that measures soil freezing from radar returns",
    "domain": "remote sensing",
    "abstract": (
        "A ground radar unit and processing method that estimate the share of frozen soil water from the change in radar backscatter between passes."
    ),
    "keywords": ["soil freezing", "radar"],
    "affiliations": ["Aldermoor University"],
    "patents": [],
    "publications": [],
    "grants": [],
    "clinical_trials": [],
    "inventors": [{"name": "Jane Doe", "orcid": ""}],
    "disclosure_date": "2026-01-15",
}


PIECE_TRIES = 3


def _send_piece(api, upload, kind, n, data):
    """One piece, tried again when the connection drops or the piece arrives damaged."""
    for attempt in range(1, PIECE_TRIES + 1):
        try:
            return api.put_bytes(f"/graph-uploads/{upload}/{kind}/{n}", data)
        except ApiError as e:
            if attempt == PIECE_TRIES or not (e.status == 0 or e.status >= 500 or e.code == "piece_damaged"):
                raise
            time.sleep(2 * attempt)


def _graph_status_text(s):
    live = (s.get("live") or {}).get("phaneron")
    if live:
        c = live.get("counts") or {}
        print(f"Live graph {live['graph']} (import {live['import']}): {c.get('nodes', 0):,} nodes, {c.get('edges', 0):,} edges")
    t = s.get("today") or {}
    print(f"Uploads started in the last 24 hours: {t.get('started', 0)} of {t.get('limit', 0)}")
    for r in s.get("recent") or []:
        c = r.get("counts") or {}
        why = f" ({r['problem']})" if r.get("problem") else ""
        print(f"  {r['id']:>4}  {str(r['created_at'])[:16]}  {r['by']:<12} {r['status']:<10} {r['graph']}  {c.get('nodes', 0):,} nodes{why}")
    t = s.get("test")
    if t:
        print(f"\nTest upload {t['id']} (graph {t['graph']}), not live:")
        _test_report_text(t.get("report") or {})
        if t.get("publishable"):
            print(f"Put it live: phaneris push-graph --publish {t['id']}    Drop it: phaneris push-graph --discard {t['id']}")
        else:
            print("The live data changed since this test. Test the file again before publishing.")


def _test_report_text(r):
    """What would change on the site if a tested graph went live."""
    if not r:
        return
    rows = [[x["type"], f"{x['live']:,}", f"{x['test']:,}", f"{x['test'] - x['live']:+,}"] for x in r.get("records") or []]
    width = max([len(x[0]) for x in rows] + [12])
    print(f"  {'Records':<{width}} {'live':>9} {'test':>9} {'change':>8}")
    for name, a, b, d in rows:
        print(f"  {name:<{width}} {a:>9} {b:>9} {d:>8}")
    print(f"  Records added {r.get('records_added', 0):,}, removed {r.get('records_removed', 0):,}. "
          f"Links added {r.get('links_added', 0):,}, removed {r.get('links_removed', 0):,}.")  # fmt: skip
    for key, word in (("disclosures_added", "added"), ("disclosures_removed", "removed")):
        n = r.get(f"{key}_count") or 0
        if n:
            more = f" and {n - len(r[key]):,} more" if n > len(r[key]) else ""
            print(f"  Disclosures {word}: {', '.join(r[key])}{more}")
    if r.get("loose_links"):
        print(f"  {r['loose_links']:,} links point at a record the graph does not have (skipped by the console), "
              f"for example {', '.join(r.get('loose_sample') or [])[:200]}")  # fmt: skip


@api_errors
def cmd_push_graph(args, out):
    """Upload a new knowledge graph export (only for accounts an admin allowed). The file is read and packed here; the
    server checks every piece and the whole, then puts it live and keeps the previous one to switch back to."""
    import pathlib

    from . import graphfile

    api = signed_in(args)
    status = api.get("/graph-uploads")  # checks the account, two-step sign-in and this client's version first
    if args.status:
        out.data(status, lambda: _graph_status_text(status))
        return
    if args.publish is not None:
        done = api.post(f"/graph-uploads/{args.publish}/publish")
        c = done.get("counts") or {}
        out.data(done, f"Live: tested upload {args.publish} is import {done['import']} with {c.get('nodes', 0):,} nodes and "
                       f"{c.get('edges', 0):,} edges. The previous import {done['previous']} is kept so an admin can switch back.")  # fmt: skip
        return
    if args.discard is not None:
        out.data(api.post(f"/graph-uploads/{args.discard}/discard"), f"Dropped test upload {args.discard}. Nothing changed on the site.")
        return
    if not args.file:
        fail("give the graph export to upload.", "phaneris push-graph ~/Downloads/asset_graph.graphml")
    path = pathlib.Path(args.file).expanduser()
    if not path.is_file():
        fail(f"no file at {path}")

    def say(text):
        if not out.as_json:
            print(text, flush=True)

    say(f"Reading {path.name} on this computer...")
    try:
        decl, graph_pieces, details_pieces, summary = graphfile.pack(path, status["limits"]["part_bytes"], note=args.note or "")
    except (OSError, ValueError, SyntaxError) as e:  # SyntaxError covers a GraphML file that is not valid XML
        fail(f"could not read the graph: {e}")
    c = decl["counts"]
    say(
        f"{c['nodes']:,} nodes and {c['edges']:,} edges ({c['disclosures']:,} disclosures, {c['patents']:,} patents, "
        f"{c['inventors']:,} inventors). Packed: graph {summary['graph_bytes'] / 1e6:.1f} MB, held fields "
        f"{summary['details_bytes'] / 1e6:.1f} MB. Graph {decl['graph_sha'][:12]}."
    )
    if summary["loose_edges"]:
        say(f"Note: {summary['loose_edges']:,} edges point at a node that is not in the graph. They are kept and skipped when read.")
    live = (status.get("live") or {}).get("phaneron") or {}
    if live.get("graph") == decl["graph_sha"][:12]:
        out.data({"status": "same", "graph": decl["graph_sha"]}, "This graph is already live. Nothing was uploaded.")
        return
    if args.check:
        out.data({"status": "checked", "graph": decl["graph_sha"], "counts": c}, "Checked only; nothing was uploaded.")
        return
    started = api.post("/graph-uploads", {**decl, "test": bool(args.test)})
    if started.get("status") == "same":
        out.data(started, started.get("message") or "This graph is already live.")
        return
    upload = started["upload"]
    pieces = [("graph", n, p) for n, p in enumerate(graph_pieces)]
    if started.get("send_details"):
        pieces += [("details", n, p) for n, p in enumerate(details_pieces)]
    sent = 0
    for i, (kind, n, data) in enumerate(pieces, 1):
        _send_piece(api, upload, kind, n, data)
        sent += len(data)
        say(f"  sent {i} of {len(pieces)} pieces ({sent / 1e6:.1f} MB)")
    if args.test:
        say("Checking the whole graph on the server and comparing it with the live one (it does not go live)...")
        done = api.post(f"/graph-uploads/{upload}/finish")

        def report():
            print(f"Tested: upload {upload} is kept as import {done['import']}, not live. Compared with live import {done['live_import']}:")
            _test_report_text(done.get("report") or {})
            print(f"Put it live: phaneris push-graph --publish {upload}    Drop it: phaneris push-graph --discard {upload}")

        out.data(done, report)
        return
    say("Checking the whole graph on the server and putting it live...")
    done = api.post(f"/graph-uploads/{upload}/finish")
    out.data(
        done,
        f"Live: upload {upload} is import {done['import']} with {c['nodes']:,} nodes and {c['edges']:,} edges. "
        f"The previous import {done['previous']} is kept so an admin can switch back.",
    )


@api_errors
def cmd_score(args, out):
    api = signed_in(args)
    try:
        with open(args.file) as fh:
            body = json.load(fh)
    except (OSError, ValueError) as e:
        fail(f"could not read {args.file}: {e}", "Start from: phaneris score --example > disclosure.json")
    try:
        sub = api.post("/intake", body)
    except ApiError as e:
        if e.status == 400:
            fail(e.message, "Check the file against: phaneris score --example")
        raise
    if sub.get("graph"):  # a prepared knowledge-graph disclosure: added at once with its graph report, nothing to score
        did = sub["graph"]
        remember(last_disclosure=did)
        out.data(
            {"disclosure": did, "status": "added", "from": "knowledge graph"},
            lambda: print(f"Added {did} to Disclosures with its knowledge graph report.\nSee the report with: phaneris report {did}"),
        )
        return
    job_id = sub["job"]
    if not out.as_json:
        print(f"Saved {body.get('id')}. Scoring job {job_id}.", flush=True)
    job = api.get(f"/jobs/{job_id}")["job"]
    if job["status"] == "queued" and not job.get("runner_online"):
        if not out.as_json:
            print("Scoring on the site from the disclosure and the knowledge graph...", flush=True)
        job = api.post(f"/jobs/{job_id}/run")["job"]
    last = None
    while job["status"] in ("queued", "running") and not args.no_follow:
        line = f"{job['stage']:<{STAGE_WIDTH}} {int((job.get('stage_progress') or 0) * 100):>3}%  about {job.get('eta_seconds', 0)} s left"
        if line != last and not out.as_json:
            print(line, flush=True)
            last = line
        time.sleep(3)
        job = api.get(f"/jobs/{job_id}")["job"]
    leaves = (job.get("scorecard") or {}).get("leaves") or {}
    if job["status"] == "scored":
        remember(last_disclosure=job["disclosure_id"])
    out.data(
        {"job": job_id, "status": job["status"], "disclosure": job["disclosure_id"], "deal_chance": leaves.get("out")},
        lambda: print(
            f"{job['status'].capitalize()}: {job['disclosure_id']}"
            + (f", deal chance {pct(leaves.get('out'))}" if leaves else "")
            + (f"\nSee the report with: phaneris report {job['disclosure_id']}" if job["status"] == "scored" else f"\n{job.get('message') or ''}")
        ),
    )


@api_errors
def cmd_jobs(args, out):
    api = signed_in(args)
    rows = api.get("/jobs").get("jobs", [])
    s = out.s

    def text():
        if not rows:
            print("No scoring jobs.")
            return
        print(s.table([[j["id"], j["disclosure_id"], j["status"], (j.get("created_at") or "")[:16].replace("T", " ")] for j in rows],
                      ["Job", "Disclosure", "Status", "Started"]))  # fmt: skip

    out.data(rows, text)


# ------------------------------------------------------------------ questions


def quota_line(q):
    if not q:
        return ""
    what = "about the whole knowledge graph" if q.get("kind") == "graph" else "about your disclosures"
    if q.get("unlimited"):
        return f"Questions {what}: no limit (admin)."
    window = f" in any {q['window_hours']} hours" if q.get("window_hours") else ""
    bought = f", {q['credits']} bought" if q.get("credits") else ""
    return f"Questions {what}: {q['free_left']} of {q['limit']} free left{window}{bought}."


def ask_scope(api, args):
    if args.graph:
        return {"kind": "graph"}, "the whole knowledge graph"
    last = store.read_config().get("last_disclosure")
    ident = args.disclosure or last
    if not ident:
        fail("say what to ask about.", "Add --disclosure ID, or --graph for the whole knowledge graph.")
    r = find_row(api.get("/console"), ident)
    if r:
        remember(last_disclosure=r["id"])
        return {"kind": "disclosure", "disclosure": r["id"]}, f"{r['name']} ({r['id']})"
    return not_a_disclosure(api, ident, last)


def not_a_disclosure(api, ident, last):
    """A question about something that is not one of your disclosures (a person, a patent, a class, someone else's):
    about the disclosure it was reached from, if it is within that one's reach; otherwise the whole knowledge graph,
    only if the person confirms on a terminal (it spends a whole-graph question)."""
    from urllib.parse import quote as q

    if last and last != ident:
        try:
            api.get(f"/graph/record?node={q(ident, safe='')}&disclosure={q(last, safe='')}")
            print(f"{ident} is not a disclosure; asking about {last}, which it is reached from.", file=sys.stderr)
            return {"kind": "disclosure", "disclosure": last}, f"{ident}, within what {last} connects to"
        except ApiError:
            pass
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        fail(f"{ident} is not one of your disclosures.", f'Ask the whole knowledge graph instead: phaneris ask --graph "..."  ({graph_left(api)})')
    answer = input(f"{ident} is not one of your disclosures. Ask the whole knowledge graph instead ({graph_left(api)})? [y/N] ").strip().lower()
    if answer not in ("y", "yes"):
        fail("nothing was asked.")
    return {"kind": "graph"}, "the whole knowledge graph"


def graph_left(api):
    try:
        g = api.get("/explore/usage").get("graph_quota") or {}
    except ApiError:
        return "whole-graph questions are metered"
    if g.get("unlimited"):
        return "no limit"
    bought = f", {g['credits']} bought" if g.get("credits") else ""
    return f"{g.get('free_left', 0)} free whole-graph question{'s' if g.get('free_left', 0) != 1 else ''} left{bought}"


def strip_cites(text):
    return re.sub(r"\s*\[(?:graph|report):[^\]]+\]", "", text)


def cited(res):
    out = []
    for cite, b in (res.get("entities") or {}).items():
        b = b or {}
        out.append({"cite": cite, "name": b.get("name") or b.get("title") or cite.split(":")[-1], "type": b.get("type") or b.get("kind") or ""})
    return out


def print_answer(res, out, keep_cites):
    s = out.s
    answer = res.get("answer", "")
    print(answer if keep_cites else strip_cites(answer))
    refs = cited(res)
    if refs:
        print()
        print(s.dim("Records cited:"))
        for c in refs[:8]:
            print(f"  {c['name']}" + (s.dim(f"  {c['type']}") if c["type"] else "") + s.dim(f"  {c['cite']}"))
        if len(refs) > 8:
            print(s.dim(f"  and {len(refs) - 8} more"))
    print()
    print(s.dim(quota_line(res.get("quota"))))
    warn = usage_view.notice(res.get("quota") or {"unlimited": True})
    if warn:
        print(s.warn(warn))


@api_errors
def cmd_ask(args, out):
    api = signed_in(args)
    scope, about = ask_scope(api, args)
    if args.interactive:
        return ask_loop(api, scope, about, args, out)
    if not args.question:
        fail("type a question.", 'Example: phaneris ask "Who are the inventors?" --disclosure T-000003')
    res = api.post("/explore", {"question": args.question, "history": [], "scope": scope})
    if out.as_json:
        out.data(res)
    else:
        print_answer(res, out, args.cites)


def ask_loop(api, scope, about, args, out):
    s = out.s
    if out.as_json:
        fail("--json does not go with -i.", "Ask one question at a time with --json.")
    print(s.bold(f"Asking about {about}.") + s.dim(" Empty line or Ctrl-D to stop; the conversation keeps your earlier questions."))
    history = []
    while True:
        try:
            q = input(s.accent("› ") if s.color else "> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not q:
            return
        try:
            res = api.post("/explore", {"question": q, "history": history[-12:], "scope": scope})
        except ApiError as e:
            f = explain(e)
            if e.status in (0, 401) or e.code in ("question_limit", "not_your_disclosure"):
                raise f from None  # nothing more can be asked here: say why and what to do
            print(s.bad(f.message) + (s.dim("  " + f.hint) if f.hint else ""))
            continue
        print()
        print_answer(res, out, args.cites)
        print()
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": res.get("answer", "")}]


@api_errors
def cmd_usage(args, out):
    """Your plan, every limit with what is used and when it opens again, bought questions and the last 30 days."""
    api = signed_in(args)
    u = api.get("/account/usage")
    out.data(u, lambda: print("\n".join(out.s.line(x) for x in usage_view.statement(out.s, u))))


@api_errors
def cmd_buy(args, out):
    api = signed_in(args)
    api.post("/explore/request-pack")
    out.data({"requested": True}, "Requested 100 questions for $5. Online payment opens soon; until then an administrator adds them to your account.")


# ------------------------------------------------------------------ knowledge graph lookups


# ------------------------------------------------------------------ admin: people and their limits


def cmd_admin(args, out):
    """Admins only; the server refuses everyone else. Writes carry the admin's password and code for that request."""
    api = signed_in(args)
    s = out.s
    try:
        _admin(api, args, out, s)
    except admin_view.AdminFail as e:
        raise Fail(e.message, e.hint) from None
    except ApiError as e:
        raise explain(e) from None


def _admin(api, args, out, s):
    a = args.admin_action
    if a == "users":
        filters = [f.strip() for f in (args.filter or "").split(",") if f.strip()]
        d = admin_view.directory(api, args.search, filters, args.sort, args.page)
        return out.data(d, lambda: print(admin_view.directory_text(s, d)))
    if a == "user":
        if args.history:
            h = admin_view.history(api, args.name, args.page)
            lines = [x for e in h["events"] for x in admin_view.event_line(e)]
            more = f"\nMore: phaneris admin user {args.name} --history --page {h['page'] + 1}" if h["more"] else ""
            return out.data(h, "\n".join(lines or ["Nothing recorded."]) + more)
        p = admin_view.person(api, args.name)
        return out.data(p, lambda: print(admin_view.person_text(s, p)))
    if a == "set":
        names = [w for w in args.items if "=" not in w]
        fields = admin_view.parse_assignments([w for w in args.items if "=" in w], args.reset)
        if not names:
            fail("name at least one person.", "phaneris admin set NAME FIELD=VALUE")
        if not fields and not args.preset and args.note is None:
            fail("nothing to change.", "Give FIELD=VALUE, --reset FIELD, --preset NAME or --note TEXT.")
        reauth = admin_view.proof(args.password_stdin)
        if len(names) == 1 and not args.preset:
            r = admin_view.set_policy(api, names[0], fields, args.note, reauth)
            label = admin_view.who(r["person"]["profile"].get("label"), names[0])
            return out.data(r, f"Saved for {label}. It applies from their next request.")
        if args.preset and fields:
            fail("give a preset or FIELD=VALUE for several people, not both.")
        r = admin_view.bulk(api, names, "apply", reauth, fields=fields or None, preset=args.preset)
        return out.data(r, admin_view.bulk_text(r))
    if a == "signout":
        reauth = admin_view.proof(args.password_stdin)
        if args.session:
            if len(args.names) != 1 or ":" not in args.session:
                fail("--session takes one person and KIND:ID.", "See the sign-ins with: phaneris admin user NAME")
            kind, sid = args.session.split(":", 1)
            admin_view.end_sign_in(api, args.names[0], kind, sid, reauth)
            return out.data({"ended": args.session}, "That sign-in has ended.")
        r = admin_view.bulk(api, args.names, "sign_out", reauth)
        return out.data(r, admin_view.bulk_text(r))
    if a == "office":
        fields = admin_view.parse_assignments(args.items, args.reset)
        if fields:
            reauth = admin_view.proof(args.password_stdin)
            admin_view.set_office(api, args.office, fields, reauth)
        o = admin_view.office(api, args.office)
        return out.data(o, lambda: print(("Saved.\n" if fields else "") + admin_view.office_text(s, o)))
    if a == "presets":
        words = list(args.items)
        verb = words.pop(0) if words else "list"
        if verb == "list":
            d = admin_view.presets(api)
            return out.data(d, lambda: print(admin_view.presets_text(s, d)))
        if verb == "apply" and len(words) >= 2:
            r = admin_view.bulk(api, words[1:], "apply", admin_view.proof(args.password_stdin), preset=words[0])
            return out.data(r, admin_view.bulk_text(r))
        if verb == "save" and words:
            fields = admin_view.parse_assignments(words[1:])
            r = admin_view.save_preset(api, words[0], fields, args.description, admin_view.proof(args.password_stdin))
            return out.data(r, f"Saved the {r['name']} preset.")
        if verb == "delete" and len(words) == 1:
            admin_view.delete_preset(api, words[0], admin_view.proof(args.password_stdin))
            return out.data({"deleted": words[0]}, f"Deleted the {words[0]} preset. People it was applied to keep their limits.")
        fail("use: presets [list | apply PRESET NAME... | save PRESET FIELD=VALUE... | delete PRESET]")


# ------------------------------------------------------------------ support tickets


def ticket_errors(fn):
    def run(args, out):
        try:
            fn(args, out)
        except tickets_view.TicketFail as e:
            raise Fail(e.message, e.hint) from None
        except ApiError as e:
            raise explain(e) from None

    return run


def ask_line(label, default=None):
    """One answer typed at the terminal; Enter takes the default."""
    try:
        text = input(f"{label}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        text = ""
    return text or default or ""


def ask_lines(label):
    """Several lines typed at the terminal, ended by an empty line."""
    print(f"{label} (end with an empty line):")
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        if not line.strip():
            break
        lines.append(line)
    return "\n".join(lines).strip()


def _choice(text, allowed, what):
    t = (text or "").strip().lower()
    if t not in allowed:
        fail(f"'{text}' is not a {what}.", "One of: " + ", ".join(allowed))
    return t


@ticket_errors
def cmd_ticket(args, out):
    api = signed_in(args)
    s = out.s
    a = args.ticket_action
    if a == "list":
        status = None if args.all else (args.status or ",".join(tickets_view.OPEN))
        if status:
            status = ",".join(tickets_view.norm_status(x) for x in status.split(",") if x.strip())
        d = tickets_view.listing(api, args.queue, status, args.assignee, args.category, args.priority, args.search, args.sort, args.page)
        where = "phaneris ticket list" + (" --queue" if args.queue else "")
        return out.data(d, lambda: print(tickets_view.list_text(s, d, args.queue, where)))
    if a == "new":
        ask = sys.stdin.isatty() and not out.as_json
        if args.description_stdin:
            args.description = sys.stdin.read().strip()
            ask = False  # standard input is taken; whatever else is missing is not asked for
        title = args.title or (ask_line("Title") if ask else "")
        category = args.category or (ask_line("Category (" + ", ".join(tickets_view.CATEGORIES) + ")", "question") if ask else "")
        priority = args.priority or (ask_line("Priority (" + ", ".join(tickets_view.PRIORITIES) + ")", "normal") if ask else "normal")
        description = args.description or (ask_lines("What happened, and what did you expect") if ask else "")
        if not title or not description or not category:
            missing = ", ".join(n for n, v in (("--title", title), ("--category", category), ("--description", description)) if not v)
            fail(f"a ticket needs {missing}.", 'phaneris ticket new --title "..." --category bug --description "..." (or --description-stdin)')
        category = _choice(category, tickets_view.CATEGORIES, "category")
        priority = _choice(priority, tickets_view.PRIORITIES, "priority")
        r = tickets_view.create(api, title.strip(), description, category, priority, args.disclosure)
        key = r["ticket"]["key"]
        return out.data(r, f"Opened {key}. You will be told when someone replies. See it: phaneris ticket show {key}")
    key = tickets_view.norm_key(args.key)
    if a == "show":
        d = tickets_view.get(api, key)
        return out.data(d, lambda: print(tickets_view.show_text(s, d)))
    if a == "comment":
        text = " ".join(args.text).strip()
        if not text:
            text = sys.stdin.read().strip() if not sys.stdin.isatty() else ask_lines("Your reply")
        if not text:
            fail("the reply is empty.", f'phaneris ticket comment {key} "TEXT" (or the text on standard input)')
        r = tickets_view.comment(api, key, text)
        return out.data(r, f"Replied on {key}. Write @username to bring someone in.")
    if a in ("follow", "unfollow"):
        r = tickets_view.follow(api, key, a == "follow")
        text = f"You follow {key}: you will be told about replies and changes." if r.get("following") else f"You no longer follow {key}."
        return out.data(r, text)
    if a == "status":
        r = tickets_view.set_status(api, key, args.status, args.note)
        return out.data(r, f"{key} is now {tickets_view.status_of(r['ticket'])}.")
    if a == "assign":
        if not args.none and not args.name:
            fail("name the person, or --none.", f"phaneris ticket assign {key} USERNAME")
        r = tickets_view.assign(api, key, None if args.none else args.name)
        who = (r["ticket"].get("assignee") or {}).get("name")
        return out.data(r, f"{key} is assigned to {who}." if who else f"{key} is not assigned to anyone now.")
    if a == "priority":
        r = tickets_view.set_priority(api, key, args.priority)
        return out.data(r, f"{key} is now {r['ticket'].get('priority')} priority.")
    if a == "add":
        r = tickets_view.add_participant(api, key, args.name)
        return out.data(r, f"Added {args.name} to {key}; they are told about it.")


@ticket_errors
def cmd_notifications(args, out):
    api = signed_in(args)
    if args.read_all:
        r = tickets_view.mark_read(api, everything=True)
        return out.data(r, "Marked every notification read.")
    d = tickets_view.notifications(api)
    out.data(d, lambda: print(tickets_view.notifications_text(out.s, d, args.all)))


@ticket_errors
def cmd_support(args, out):
    """Phaneris admins and staff in the admin workspace; read only. The server records each opening."""
    api = signed_in(args)
    s = out.s
    if args.search is not None or not args.username:
        if args.watch is not None:
            fail("--watch goes with one person.", "phaneris support USERNAME --watch")
        d = tickets_view.people(api, args.search or "")
        return out.data(d, lambda: print(tickets_view.people_text(s, d)))
    if args.watch is None:
        d = tickets_view.support(api, args.username)
        return out.data(d, lambda: print(tickets_view.support_text(s, d)))
    if out.as_json:
        fail("--watch does not go with --json.", "Run it again from a script instead: phaneris --json support USERNAME")
    every = max(2, int(args.watch or 5))
    tty = sys.stdout.isatty()
    first = True
    try:
        while True:
            d = tickets_view.support(api, args.username, background=not first)  # refreshes never extend the sign-in
            if tty:
                print("\033[H\033[J", end="")
            print(tickets_view.support_text(s, d))
            print(s.dim(f"Refreshing every {every} seconds. Ctrl-C stops."), flush=True)
            first = False
            time.sleep(every)
    except KeyboardInterrupt:
        print()


def graph_query(api, args, **params):
    """Lookups reach what a disclosure connects to. Admins may leave the disclosure out to read the whole graph."""
    ident = args.disclosure
    if not ident and store.read_config().get("role") != "admin":
        ident = store.read_config().get("last_disclosure")
        if not ident:
            fail("name one of your disclosures.", "Add --disclosure ID (see: phaneris disclosures).")
    if ident:
        params["disclosure"] = resolve_disclosure(api, ident)["id"]
    return "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())


@api_errors
def cmd_graph(args, out):
    api = signed_in(args)
    s = out.s
    if args.action == "search":
        res = api.get("/graph/search?" + graph_query(api, args, q=args.target))
        rows = res.get("records") or []

        def text():
            if not rows:
                print("Nothing matched within reach." + ("" if args.disclosure is None else f" Lookups reach what {args.disclosure} connects to."))
                return
            for r in rows:
                cite = r.get("cite") or ""
                graph = cite.split(":")[1] if cite.count(":") >= 2 else ""
                print(f"  {s.bold(r.get('id', ''))}  {s.dim(r.get('type', ''))}  {r.get('name') or ''}" + (s.dim(f"  in {graph}") if graph else ""))
            print(s.dim(f"\n{res.get('total', len(rows))} found. Open one with: phaneris graph record RECORD"))

        return out.data(res, text)
    if args.action == "record":
        res = api.get("/graph/record?" + graph_query(api, args, node=args.target))

        def text():
            rec = res.get("record") or {}
            print(s.bold(rec.get("name") or args.target) + "  " + s.dim(f"{rec.get('type', '')} in {res.get('graph')}"))
            print(s.rule("Fields"))
            for k, v in (rec.get("fields") or {}).items():
                val = v if isinstance(v, str) else json.dumps(v, default=str)
                print(s.wrap(f"{k}: {val[:300]}", indent="  "))
            if res.get("claim_excerpt"):
                print()
                print(s.rule("Claim excerpt"))
                print(s.wrap(res["claim_excerpt"], indent="  "))
            print(s.dim(f"\nLinks: {rec.get('links_out', 0)} out, {rec.get('links_in', 0)} in. See them with: phaneris graph related {args.target}"))

        return out.data(res, text)
    res = api.get("/graph/related?" + graph_query(api, args, node=args.target))
    rows = res.get("neighbors") or []

    def text():
        if not rows:
            print("No linked records within reach.")
            return
        for n in rows:
            arrow = "→" if n.get("direction") == "out" else "←"
            if not s.color:
                arrow = "->" if n.get("direction") == "out" else "<-"
            print(f"  {s.dim(n.get('relation', ''))} {arrow} {s.bold(n.get('id', ''))}  {s.dim(n.get('type', ''))}  {n.get('name') or ''}")

    out.data(res, text)


# ------------------------------------------------------------------ entry


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return HELP if self.prog == "phaneris" else super().format_help()


def build_parser():
    p = Parser(prog="phaneris", description=__doc__.split("\n\n")[0])
    p.add_argument("--version", action="version", version=f"phaneris {__version__}")
    p.add_argument("--server", help=f"the Phaneris site (default {DEFAULT_SERVER}, or PHANERIS_URL)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--no-color", action="store_true", help="no color or symbols")
    p.add_argument("--theme", choices=("phaneris", "amber"), help="colors: phaneris (default) or amber on black (or PHANERIS_THEME)")
    sub = p.add_subparsers(dest="command", required=True, parser_class=argparse.ArgumentParser)

    s = sub.add_parser("login", help="sign in")
    s.add_argument("--username", help="your username (or PHANERIS_USERNAME)")
    s.add_argument("--office", help="the office to work in (default: your own)")
    s.add_argument("--password-stdin", action="store_true", help="read the password from standard input, for scripts with a secrets manager")
    s.add_argument("--code", help="the 6-digit two-step code (or a recovery code), when two-step sign-in is on")
    s.add_argument("--browser", action="store_true", help="approve the sign-in in the console instead of typing a password")
    s.add_argument("--passkey", action="store_true", help="sign in with a passkey: the browser opens, you use the passkey and approve")
    s.add_argument("--no-browser", action="store_true", help="with --browser: only print the link")
    s.add_argument("--name", help="what to call this computer in your list of sign-ins")
    s.set_defaults(fn=cmd_login)
    sub.add_parser("logout", help="end this sign-in").set_defaults(fn=cmd_logout)
    s = sub.add_parser("whoami", help="who you are signed in as")
    s.add_argument("--banner", action="store_true", help="show the wordmark")
    s.set_defaults(fn=cmd_whoami)
    sub.add_parser("version", help="client and server versions").set_defaults(fn=cmd_version)
    sub.add_parser("doctor", help="check this setup").set_defaults(fn=cmd_doctor)
    s = sub.add_parser("history", help="what you ran in the command bar (used for Tab suggestions)")
    s.add_argument("--clear", action="store_true", help="empty it")
    s.set_defaults(fn=cmd_history)

    s = sub.add_parser("disclosures", help="your office's disclosures")
    s.add_argument("action", nargs="?", choices=("list", "show"), default="list")
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true", help="with show: list every fact not measured")
    s.set_defaults(fn=cmd_disclosures)

    s = sub.add_parser("report", help="a disclosure's report; --pdf saves the designed report PDF")
    s.add_argument("id")
    s.add_argument("--pdf", metavar="FILE")
    s.add_argument("--all", action="store_true", help="list every fact not measured")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("score", help="enter a new disclosure from a JSON file and follow its scoring")
    s.add_argument("file", nargs="?")
    s.add_argument("--no-follow", action="store_true", help="return once it is saved")
    s.add_argument("--example", action="store_true", help="print an example file and stop")
    s.set_defaults(fn=cmd_score)
    sub.add_parser("jobs", help="your scoring jobs").set_defaults(fn=cmd_jobs)
    s = sub.add_parser("push-graph", help="upload a new knowledge graph export (allowed accounts only)")
    s.add_argument("file", nargs="?", help="the GraphML export")
    s.add_argument("--note", help="what changed, kept with the upload (up to 200 characters)")
    s.add_argument("--check", action="store_true", help="read and pack the file here, upload nothing")
    s.add_argument("--test", action="store_true", help="upload and check it on the server and compare with the live graph, without going live")
    s.add_argument("--publish", type=int, metavar="UPLOAD", help="put a tested upload live (no second upload)")
    s.add_argument("--discard", type=int, metavar="UPLOAD", help="drop a tested upload")
    s.add_argument("--status", action="store_true", help="the live graph, today's uploads, the last ten and a waiting test")
    s.set_defaults(fn=cmd_push_graph)

    s = sub.add_parser("ask", help="ask about a disclosure or the whole knowledge graph")
    s.add_argument("question", nargs="?")
    where = s.add_mutually_exclusive_group()
    where.add_argument("--disclosure", metavar="ID", help="one of your disclosures (default: the last one you used)")
    where.add_argument("--graph", action="store_true", help="the whole knowledge graph (metered)")
    s.add_argument("-i", "--interactive", action="store_true", help="a conversation that keeps your earlier questions")
    s.add_argument("--cites", action="store_true", help="keep the record tags in the answer")
    s.set_defaults(fn=cmd_ask)
    sub.add_parser("usage", help="your plan, limits, bought questions and recent use").set_defaults(fn=cmd_usage)
    sub.add_parser("buy", help="request 100 more questions ($5)").set_defaults(fn=cmd_buy)

    s = sub.add_parser("config", help="settings: config auto-update on|off")
    s.add_argument("setting", nargs="?", choices=("auto-update",))
    s.add_argument("value", nargs="?", choices=("on", "off"))
    s.set_defaults(fn=cmd_config)

    s = sub.add_parser("graph", help="look records up in the knowledge graph around your disclosure")
    s.add_argument("action", choices=("search", "record", "related"))
    s.add_argument("target", metavar="TEXT_OR_RECORD")
    s.add_argument("--disclosure", metavar="ID", help="one of your disclosures (default: the last one you used; admins may leave it out)")
    s.set_defaults(fn=cmd_graph)

    s = sub.add_parser("admin", help="admins: people, their limits, sign-ins, office defaults and presets")
    asub = s.add_subparsers(dest="admin_action", required=True)
    u = asub.add_parser("users", help="everyone, with access, address and 30 days of use")
    u.add_argument("--search", default="", help="name, username, office or address")
    u.add_argument("--filter", help="comma-separated: " + ", ".join(admin_view.FILTERS))
    u.add_argument("--sort", choices=("name", "role", "last_active", "disclosures", "questions"), default="name")
    u.add_argument("--page", type=int, default=1)
    u = asub.add_parser("user", help="one person: limits, sign-ins, addresses and activity")
    u.add_argument("name")
    u.add_argument("--history", action="store_true", help="the full history, newest first")
    u.add_argument("--page", type=int, default=1)
    u = asub.add_parser("set", help="limits for one person or many: NAME... FIELD=VALUE...")
    u.add_argument("items", nargs="+", metavar="NAME_OR_FIELD=VALUE")
    u.add_argument("--reset", action="append", metavar="FIELD", help="clear a field so the office or site default applies")
    u.add_argument("--preset", help="apply a preset")
    u.add_argument("--note", help="why, kept with the account for admins")
    u = asub.add_parser("signout", help="end every sign-in of these people, or one with --session")
    u.add_argument("names", nargs="+")
    u.add_argument("--session", metavar="KIND:ID", help="one sign-in, as listed by: phaneris admin user NAME")
    u = asub.add_parser("office", help="an office's defaults, shown or changed")
    u.add_argument("office")
    u.add_argument("items", nargs="*", metavar="FIELD=VALUE")
    u.add_argument("--reset", action="append", metavar="FIELD")
    u = asub.add_parser("presets", help="list, apply, save or delete presets")
    u.add_argument("items", nargs="*")
    u.add_argument("--description", default="")
    for name in ("set", "signout", "office", "presets"):
        asub.choices[name].add_argument(
            "--password-stdin", action="store_true", help="read your password, then your two-step code, from standard input"
        )
    for name in ("users", "user"):
        asub.choices[name].set_defaults(password_stdin=False)
    s.set_defaults(fn=cmd_admin)

    s = sub.add_parser("ticket", help="support tickets: report a problem, follow it, reply")
    tsub = s.add_subparsers(dest="ticket_action", required=True)
    t = tsub.add_parser("list", help="your tickets (open ones unless --all or --status)")
    t.add_argument("--all", action="store_true", help="every status, closed ones too")
    t.add_argument("--status", metavar="S,S", help="comma-separated: open, in_progress, waiting, resolved, closed")
    t.add_argument("--queue", action="store_true", help="every ticket (Phaneris staff and admins in the admin workspace)")
    t.add_argument("--assignee", metavar="me|none|NAME")
    t.add_argument("--category", choices=tickets_view.CATEGORIES)
    t.add_argument("--priority", choices=tickets_view.PRIORITIES)
    t.add_argument("--search", metavar="TEXT", help="words in the title or description")
    t.add_argument("--sort", choices=("updated", "created", "priority"))
    t.add_argument("--page", type=int, default=1)
    t = tsub.add_parser("new", help="report a problem or ask a question")
    t.add_argument("--title")
    t.add_argument("--category", help=", ".join(tickets_view.CATEGORIES))
    t.add_argument("--priority", help=", ".join(tickets_view.PRIORITIES) + " (default normal)")
    t.add_argument("--disclosure", metavar="ID", help="the disclosure it is about")
    d = t.add_mutually_exclusive_group()
    d.add_argument("--description", metavar="TEXT")
    d.add_argument("--description-stdin", action="store_true", help="read the description from standard input")
    t = tsub.add_parser("show", help="one ticket: who is on it and the whole thread")
    t.add_argument("key", metavar="PHX-42")
    t = tsub.add_parser("comment", help="reply on a ticket (@username brings someone in)")
    t.add_argument("key", metavar="PHX-42")
    t.add_argument("text", nargs="*", help="the reply (or on standard input)")
    for name, what in (("follow", "be told about replies and changes"), ("unfollow", "stop being told about it")):
        tsub.add_parser(name, help=what).add_argument("key", metavar="PHX-42")
    t = tsub.add_parser("status", help="move a ticket: open, in_progress, waiting, resolved, closed")
    t.add_argument("key", metavar="PHX-42")
    t.add_argument("status")
    t.add_argument("--note", help="a line saying why, kept in the thread")
    t = tsub.add_parser("assign", help="admins: give the ticket to someone, or --none")
    t.add_argument("key", metavar="PHX-42")
    t.add_argument("name", nargs="?")
    t.add_argument("--none", action="store_true", help="no one")
    t = tsub.add_parser("priority", help="admins: low, normal, high or urgent")
    t.add_argument("key", metavar="PHX-42")
    t.add_argument("priority", choices=tickets_view.PRIORITIES)
    t = tsub.add_parser("add", help="add someone to the ticket")
    t.add_argument("key", metavar="PHX-42")
    t.add_argument("name")
    s.set_defaults(fn=cmd_ticket)

    s = sub.add_parser("notifications", help="replies and changes on your tickets")
    s.add_argument("--all", action="store_true", help="read ones too")
    s.add_argument("--read-all", action="store_true", help="mark every one read")
    s.set_defaults(fn=cmd_notifications)

    s = sub.add_parser("support", help="admins: one person's errors, tickets, disclosures and activity (read only)")
    s.add_argument("username", nargs="?")
    s.add_argument("--search", metavar="TEXT", help="find people by name, username or office")
    s.add_argument("--watch", nargs="?", type=int, const=5, metavar="SECONDS", help="refresh in place every few seconds (default 5)")
    s.set_defaults(fn=cmd_support)
    return p


SUBCOMMANDS = (
    "login",
    "logout",
    "whoami",
    "version",
    "doctor",
    "history",
    "tui",
    "disclosures",
    "report",
    "score",
    "jobs",
    "push-graph",
    "ask",
    "usage",
    "buy",
    "graph",
    "admin",
    "ticket",
    "notifications",
    "support",
    "guide",
    "go",
    "config",
)


def global_options(argv):
    """The options that come before a subject or command, and the words after them."""
    g = argparse.ArgumentParser(add_help=False)
    g.add_argument("--server")
    g.add_argument("--json", action="store_true")
    g.add_argument("--no-color", action="store_true")
    g.add_argument("--theme", choices=("phaneris", "amber"))
    g.add_argument("--disclosure")
    known, rest = g.parse_known_args(argv)
    return known, rest


TUI_HINT = 'pipx inject phaneris-cli textual   (or: pipx install "phaneris-cli[tui] @ git+https://github.com/avis-giri/phaneris_cli")'


def tui_available():
    try:
        import textual  # noqa: F401
    except ImportError:
        return False
    return True


def open_tui(args, out, start):
    """Full-screen mode, when the optional extra (Textual) is installed."""
    if not tui_available():
        Fail_and_exit(out, Fail("full-screen mode needs the optional extra.", TUI_HINT))
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        Fail_and_exit(out, Fail("full-screen mode needs a terminal.", "Run it in a terminal, or use the commands directly (phaneris T-000003 SCR)."))
    try:
        api = signed_in(args)
    except Fail as f:
        Fail_and_exit(out, f)
    from . import tui

    tui.run(api, args, start)


def show_guide(argv):
    """`phaneris guide [TOPIC] [--search WORD]` and `phaneris help TOPIC`: the guide shipped with this version."""
    from . import guide

    args, words = global_options(argv)
    out = Out(args)
    words = words[1:]
    word = None
    if "--search" in words:
        i = words.index("--search")
        word = " ".join(words[i + 1 :]).strip()
        words = words[:i]
        if not word:
            Fail_and_exit(out, Fail("give a word to find.", "phaneris guide --search Inferred"))
    width = min(100, shutil.get_terminal_size((100, 24)).columns - 1)
    if word:
        lines, n = guide.search(word, width)
        if args.json:
            return print(json.dumps({"search": word, "lines": lines, "matches": n}))
        if not n:
            Fail_and_exit(out, Fail(f'"{word}" is not in the guide.', "See the topics: phaneris guide"))
        return guide.page([f'"{word}": {n} place{"s" if n != 1 else ""} in the guide', ""] + lines)
    topic = " ".join(words).strip()
    if not topic:
        if args.json:
            return print(json.dumps(guide.as_data()))
        return guide.page(guide.contents(width))
    slug = guide.find(topic)
    if not slug:
        Fail_and_exit(out, Fail(f'no topic "{topic}" in the guide.', "See the topics: phaneris guide, or find a word: phaneris guide --search WORD"))
    if args.json:
        return print(json.dumps(next(x for x in guide.as_data()["topics"] if x["id"] == slug)))
    guide.page(guide.render(slug, width) + [f"Topics: phaneris guide. On the website: {guide.DOCS}"])


def welcome_then_open(args, out, forced=False):
    """The welcome, then what the person chooses: Enter opens the window (or says how to add it), b the line-mode bar,
    n turns the welcome off and opens the window, q leaves, and anything else runs as a command."""
    import shlex

    from . import term, welcome

    s = out.s
    try:
        api = signed_in(args)
    except Fail:
        for line in welcome.signed_out_lines(s, server_of(args)):
            print(s.line(line))
        return
    f = welcome.facts(api)
    if f.get("error") is not None:
        e = f["error"]
        if e.status == 401:  # the sign-in ended (idle, revoked or expired): the signed-out welcome, with why
            for line in welcome.signed_out_lines(s, server_of(args)):
                print(s.line(line))
            print(s.line(s.dim("  " + e.message)))
            return
        Fail_and_exit(out, explain(e))
    window = tui_available()
    for line in welcome.lines(s, f, window):
        print(s.line(line))
    if not (sys.stdin.isatty() and sys.stdout.isatty()) and not forced:
        return
    try:
        choice = input(s.accent("› ") if s.color else "> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if choice.lower() == "q":
        return
    if choice.lower() == "n":
        welcome.turn_off()
        print(s.line(s.dim("The welcome is off. Show it again any time: phaneris welcome (phaneris welcome --on turns it back on).")))
        choice = ""
    if choice and choice.lower() != "b":  # typed a command straight away
        return run_functions(["--server", server_of(args), *shlex.split(choice)])
    if choice == "" and window:
        return open_tui(args, out, None)
    if choice == "":
        print(s.line("The window needs one extra, added once:  " + s.accent("pipx inject phaneris-cli textual")))
        print(s.line(s.dim('(or: pipx install "phaneris-cli[tui] @ git+https://github.com/avis-giri/phaneris_cli"). For now, the line-mode bar:')))
    ctx = term.Ctx(api, out, args)
    return term.command_bar(ctx)


def run_functions(argv):
    """`phaneris <SUBJECT> <CODE>`, `phaneris go "<SUBJECT> <CODE>"`, or the command bar with no words."""
    import shlex

    from . import term

    args, words = global_options(argv)
    out = Out(args)
    if words and words[0] == "go":
        words = shlex.split(" ".join(words[1:]))
    if words and words[0] == "tui":
        return open_tui(args, out, " ".join(words[1:]) or None)
    if words and words[0] in ("watch", "feed"):
        hint = "Score history stays: phaneris T-000003 HIST. See: phaneris guide"
        Fail_and_exit(out, Fail(f"phaneris {words[0]} was removed in 0.7.0, with the what-changed feed.", hint))
    if words and words[0] == "welcome":  # on demand, even when turned off; --on turns it back on
        if "--on" in words:
            remember(welcome=True)
            print("The welcome is on: phaneris with no words shows it first.")
            return
        return welcome_then_open(args, out, forced=True)
    if not words:
        if sys.stdin.isatty() and sys.stdout.isatty() and not args.json:
            from . import welcome

            if welcome.wanted(args):
                return welcome_then_open(args, out)
            if tui_available():
                return open_tui(args, out, None)
            try:
                ctx = term.Ctx(signed_in(args), out, args)
            except Fail as f:
                Fail_and_exit(out, f)
            ctx.p(ctx.s.dim("The Phaneris window needs one extra: pipx inject phaneris-cli textual   (this is the line-mode bar)"))
            return term.command_bar(ctx)
        print(HELP)
        return
    try:
        ctx = term.Ctx(signed_in(args), out, args)
        term.run(ctx, words)
    except Fail as f:
        Fail_and_exit(out, f)
    except ApiError as e:
        Fail_and_exit(out, explain(e))
    except KeyboardInterrupt:
        Fail_and_exit(out, Fail("stopped.", code=130))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    known, words = global_options(argv)
    if not (words and words[0] in ("guide", "help", "version", "config", "--version", "-h", "--help")):
        from . import update

        update.check(argv, server_of(known), as_json=known.json)  # at most once a day; may re-run this command updated
    if words and (words[0] == "guide" or (words[0] == "help" and len(words) > 1)):
        return show_guide(argv)
    if not words or (words[0] not in SUBCOMMANDS and not words[0].startswith("-")) or words[0] in ("go", "tui", "watch", "feed", "welcome"):
        return run_functions(argv)
    if words and words[0] == "ticket" and (len(words) == 1 or (words[1].startswith("-") and words[1] not in ("-h", "--help"))):
        at = argv.index("ticket") + 1  # `phaneris ticket [--options]` is `phaneris ticket list [--options]`
        argv = argv[:at] + ["list"] + argv[at:]
    args = build_parser().parse_args(argv)
    out = Out(args)
    if args.command == "score":
        if args.example:
            print(json.dumps(EXAMPLE, indent=2))
            return
        if not args.file:
            Fail_and_exit(out, Fail("give a JSON file.", "phaneris score disclosure.json (start from: phaneris score --example)"))
    if args.command == "login" and (args.no_browser or args.passkey) and not args.browser:
        args.browser = True
    try:
        args.fn(args, out)
    except Fail as f:
        Fail_and_exit(out, f)
    except KeyboardInterrupt:
        Fail_and_exit(out, Fail("stopped.", code=130))


def Fail_and_exit(out, f, exit=True):  # noqa: N802
    s = Style(color=False if out.no_color else None, stream=sys.stderr)
    if out.as_json:
        print(json.dumps({"error": f.message, **({"next": f.hint} if f.hint else {})}), file=sys.stderr)
    else:
        print(f"{s.bad('error:')} {f.message}", file=sys.stderr)
        if f.hint:
            print(f"{s.dim('next:')} {f.hint}", file=sys.stderr)
    if exit:
        sys.exit(f.code)


if __name__ == "__main__":
    main()
