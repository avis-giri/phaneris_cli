"""Subjects and function codes: `phaneris <SUBJECT> <CODE>`, `phaneris go "<SUBJECT> <CODE>"`, and the command bar.

A subject is one of your disclosures (by id, name or patent number), a patent number ("US 9415020" or 9415020), a
person or owner name in quotes, a patent class (A61K), or a record id from another screen (inventor:5718883-2). Codes
are case-insensitive. Every screen reads the same server routes as the console, under the same bounds and limits;
nothing here widens what an account can see.
"""

import json
import re
import shlex
import sys
import textwrap

from . import draw
from .api import ApiError
from .main import Fail
from .style import pct, visible_len

CODES = {
    "DES": ("What it is: the record brief", ("disclosure", "record")),
    "SCR": ("Scores: deal chance and range, percentile, deal stages, nine metrics Real or Inferred", ("disclosure",)),
    "WHY": ("What moves the score: the fitted model's terms, and the facts not found", ("disclosure",)),
    "CMP": ("Comparables: the closest earlier records and how far they got, and look-alike patents", ("disclosure",)),
    "GRF": ("The records linked to it, by kind", ("disclosure", "record")),
    "OWN": ("Ownership and timeline: filings, grant, assignments, licences, trials, papers; later items as hindsight", ("disclosure", "record")),
    "CLS": ("Patent class trends: filings by year, share in force, owners", ("disclosure", "record", "class")),
    "HIST": ("Score history: each version's deal chance and recommendation, what moved and why", ("disclosure",)),
    "REL": ("Related knowledge graph: the records within its reach, grouped by kind", ("disclosure",)),
    "GRAPH": ("The knowledge graph as nodes and edges around it (in the window: pan, zoom, select, expand)", ("disclosure", "record")),
    "ASK": ("Ask about it (a conversation)", ("disclosure", "record", "none")),
    "PORT": ("My office's board, ranked by deal chance", ("none",)),
    "USAGE": ("My plan and limits: questions left, bought questions, when they open again", ("none",)),
    "USERS": ("Admins: everyone's access, address and 30 days of use; NAME USERS for one person", ("none", "person")),
    "TICKETS": ("My support tickets; PHX-42 TICKETS for one ticket and its thread", ("none", "ticket")),
    "HELP": ("What applies here", ("disclosure", "record", "none")),
}
CPC_RX = re.compile(r"^[A-HY]\d{2}[A-Z](\s?\d{1,4}/\d{1,6})?$", re.I)
PATENT_RX = re.compile(r"^(?:US)?\s*([\d,]{6,13})$", re.I)
TICKET_RX = re.compile(r"^PHX-\d+$", re.I)
RECORD_RX = re.compile(r"^(?:(?:author|inventor|pat|cpc|assignee|institution|domain|trial|grant|pub|topic|cohort):\S|T-\d)", re.I)
STAGE_LABEL = {"out": "Going out", "licensed": "Licensed", "spinout": "Spin-out", "maintained": "Maintained", "inactive": "Inactive"}


REMOVED_CODES = ("NEWS", "WATCH")  # the what-changed feed and its watchlists, removed in 0.7.0


def question_of(line):
    """(question, scope) when a bar line is a question, else None. A question ends with "?", or starts with "ask " or
    "/ask "; "/kg QUESTION" and "ask --graph QUESTION" ask the whole knowledge graph (scope "graph"); otherwise the scope
    is decided by what is open (None). "?" alone and "? TOPIC" are help, not questions."""
    s = line.strip()
    low = s.lower()
    if low.startswith("/kg "):
        return s[4:].strip(), "graph"
    for prefix in ("/ask ", "ask "):
        if low.startswith(prefix):
            q = s[len(prefix) :].strip()
            if q.lower().startswith("--graph "):
                return q[8:].strip(), "graph"
            return (q, None) if q else None
    if s.endswith("?") and not s.startswith("?") and len(s) > 2:
        return s, None
    return None


def allowance(q, graph=False):
    """One allowance in a few words: "4 of 5 whole graph", "8 of 10 free about disclosures"."""
    if not q:
        return ""
    if q.get("unlimited"):
        return "no limit"
    return f"{q.get('free_left', 0)} of {q.get('limit', 0)} " + ("whole graph" if graph else "free about disclosures")


def allowances_line(usage):
    """The status line's questions: "Questions: 8 of 10 free about disclosures, 4 of 5 whole graph, 0 bought"."""
    q, g = (usage or {}).get("quota") or {}, (usage or {}).get("graph_quota") or {}
    if q.get("unlimited"):
        return "Questions: no limit"
    return f"Questions: {allowance(q)}, {allowance(g, graph=True)}, {q.get('credits', 0)} bought"


def ask_offer(ctx, name):
    """The first suggestion for a name out of reach (non-admins): ask the whole knowledge graph about it. Never sent
    without the person choosing it."""
    try:
        g = ctx.api.get("/explore/usage").get("graph_quota") or {}
    except ApiError:
        g = {}
    left = g.get("free_left", 0)
    bought = f", {g['credits']} bought" if g.get("credits") else ""
    label = f"Ask the whole knowledge graph about '{name}' ({left} free whole-graph question{'s' if left != 1 else ''} left{bought})"
    return {"id": f"Who or what is {name}?", "name": label, "kind": "ask"}


def arg(ident):
    """A subject as the bar and the command line take it: quoted when it has a space (author:ETHAN STANCLIFFE)."""
    ident = str(ident)
    return f'"{ident}"' if " " in ident else ident


def is_record_id(text):
    """Text that names a record by its id, spaces and all (author:ETHAN STANCLIFFE, pat:8916381, T-020387)."""
    return bool(RECORD_RX.match(text.strip()))


class Ctx:
    """What one run of commands shares: the signed-in API, output, options, and what was looked at (in memory only)."""

    def __init__(self, api, out, args, sink=None, style=None):
        self.api, self.out, self.args = api, out, args
        self.s = style or out.s
        self.sink = sink  # full-screen mode collects a screen's lines instead of printing them
        self._console = None
        self.recent = []
        cfg = __import__("phaneris_cli.store", fromlist=["read_config"]).read_config()
        self.role = cfg.get("role")
        self.context = cfg.get("last_disclosure")

    def console(self):
        if self._console is None:
            self._console = self.api.get("/console")
        return self._console

    def p(self, text=""):
        """One screen line; a line wider than the terminal is wrapped (as plain text) instead of running past it."""
        if visible_len(text) > self.s.width:
            plain = re.sub(r"\033\[[0-9;?]*[A-Za-z]", "", text)
            indent = " " * (len(plain) - len(plain.lstrip(" ")))
            for part in textwrap.wrap(plain.strip(), width=self.s.width, initial_indent=indent, subsequent_indent=indent + "  ") or [""]:
                self._emit(self.s.line(part))
            return
        self._emit(self.s.line(text))

    def _emit(self, line):
        if self.sink is not None:
            self.sink.append(line)
        else:
            print(line)


# ------------------------------------------------------------------ grammar and subjects


def parse(tokens):
    """(subject text, code, options) from the words after `phaneris`."""
    opts, words = {}, []
    it = iter(tokens)
    for t in it:
        if t.startswith("--"):
            key = t[2:]
            if key in ("sort", "disclosure", "depth", "limit", "rows", "group", "offset"):
                opts[key] = next(it, "")
            else:
                opts[key] = True
        else:
            words.append(t)
    code = None
    if words and words[-1].upper() not in CODES and " " in words[-1].strip():
        head, _, tail = words[-1].strip().rpartition(" ")
        if tail.upper() in CODES:  # the whole "SUBJECT CODE" given as one quoted word
            words[-1:] = [head, tail]
    if words and words[-1].upper() in CODES:
        code = words.pop().upper()
    subject = " ".join(words).strip().strip("\"'")
    if not code:
        code = "DES" if subject else "HELP"
        opts["_default_code"] = True
    return subject, code, opts


def resolve(ctx, text):
    """The subject a text names: one of your disclosures, or a knowledge graph record within reach."""
    from .main import disclosure_rows, find_row, remember

    if not text:
        return {"kind": "none"}
    row = find_row(ctx.console(), text)
    if not row and re.match(r"^(US)?[\d ,]+$", text.strip(), re.I):
        number = re.sub(r"\D", "", text)
        row = next((r for r in disclosure_rows(ctx.console()) if str(r["patent"]) == number), None)
        if not row and PATENT_RX.match(number):
            return _record(ctx, f"pat:{number}", text)
    if row:
        remember(last_disclosure=row["id"])
        ctx.context = row["id"]
        subject = {"kind": "disclosure", "id": row["id"], "name": row["name"], "row": row}
        _recent(ctx, row["name"])
        _recent(ctx, row["id"])
        return subject
    if is_record_id(text) or (":" in text and " " not in text):
        return _record(ctx, text.strip(), text.strip())
    if ctx.role != "admin" and not _around(ctx):
        return did_you_mean(
            ctx, text, ("records are looked up around one of your disclosures.", "Open one first, for example: phaneris T-000003 DES")
        )
    hits = _search(ctx, text)
    exact = [h for h in hits if (h.get("name") or "").lower() == text.lower() or h.get("id", "").lower() == text.lower()]
    pool = exact or hits
    if not pool:
        return did_you_mean(ctx, text)
    if len(pool) == 1:
        h = pool[0]
    else:
        h = _pick(ctx, pool, text)
    _recent(ctx, h["id"])
    return {"kind": "record", "node": h["id"], "name": h.get("name") or h["id"], "type": h.get("type", "")}


def _recent(ctx, subject):
    subject = arg(subject)  # Tab offers it the way the bar takes it
    if subject in ctx.recent:
        ctx.recent.remove(subject)
    ctx.recent.insert(0, subject)
    del ctx.recent[20:]


def _context_query(ctx, **params):
    from .main import fail

    if ctx.args and getattr(ctx.args, "disclosure", None):
        ctx.context = ctx.args.disclosure
    if ctx.role != "admin":
        if not ctx.context:
            fail("records are looked up around one of your disclosures.", "Open one first, for example: phaneris T-000003 DES")
        params["disclosure"] = ctx.context
    elif ctx.context and params.pop("_bounded", False):
        params["disclosure"] = ctx.context
    from urllib.parse import quote

    return "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items() if not k.startswith("_"))


def _search(ctx, text):
    if CPC_RX.match(text):
        text = text.upper()
    return ctx.api.get("/graph/search?" + _context_query(ctx, q=text)).get("records") or []


def _record(ctx, node, label):

    try:
        rec = ctx.api.get("/graph/record?" + _context_query(ctx, node=node))
    except ApiError as e:
        if e.code == "out_of_reach" or e.status == 404:
            if ctx.role != "admin":
                around = ctx.context or "your disclosure"
                return did_you_mean(
                    ctx,
                    label,
                    (
                        f"{label} is not within reach around {around}. The whole knowledge graph may hold more about it;"
                        " asking there uses 1 whole-graph question.",
                        "",  # the whole-graph question is offered first, so the hint only repeats how to ask it
                    ),
                )
            return did_you_mean(ctx, label, (f"{label} is not in the knowledge graph.", "Check the name or the id"))
        raise
    r = rec.get("record") or {}
    _recent(ctx, node)
    return {"kind": "record", "node": node, "name": r.get("name") or node, "type": r.get("type", ""), "data": rec}


class Choose(Fail):
    """A subject that needs choosing where nothing can ask (a full-screen pane, a script): fails like any error on the
    command line, and carries (label, line) choices a pane shows as rows to open."""

    def __init__(self, message, hint, choices):
        super().__init__(message, hint)
        self.choices = choices


def _line(ctx, ident, code):
    """The bar line that opens a record with a code, around the disclosure in use."""
    around = f" --disclosure {arg(ctx.context)}" if ctx.context and ctx.role != "admin" and not str(ident).startswith("T-") else ""
    return f"{arg(ident)} {code}{around}"


def _around(ctx):
    if ctx.args and getattr(ctx.args, "disclosure", None):
        ctx.context = ctx.args.disclosure
    return ctx.context


def suggestions(ctx, text):
    """Close matches the server finds among what this person may see (one lookup); none if it cannot answer."""
    query = f"q={_quote(text)}" + (f"&disclosure={_quote(_around(ctx))}" if _around(ctx) else "")
    try:
        return ctx.api.get("/graph/suggest?" + query).get("suggestions") or []
    except ApiError:
        return []


def _interactive(ctx):
    return not ctx.out.as_json and getattr(ctx, "interactive", True) and sys.stdin.isatty() and sys.stdout.isatty()


def _offer(ctx, text, found, what="match", example=None, reason=None):
    """Show numbered close matches. On a terminal, return the one picked (Enter cancels); otherwise list them and stop
    with an error."""
    from .main import fail

    lines = [f"{i}. {x['name']}" + ("" if x["kind"] in ("code", "ask") else f" ({x['kind']}) {x['id']}") for i, x in enumerate(found, 1)]
    head = f"{reason[0].rstrip('.')}. Instead:" if reason else f"No exact {what} for '{text}'. Did you mean:"
    if not _interactive(ctx):
        if ctx.out.as_json:
            ctx.out.data({"error": f"No exact {what} for '{text}'.", "suggestions": found})
        code = ctx.opts.get("_code") or "DES"
        first = next((x for x in found if x["kind"] != "ask"), None)
        hint = None
        if example is None and found[0]["kind"] == "ask":
            ask = f'Ask the whole knowledge graph: phaneris ask --graph "{found[0]["id"]}"'
            hint = f"{reason[1].rstrip('.')}. Or: {ask}" if reason and reason[1] else ask
            if first:
                hint += f". Or open a match: phaneris {arg(first['id'])} {code}"
        hint = hint or "Run it with " + (example or f"the id, for example: phaneris {arg(found[0]['id'])} {code}")
        if what == "code":
            subject = ctx.opts.get("_subject", "")
            choices = [(x["name"], f"{subject} {x['id']}".strip()) for x in found]
        else:
            choices = [(x["name"], f":askkg {x['id']}") if x["kind"] == "ask" else (f"{x['name']}  {x['kind']}  {x['id']}", _line(ctx, x["id"], code))
                       for x in found]  # fmt: skip
        raise Choose(head + " " + "  ".join(lines), hint, choices)
    ctx.p(ctx.s.bold(head))
    for line in lines:
        ctx.p("  " + line)
    try:
        pick = input("Number (Enter cancels): ").strip()
    except EOFError:  # Ctrl-D, or the input ended
        pick = ""
    if not pick:
        fail("cancelled.")
    if not (pick.isdigit() and 1 <= int(pick) <= len(found)):
        fail("no such number.")
    return found[int(pick) - 1]


def did_you_mean(ctx, text, otherwise=None):
    """The subject meant by a name that matched nothing: close matches to pick from, or, if there are none, the plain
    error (suggesting a question only then)."""
    from .main import fail

    found = [x for x in suggestions(ctx, text) if x["kind"] != "code"]
    where = f" around {ctx.context}" if ctx.context and ctx.role != "admin" else ""
    message, hint = otherwise or (f'nothing named "{text}" within reach{where}.', 'Try part of the name, or ask: phaneris ask "..."')
    first_word = message.split(" ", 1)[0]
    reason = None if found else (message if ":" in first_word or "-" in first_word else message[0].upper() + message[1:], hint)
    if ctx.role != "admin":  # never a dead end: asking the whole graph comes first, sent only if chosen
        found = [ask_offer(ctx, text), *found]
    if not found:
        fail(message, hint)
    x = _offer(ctx, text, found, reason=reason)
    if x["kind"] == "ask":
        from .main import print_answer

        res = ctx.api.post("/explore", {"question": x["id"], "history": [], "scope": {"kind": "graph"}})
        if ctx.out.as_json:
            ctx.out.data(res)
        else:
            print_answer(res, ctx.out, False)
        return {"kind": "asked"}
    if x["kind"] == "disclosure":
        return resolve(ctx, x["id"])
    _recent(ctx, x["id"])
    if x["kind"] == "class" and ctx.opts.get("_code") == "CLS":
        return {"kind": "class", "code": x["name"], "name": x["name"]}
    return _record(ctx, x["id"], x["name"])


def close_codes(word):
    """Function codes a mistyped one may have meant (SRC: SCR)."""
    import difflib

    w = word.upper()
    swapped = [c for c in CODES if len(c) == len(w) and sorted(c) == sorted(w)]
    return list(dict.fromkeys(swapped + difflib.get_close_matches(w, list(CODES), 3, 0.6)))


def _pick(ctx, hits, text):
    from .main import fail

    hits = hits[:12]
    if ctx.out.as_json or not sys.stdin.isatty() or not getattr(ctx, "interactive", True):
        names = "; ".join(f"{h['id']} ({h.get('name') or ''})" for h in hits[:6])
        code = ctx.opts.get("_code") or "DES"
        raise Choose(f'"{text}" matches {len(hits)} records: {names}.', f"Use the record id, for example: phaneris {arg(hits[0]['id'])} {code}",
                     [(f"{h.get('name') or h['id']}  {h.get('type', '')}  {h['id']}", _line(ctx, h["id"], code)) for h in hits])  # fmt: skip
    ctx.p(ctx.s.bold(f'"{text}" matches {len(hits)} records:'))
    for i, h in enumerate(hits, 1):
        ctx.p(f"  {i:>2}. {h.get('name') or h['id']}  {ctx.s.dim(h.get('type', ''))}  {ctx.s.dim(h['id'])}")
        if also_seen(h):  # the same person or record found again elsewhere, folded into this one by the server
            ctx.p(ctx.s.dim(f"      also seen {also_seen(h)}"))
    try:
        pick = input("Number: ").strip()
    except EOFError:
        pick = ""
    if not (pick.isdigit() and 1 <= int(pick) <= len(hits)):
        fail("nothing chosen.")
    return hits[int(pick) - 1]


def also_seen(h):
    """'as an author (author:EVAN GORDON), in the demo graph': where else a merged search record was seen."""
    parts = []
    for x in h.get("also_seen") or []:
        why = str(x.get("why") or "")
        if why.startswith("the same record in the "):
            parts.append(why.replace("the same record ", ""))
        else:
            parts.append(re.sub(r"^the same (name|organization), ", "", why) + f" ({x.get('id')})")
    return ", ".join(parts)


def not_a_disclosure_here(ctx, ident, code):
    """A disclosure code (SCR, WHY, CMP, HIST) on an id that is not one of this office's disclosures: say why in plain
    words. It may have been deleted in this office, or it may be a record in the knowledge graph never scored here;
    either way, name the disclosures that work. The same words as the browser terminal."""
    from .main import disclosure_rows, fail

    data = ctx.api.get("/console")
    rows = disclosure_rows(data)
    office = "the office you are signed in to"
    instead = f"Disclosures you can open here: {', '.join(r['id'] for r in rows[:4])}. " if rows else ""
    idea = next((i for i in ((data.get("run") or {}).get("ideas") or {}).values() if str(i.get("id", "")).lower() == str(ident).lower()), None)
    if idea and (data.get("states") or {}).get(idea["id"]) == "deleted":
        restore = "Restore it on Disclosures, Deleted tab, in the console." if ctx.role == "admin" else "An administrator can restore it."
        fail(f"{idea['id']} was deleted from {office}, so it has no scores here.",
             f"{instead}{restore} The knowledge graph record is still there: phaneris {idea['id']} DES")  # fmt: skip
    fail(f"{ident} is a record in the knowledge graph, not a scored disclosure in {office}, so it has no {code}.",
         f"{instead}For the record itself: phaneris {arg(ident)} DES or phaneris {arg(ident)} GRAPH")  # fmt: skip


# ------------------------------------------------------------------ running a code


def run(ctx, tokens):
    from .main import fail

    subject_text, code, opts = parse(tokens)
    ctx.opts = opts
    words = subject_text.split()
    if words and words[-1].upper() in REMOVED_CODES:
        hint = "See what applies: phaneris HELP. Score history stays: phaneris T-000003 HIST"
        fail(f"{words[-1].upper()} was removed in 0.7.0, with the what-changed feed.", hint)
    if opts.get("_default_code") and len(words) > 1 and re.fullmatch(r"[A-Z]{2,5}", words[-1]) and words[-1] not in CODES:
        near = close_codes(words[-1])
        if near:  # "T-000003 SRC": a mistyped code, not part of the name
            found = [{"id": c, "name": f"{c} ({CODES[c][0].split(':')[0].lower()})", "kind": "code"} for c in near]
            opts["_subject"] = " ".join(words[:-1])
            example = f"the code, for example: phaneris {' '.join(words[:-1])} {near[0]}"
            code = _offer(ctx, words[-1], found, "code", example)["id"]
            subject_text = " ".join(words[:-1])
    opts["_code"] = code
    if opts.get("disclosure"):
        ctx.context = opts["disclosure"]
    if opts.get("_default_code") and TICKET_RX.match(subject_text or ""):  # PHX-42 alone opens the ticket
        code = opts["_code"] = "TICKETS"
    if code == "TICKETS":  # the subject is a ticket key, not a disclosure or record
        return SCREENS[code](ctx, {"kind": "ticket", "id": subject_text} if subject_text else {"kind": "none"})
    if code == "USERS":  # admins only: the subject is a username, not a disclosure or record
        if ctx.role and ctx.role != "admin":
            fail("USERS is for administrators.", "Ask an administrator for what you need.")
        return SCREENS[code](ctx, {"kind": "person", "id": subject_text} if subject_text else {"kind": "none"})
    if code in ("PORT", "USAGE") and subject_text:
        fail(f"{code} is for your whole office; leave out the subject.", f"phaneris {code}")
    if code == "PORT" and ctx.console().get("graph_only"):
        fail("PORT ranks the scoring run's disclosures by deal chance; for now this office lists only reports built from the knowledge graph.",
             "See them with their scores: phaneris disclosures")  # fmt: skip
    if code == "CLS" and CPC_RX.match(subject_text or ""):
        subject = {"kind": "class", "code": subject_text.upper(), "name": subject_text.upper()}
    else:
        subject = resolve(ctx, subject_text) if code not in ("PORT", "USAGE") else {"kind": "none"}
    if subject["kind"] == "asked":  # the person chose to ask the whole knowledge graph instead; the answer is shown
        return
    if subject["kind"] == "disclosure" and subject["row"].get("graph") and code not in GRAPH_CODES:
        did = subject["id"]
        fail(f"{code} is not ready yet for reports built from the knowledge graph; {did}'s scores are under SCR.",
             f"Here: phaneris {did} SCR, DES, GRF, GRAPH or ASK. Its full report: {ctx.api.server}/console/disclosures/{did}")  # fmt: skip
    allowed = CODES[code][1]
    looks_disclosure = re.match(r"^T-\d", str(subject.get("node") or "")) or subject.get("type") == "asset"
    if subject["kind"] == "record" and looks_disclosure and "disclosure" in allowed and "record" not in allowed:
        not_a_disclosure_here(ctx, subject.get("node") or subject_text, code)
    if subject["kind"] not in allowed:
        what = {"disclosure": "a disclosure", "record": "a knowledge graph record", "class": "a patent class", "none": "no subject"}[subject["kind"]]
        fail(f"{code} does not apply to {what}.", f"See what does: phaneris {subject_text + ' ' if subject_text else ''}HELP")
    SCREENS[code](ctx, subject)


def heading(ctx, subject, code, extra=""):
    s = ctx.s
    name = subject.get("name") or ""
    ident = subject.get("id") or subject.get("node") or ""
    left = f"{s.accent(code)}  {s.bold(name)}  {s.dim(ident)}"
    if extra:
        left += "  " + s.dim(extra)
    ctx.p(left)
    ctx.p(s.rule())


# ------------------------------------------------------------------ screens


def screen_help(ctx, subject):
    s = ctx.s
    kind = subject["kind"]
    if ctx.out.as_json:
        return ctx.out.data({"subject": subject.get("id") or subject.get("node"), "codes": {c: d for c, (d, k) in CODES.items() if kind in k}})
    title = "Functions" if kind == "none" else f"Functions for {subject.get('name')}"
    ctx.p(s.bold(title))
    ctx.p(s.rule())
    applies = {
        "disclosure": "a disclosure",
        "record": "a record",
        "class": "a patent class",
        "none": "no subject",
        "person": "a username (admins)",
        "ticket": "a ticket key",
    }
    for c, (d, kinds) in CODES.items():
        if kind in kinds or kind == "none":
            code = s.accent(c.ljust(5)) if s.color else c.ljust(5)
            where = "" if kind != "none" else s.dim("   for " + ", ".join(applies[k] for k in kinds))
            ctx.p(f"  {code} {d}{where}")
    ctx.p()
    if kind == "none":
        ctx.p(s.dim('Give a subject first:  phaneris T-000003 SCR   phaneris "Carl H. June" GRF   phaneris US 8916381 DES   phaneris PORT'))
        ctx.p(s.dim('Or: phaneris go "T-000003 WHY". With no words on a terminal, phaneris opens the command bar.'))
        ctx.p(s.dim("The full guide, with what every screen shows: phaneris guide"))
    else:
        ident = subject.get("id") or subject.get("node")
        ctx.p(s.dim(f"For example: phaneris {ident} {'SCR' if kind == 'disclosure' else 'GRF'}"))


def screen_des(ctx, subject):
    s = ctx.s
    if subject["kind"] == "disclosure" and subject["row"].get("graph"):
        from .main import graph_brief

        if ctx.out.as_json:
            return ctx.out.data(subject["row"])
        heading(ctx, subject, "DES", f"disclosed {subject['row']['as_of']}")
        for line in graph_brief(s, subject["row"], ctx.api.server):
            ctx.p(line)
        ctx.p(s.dim(f"Next: {subject['id']} SCR · GRF · GRAPH · ASK" if s.color else f"Next: {subject['id']} SCR, GRF, GRAPH, ASK"))
        return
    if subject["kind"] == "disclosure":
        summary = _summary(ctx, subject)
        if ctx.out.as_json:
            return ctx.out.data(summary)
        heading(ctx, subject, "DES", summary.get("scored") and f"scored {summary['scored']}")
        if summary.get("title"):
            for line in s.wrap(summary["title"]).splitlines():
                ctx.p(line)
        facts = [("Institution", summary.get("institution")), ("Patent", summary.get("patent") or "none recorded"), ("As of", summary.get("as_of")),
                 ("Deal chance", pct(summary["deal_chance"].get("real_data"))), ("Recommendation", summary.get("recommendation")),
                 ("Facts measured", f"{summary['facts']['measured']} of {summary['facts']['total']}")]  # fmt: skip
        for k, v in facts:
            ctx.p(f"  {s.dim(k.ljust(16))}{v or ''}")
        ctx.p()
        ctx.p(s.dim(f"Next: {subject['id']} SCR · WHY · CMP · GRF · ASK" if s.color else f"Next: {subject['id']} SCR, WHY, CMP, GRF, ASK"))
        return
    rec = subject.get("data") or ctx.api.get("/graph/record?" + _context_query(ctx, node=subject["node"]))
    if ctx.out.as_json:
        return ctx.out.data(rec)
    r = rec.get("record") or {}
    heading(ctx, subject, "DES", f"{r.get('type', '')} in {rec.get('graph', '')}")
    shown = 0
    for k, v in (r.get("fields") or {}).items():
        if k in ("type", "label") or shown >= 16:
            continue
        val = _value(v)
        if val is None:
            continue
        ctx.p(_fit(s, f"  {s.dim(k.replace('_', ' ')[:22].ljust(22))} {val}"))
        shown += 1
    if rec.get("claim_excerpt"):
        ctx.p()
        ctx.p(s.dim("First claim (excerpt):"))
        for line in s.wrap(rec["claim_excerpt"], indent="  ").splitlines():
            ctx.p(line)
    ctx.p()
    ctx.p(s.dim(f"Links: {r.get('links_out', 0)} out, {r.get('links_in', 0)} in.  Next: {subject['node']} GRF"))


def _item(i):
    """One item of a list field: a linked record as "#1 T-019328 (0.86)" (rank, id or name, score)."""
    if not isinstance(i, dict):
        return str(i)
    who = next(
        (i[k] for k in ("name", "title", "entity_name", "assignee", "label", "id", "patent_number", "nct_id") if i.get(k) not in (None, "")), None
    )
    if who is None:
        return json.dumps(i, default=str)[:80]
    rank = f"#{i['rank']} " if i.get("rank") is not None else ""
    score = f" ({round(i['axis_value'], 2):g})" if isinstance(i.get("axis_value"), (int, float)) else ""
    return f"{rank}{who}{score}"


def _value(v):
    """A graph field as text: {value, status} records show their value, or say they are not available."""
    if isinstance(v, dict) and "status" in v:
        if v.get("value") in (None, "", [], {}):
            return "not available" if v.get("status") == "UNAVAILABLE" else None
        v = v["value"]
    if v in (None, "", [], {}):
        return None
    if isinstance(v, list):
        return ", ".join(_item(x) for x in v[:8]) + (f", and {len(v) - 8} more" if len(v) > 8 else "")
    return v if isinstance(v, str) else _item(v) if isinstance(v, dict) else json.dumps(v, default=str)


def _summary(ctx, subject):
    from urllib.parse import quote

    return ctx.api.get(f"/disclosures/{quote(subject['id'], safe='')}/summary")["summary"]


def screen_graph_scr(ctx, subject):
    """A knowledge-graph disclosure's scores, read from its report (the card kept for the live import), so the terminal
    and the report always say the same: each scored metric with the parts it is the average of, then the metrics not
    scored yet by name."""
    from urllib.parse import quote

    s = ctx.s
    did = subject["id"]
    card = ctx.api.get(f"/disclosures/{quote(did, safe='')}/card")["card"]
    metrics = card.get("metrics") or []
    scored = [m for m in metrics if m.get("state") == "scored"]
    later = [m for m in metrics if m.get("state") != "scored"]
    if ctx.out.as_json:
        keep = ("metric", "score", "used", "total", "parts", "among")
        return ctx.out.data({"id": did, "scored": [{k: m.get(k) for k in keep} for m in scored], "being_worked_on": [m["metric"] for m in later]})
    heading(ctx, subject, "SCR", "scored from the knowledge graph")
    num = lambda x: "none" if x is None else str(x)  # noqa: E731
    name_w = max([16] + [len(m["metric"]) for m in scored] + [len(p["factor"]) + 2 for m in scored for p in m.get("parts") or []])
    bar = max(10, min(40, s.width - name_w - 26))
    ctx.p(s.bold("Metrics") + s.dim("   0 to 100, the middle line is 50, the middle of comparable records"))
    how = {"weakest": "its weakest fact", "average": "average of its facts"}
    for m in scored:
        sc = m.get("score")
        facts = f"{m.get('used') or 0} of {m.get('total') or 0} facts"
        ctx.p()
        ctx.p(f"  {s.bold(m['metric'].ljust(name_w))}  {draw.score_bar(s, None if sc is None else sc / 100, bar)} "
              f"{s.bold(num(sc).rjust(4))}  {s.dim(facts)}")  # fmt: skip
        for p in m.get("parts") or []:
            ps = p.get("score")
            ctx.p(f"    {p['factor'].ljust(name_w - 2)}  {draw.score_bar(s, None if ps is None else ps / 100, bar)} "
                  f"{num(ps).rjust(4)}  {s.dim(how.get(p.get('how'), ''))}")  # fmt: skip
        if m.get("among"):
            a = m["among"]
            among = f"Higher than {a['below']}% of {a['n']} comparable disclosures scored on at least half the facts."
            for line in s.wrap(among, "    ").splitlines():
                ctx.p(s.dim(line))
    ctx.p()
    for line in s.wrap("Each score is the average of its parts; each part is where its facts stand among comparable records. "
                       "Every fact is read from the knowledge graph.").splitlines():  # fmt: skip
        ctx.p(s.dim(line))
    if later:
        for line in s.wrap(f"Being worked on: {', '.join(m['metric'] for m in later)}. There is no deal chance for it yet.").splitlines():
            ctx.p(s.dim(line))
    ctx.p()
    ctx.p(s.dim("Every fact and its record: ") + f"{ctx.api.server}/console/disclosures/{did}")
    ctx.p(s.dim(f"Next: {did} DES · GRF · GRAPH · ASK" if s.color else f"Next: {did} DES, GRF, GRAPH, ASK"))


def screen_scr(ctx, subject):
    s = ctx.s
    if subject["kind"] == "disclosure" and subject["row"].get("graph"):
        return screen_graph_scr(ctx, subject)
    summary = _summary(ctx, subject)
    if ctx.out.as_json:
        return ctx.out.data(summary)
    heading(ctx, subject, "SCR", f"as of {summary.get('as_of')}")
    w = s.width
    d, full = summary["deal_chance"], summary["full_estimate"]
    rng = d.get("range") or [d.get("real_data"), d.get("real_data")]
    dist = summary.get("distribution")
    top = (dist or {}).get("max") or max(0.1, (rng[1] or 0) * 2)
    bar_w = max(16, min(60, w - 50))
    ctx.p(s.bold("Deal chance, real data"))
    ctx.p(
        f"  {s.bold(pct(d.get('real_data'))):<8} {draw.range_bar(s, d.get('real_data'), rng[0], rng[1], top, bar_w)}  {s.dim(f'0 to {pct(top, 0)}')}"
    )
    ctx.p(
        s.dim(
            f"  range {pct(rng[0])} to {pct(rng[1])}" + (f", {d['times_average']}× the average record" if d.get("times_average") is not None else "")
        )
    )
    if dist:
        spark, marker = draw.percentile_strip(s, dist, d.get("real_data"), d.get("percentile"), bar_w)
        records = f"{dist['records']:,} earlier records"
        if dist.get("above"):
            records += f", {dist['above']} above {pct(top, 0)}"
        ctx.p(f"  {'':8} {spark}  {s.dim(records)}")
        ctx.p(f"  {'':8} {marker}")
    ctx.p(f"  Full estimate {s.bold(pct(full.get('p_out')))}  {s.dim('adds the metrics with no history at an assumed weight')}")
    ctx.p(f"  Recommendation {s.bold(summary.get('recommendation') or 'not set')}")
    leaves = (summary.get("stages") or {}).get("leaves")
    if leaves:
        ctx.p()
        ctx.p(s.bold("Deal stages"))
        tee, last, pipe = ("├─", "└─", "│ ") if s.color else ("|-", "`-", "| ")
        not_out = 1 - (leaves.get("out") or 0)
        rows = [(tee, "Going out", leaves.get("out")), (pipe + " " + tee, "Licensed", leaves.get("licensed")),
                (pipe + " " + last, "Spin-out", leaves.get("spinout")), (last, "Not going out", not_out),
                ("   " + tee, "Maintained", leaves.get("maintained")), ("   " + last, "Inactive", leaves.get("inactive"))]  # fmt: skip
        for prefix, label, v in rows:
            dots = "." * max(2, 22 - len(prefix) - len(label))
            ctx.p(f"  {s.dim(prefix)} {label} {s.dim(dots)} {s.bold(pct(v)):>6}")
    ctx.p()
    ctx.p(s.bold("Metrics") + s.dim("   0 to 1, the middle line is 0.5"))
    name_w = max(len(m["name"]) for m in summary["metrics"])
    mbar = max(10, min(40, w - name_w - 34))
    for m in summary["metrics"]:
        kind = s.kind(m["kind"]) + " " * (9 - len("Real" if m["kind"] == "real" else "Inferred"))
        facts = f"{m['facts_measured']}/{m['facts_total']}"
        note = s.dim(" middle, nothing usable") if m.get("middle") and w >= 110 else ""
        ctx.p(f"  {m['name'].ljust(name_w)}  {draw.score_bar(s, m['score'], mbar, m['kind'])} {m['score']:.2f}  {kind}{s.dim(facts.rjust(6))}{note}")
    f = summary["facts"]
    ctx.p(s.dim(f"  {f['measured']} of {f['total']} facts measured. Solid: Real (found for this disclosure). Shaded: Inferred (a stand-in)."))
    raised = [g for g in summary.get("gates") or [] if g["state"] == "raised"] + [{"name": x, "why": ""} for x in summary.get("flags_raised") or []]
    ctx.p()
    if raised:
        ctx.p(s.bad("Flags: ") + ", ".join(g["name"] for g in raised))
    checks = ", ".join(f"{g['name']} {g['state']}" for g in summary.get("gates") or [])
    if checks:
        for line in s.wrap("Checks: " + checks).splitlines():
            ctx.p(s.dim(line))
    strip = history_strip(ctx, subject["id"], max(12, min(40, w - 50)))
    if strip:
        ctx.p(strip)
    ctx.p(s.dim(f"Next: {subject['id']} WHY · CMP · HIST" if s.color else f"Next: {subject['id']} WHY, CMP, HIST"))


def screen_why(ctx, subject):
    from urllib.parse import quote

    s = ctx.s
    d = ctx.api.get(f"/disclosures/{quote(subject['id'], safe='')}/drivers")["drivers"]
    if ctx.out.as_json:
        return ctx.out.data(d)
    heading(ctx, subject, "WHY", f"deal chance {pct(d.get('deal_chance'))}")
    w = s.width
    if d.get("available"):
        b = d["baseline"]
        ctx.p(s.bold("What moves the deal chance") + s.dim("   the fitted model's own terms, in log-odds against an average record"))
        ctx.p(s.dim(f"  An average record in the history: {pct(b['deal_chance'])} (log-odds {b['log_odds']:+.2f})"))
        terms = d["terms"]
        scale = max(abs(t["contribution"]) for t in terms) or 1
        label_w = min(42, max(len(t["label"]) for t in terms))
        bar_w = max(12, min(40, w - label_w - 22))
        for t in terms:
            label = t["label"] if len(t["label"]) <= label_w else t["label"][: label_w - 1] + "…"
            ctx.p(f"  {label.ljust(label_w)} {draw.diverging(s, t['contribution'], scale, bar_w)} {t['contribution']:+.2f}")
        c = d["check"]
        total = b["log_odds"] + sum(t["contribution"] for t in terms)
        ctx.p(s.dim(f"  Sum: {b['log_odds']:+.2f} {sum(t['contribution'] for t in terms):+.2f} = {total:+.2f} log-odds, "
                    f"which is a deal chance of {pct(c['model_deal_chance'], 2)} (stored: {pct(d['deal_chance'], 2)})."))  # fmt: skip
        ctx.p()
        ctx.p(s.bold("If a modelled metric were the middle (0.5)"))
        for m in d["against_middle"]:
            state = "" if m["measured"] else s.dim(" (not measured now)")
            change = f"{-m['log_odds_change']:+.2f} log-odds"
            ctx.p(f"  {m['label'].ljust(24)} deal chance {pct(m['deal_chance_at_middle'], 2):>7}  {s.dim(change)}{state}")
        ctx.p(s.dim("  " + d.get("inputs_note", "")))
    else:
        ctx.p(s.warn("The model's split is not shown: ") + d.get("why_not_available", "not available"))
        ctx.p(s.dim("Nothing is estimated in its place."))
    a = d.get("assumed") or {}
    if a.get("terms"):
        ctx.p()
        ctx.p(s.bold("The full estimate's assumed part") + s.dim(f"   coefficient {a.get('coefficient')}, not fitted"))
        for t in a["terms"]:
            lo = f"{t['log_odds']:+.2f}" if t.get("log_odds") is not None else "n/a"
            pad = " " * (8 - len("Real" if t["kind"] == "real" else "Inferred"))
            ctx.p(f"  {t['label'].ljust(24)} {t['score']:.2f}  {s.kind(t['kind'])}{pad}  {s.dim(lo + ' log-odds')}")
        for line in s.wrap(a.get("note", ""), indent="  ").splitlines():
            ctx.p(s.dim(line))
    missing = d.get("missing") or []
    if missing:
        ctx.p()
        ctx.p(s.bold(f"Facts not found that would count ({len(missing)})"))
        shown = missing if ctx.opts.get("all") else missing[:12]
        for f in shown:
            for line in s.wrap(f"{f['metric']}: {f['fact']}, {f['reason']}", indent="  ").splitlines():
                ctx.p(line)
        if len(missing) > len(shown):
            ctx.p(s.dim(f"  and {len(missing) - len(shown)} more; add --all"))
        ctx.p(s.dim("  " + d.get("missing_note", "")))


def screen_cmp(ctx, subject):
    s = ctx.s
    summary = _summary(ctx, subject)
    comp = summary.get("comparables") or {}
    if ctx.out.as_json:
        return ctx.out.data(comp)
    heading(ctx, subject, "CMP", "comparables the report holds")
    rows = comp.get("closest") or []
    key = (ctx.opts.get("sort") or "weight").lower()
    keys = {
        "weight": lambda r: -(r.get("weight") or 0),
        "similarity": lambda r: -(r.get("text_similarity") or 0),
        "date": lambda r: r.get("as_of") or "",
        "outcome": lambda r: r.get("outcome") or "",
    }
    rows = sorted(rows, key=keys.get(key, keys["weight"]))
    ctx.p(
        s.bold("Closest earlier records")
        + s.dim(f"   how far each got by the disclosure date; sorted by {key} (--sort weight|similarity|date|outcome)")
    )
    if rows:

        def num(v):
            return "" if v is None else f"{v:.2f}"

        table = s.table(
            [
                [
                    r.get("title", ""),
                    r.get("institution", ""),
                    (r.get("as_of") or "")[:10],
                    r.get("outcome", ""),
                    num(r.get("weight")),
                    num(r.get("text_similarity")),
                ]
                for r in rows
            ],
            ["Record", "Institution", "As of", "How far it got", "Weight", "Text sim."],
            shrink=0,
        )
        for line in table.splitlines():
            ctx.p(line)
    else:
        ctx.p(s.dim("  none held for this disclosure"))
    for group, items in (comp.get("lookalikes") or {}).items():
        if not items:
            continue
        ctx.p()
        ctx.p(s.bold(f"Look-alikes: {group.upper()}"))
        order = [("number", "Patent"), ("nct", "Trial"), ("title", "Title"), ("filed", "Filed"), ("start", "Start"), ("owner", "Owner"),
                 ("sponsor", "Sponsor"), ("phase", "Phase"), ("status", "Status")]  # fmt: skip
        cols = [(k, h) for k, h in order if any(x.get(k) not in (None, "") for x in items)]
        keys = [k for k, _ in cols]
        cells = [[str(x.get(k) or "")[:10] if k in ("filed", "start") else str(x.get(k) or "") for k in keys] for x in items]
        table = s.table(cells, [h for _, h in cols], shrink=keys.index("title") if "title" in keys else None)
        for line in table.splitlines():
            ctx.p(line)


GROUP_ORDER = ("patents", "people", "owners", "classes", "trials", "companies", "grants", "papers", "disclosures", "other")
GROUP_WORDS = {"patents": "Patents", "people": "People", "owners": "Owners", "classes": "Classes and groups", "trials": "Trials",
               "companies": "Companies and deals", "grants": "Grants and funders", "papers": "Papers", "disclosures": "Disclosures",
               "other": "Other records"}  # fmt: skip
# the codes that work on a knowledge-graph disclosure; the rest read the scoring run it is not part of
GRAPH_CODES = ("DES", "SCR", "GRF", "GRAPH", "ASK", "HELP", "REL")


def onward_words(k):
    return f"also linked to {k} other{'' if k == 1 else 's'}"


ONWARD_NOTE = ('"Also linked to N others" counts the records linked to that record but not to {node} directly; '
               "phaneris <record id> GRF lists them.")  # fmt: skip


def _grf_row(ctx, prefix, n):
    """One record linked to the centre, with how it is linked and how many records it is also linked to that are not
    linked to the centre directly (its own GRF lists them)."""
    from .graphread import linkage

    s = ctx.s
    how = linkage(n["relation"], n.get("out", True))["one"] if n.get("relation") else ""
    name = f"  {n['name']}  " if n.get("name") else "  "
    onward = s.dim(f"  {onward_words(n['onward'])}") if n.get("onward") else ""
    ctx.p(_fit(s, f"{s.dim(prefix)} {s.bold(n['id'])}{name}{s.dim(how)}{onward}"))


def screen_grf(ctx, subject):
    """The records linked directly to a record, by kind. A long kind shows its first few with "and N more", and
    --group KIND lists the rest of that kind (loaded only then, a page at a time; --offset N for the next page)."""
    s = ctx.s
    node = subject.get("node") or subject["id"]
    if ctx.opts.get("group"):
        return _grf_group(ctx, subject, node, str(ctx.opts["group"]).lower())
    res = ctx.api.get("/graph/map?" + _context_query(ctx, node=node, _bounded=True))
    if ctx.out.as_json:
        return ctx.out.data(res)
    center = res.get("center") or {}
    heading(ctx, subject, "GRF", f"{center.get('type', '')} in {res.get('graph', '')}")
    tee, last, pipe = ("├─", "└─", "│  ") if s.color else ("|-", "`-", "|  ")
    groups = [(g, res["groups"][g]) for g in GROUP_ORDER if g in res.get("groups", {})]
    ctx.p(s.bold(center.get("name") or node) + "  " + s.dim(node))
    if not groups:
        ctx.p(s.dim("  Nothing in the knowledge graph links to it within your reach."))
    for gi, (g, items) in enumerate(groups):
        end = gi == len(groups) - 1
        total = (res.get("totals") or {}).get(g, {}).get("one", 0)
        ctx.p(f"{s.dim(last if end else tee)} {s.accent(GROUP_WORDS.get(g, g))} {s.dim(str(total))}")
        branch = "   " if end else pipe
        one = items.get("one") or []
        more = total - len(one)
        for i, n in enumerate(one):
            _grf_row(ctx, branch + (last if i == len(one) - 1 and more <= 0 else tee), n)
        if more > 0:
            ctx.p(f"{s.dim(branch + last)} {s.accent(f'and {more} more')}{s.dim(f': phaneris {node} GRF --group {g}')}")
    ctx.p()
    ctx.p(s.dim("Open a record: phaneris <record id> DES. " + ONWARD_NOTE.format(node=node) + " One lookup each."))


def _grf_group(ctx, subject, node, group):
    from .main import fail

    s = ctx.s
    try:
        offset = max(0, int(ctx.opts.get("offset") or 0))
    except ValueError:
        fail("--offset is a number.", f"phaneris {node} GRF --group {group} --offset 100")
    res = ctx.api.get("/graph/map?" + _context_query(ctx, node=node, group=group, offset=offset, _bounded=True))
    if ctx.out.as_json:
        return ctx.out.data(res)
    words = GROUP_WORDS.get(group, group)
    items = res.get("items") or []
    total = res.get("total") or 0
    heading(ctx, subject, "GRF", f"{words} linked to it: {total}")
    ctx.p(s.bold((res.get("center") or {}).get("name") or node) + "  " + s.dim(node))
    tee, last = ("├─", "└─") if s.color else ("|-", "`-")
    if not items:
        ctx.p(s.dim(f"  No more {words.lower()} linked to it."))
    for i, n in enumerate(items):
        _grf_row(ctx, last if i == len(items) - 1 else tee, n)
    nxt = offset + len(items)
    ctx.p()
    if items and (offset or nxt < total):
        tail = f" Next: phaneris {node} GRF --group {group} --offset {nxt}" if nxt < total else ""
        ctx.p(s.dim(f"{offset + 1} to {nxt} of {total}.{tail}"))
    ctx.p(s.dim(f"Every kind: phaneris {node} GRF"))


def _fit(s, line):
    if visible_len(line) <= s.width:
        return line
    plain = re.sub(r"\033\[[0-9;?]*[A-Za-z]", "", line)
    return plain[: s.width - 1] + "…"


def screen_port(ctx, subject):
    s = ctx.s
    res = ctx.api.get("/board")
    if ctx.out.as_json:
        return ctx.out.data(res)
    ctx.p(f"{s.accent('PORT')}  {s.bold('Office board')}  {s.dim(res.get('office', ''))}")
    ctx.p(s.rule())
    if ctx.opts.get("all"):
        ctx.p(s.warn("Only your office: there is no board across offices yet, for any account."))
    rows = res.get("disclosures") or []
    order = ["ipd", "ms", "eq", "ia", "tf", "rp", "fto", "ta", "cp"]
    table_rows = []
    for i, r in enumerate(rows, 1):
        by = {m["id"]: m for m in r["metrics"]}
        heat = "".join(draw.heat(s, by.get(m, {}).get("score"), by.get(m, {}).get("kind")) for m in order)
        flags = ", ".join(dict.fromkeys(r.get("flags_raised", []) + r.get("checks_raised", [])))
        table_rows.append(
            [
                str(i),
                r["id"],
                r["name"],
                pct(r["deal_chance"]["real_data"]),
                r.get("recommendation") or "",
                f"{round(r['real_share'] * 9)}/9",
                heat,
                flags or "",
            ]
        )
    table = s.table(
        table_rows, ["#", "ID", "Name", "Deal", "Rec.", "Real", "ipd ms eq ia tf rp fto ta cp" if s.width >= 140 else "Metrics", "Flags"], shrink=2
    )
    for line in table.splitlines():
        ctx.p(line)
    ctx.p()
    ctx.p(s.dim("Metrics, in order ipd ms eq ia tf rp fto ta cp: darker is higher; green Real, amber Inferred."))
    ctx.p(s.dim("Open one: phaneris <ID> SCR"))


def screen_ask(ctx, subject):
    from .main import ask_loop

    if subject["kind"] == "disclosure":
        scope, about = {"kind": "disclosure", "disclosure": subject["id"]}, f"{subject['name']} ({subject['id']})"
    elif ctx.opts.get("graph"):
        scope, about = {"kind": "graph"}, "the whole knowledge graph (metered)"
    elif ctx.context:
        scope = {"kind": "disclosure", "disclosure": ctx.context}
        about = f"{subject.get('name', 'this record')}, within what {ctx.context} connects to"
    else:  # nothing to ask it about: the whole graph only if the person says so (it is metered)
        from .main import not_a_disclosure

        scope, about = not_a_disclosure(ctx.api, subject.get("node") or subject.get("name"), None)
    args = ctx.args
    args.cites = getattr(args, "cites", False)
    ask_loop(ctx.api, scope, about, args, ctx.out)


KIND_COLOR = {
    "patent": "accent",
    "grant": "good",
    "trial": "warn",
    "paper": "text",
    "licence": "good",
    "assignment": "accent",
    "fee": "dim",
    "maintenance": "dim",
}


def _strip_marks(s, years, asof, lo, hi):
    """One character per year (or per few years), taller for more records; the disclosure year in red."""
    cell = max(1, -(-(hi - lo + 1) // max(10, s.width - 14)))
    marks = []
    for y in range(lo, hi + 1, cell):
        n = sum(1 for v in years if y <= v < y + cell)
        here = bool(asof) and y <= int(asof[:4]) < y + cell
        if s.color:
            ch = "│" if here and not n else ("█" if n > 2 else "▆" if n == 2 else "▃" if n == 1 else "·")
        else:
            ch = "|" if here and not n else (str(min(n, 9)) if n else ".")
        marks.append(s.bad(ch) if here else s.accent(ch) if n else s.dim(ch))
    return "".join(marks)


def screen_own(ctx, subject):
    from urllib.parse import quote

    s = ctx.s
    if subject["kind"] == "disclosure":
        t = ctx.api.get(f"/disclosures/{quote(subject['id'], safe='')}/timeline")["timeline"]
    else:
        t = ctx.api.get("/graph/timeline?" + _context_query(ctx, node=subject["node"], _bounded=True))["timeline"]
    if ctx.out.as_json:
        return ctx.out.data(t)
    asof = t.get("as_of")
    heading(ctx, subject, "OWN", f"disclosure date {asof}" if asof else "")
    items = t.get("items") or []
    if not items:
        ctx.p(s.dim("No dated records are held for it."))
        return
    years = [int(i["date"][:4]) for i in items]
    bounds = years + ([int(asof[:4])] if asof else [])
    lo, hi = min(bounds), max(bounds)
    ctx.p(f"  {lo} {_strip_marks(s, years, asof, lo, hi)} {hi}")
    if asof:
        ctx.p(s.dim(f"  the red mark is the disclosure date's year; {t.get('hindsight', 0)} of {len(items)} records come after it"))
    ctx.p()
    line = "─" if s.color else "-"
    rule = f"  {line * 4} disclosure date {asof} {line * max(4, s.width - 34)}"
    rule_done = not asof
    for i in items:
        if not rule_done and i["date"] > asof:
            ctx.p(s.bad(rule))
            rule_done = True
        kind = i["kind"][:11].ljust(11)
        color = getattr(s, KIND_COLOR.get(i["kind"], "text"))
        who = f" ({i['who']})" if i.get("who") and ":" not in i["who"] else ""
        text = f"  {i['date'][:10]}  {color(kind)} {i['what']}{who}"
        ctx.p(s.dim(f"  {i['date'][:10]}  {kind} {i['what']}{who}") + s.dim("  hindsight") if i["hindsight"] else text)
    if not rule_done:
        ctx.p(s.bad(rule))
    ctx.p()
    ctx.p(s.dim("Hindsight: recorded after the disclosure date, shown for context and never used in a score."))


def screen_cls(ctx, subject):
    from .main import fail

    s = ctx.s
    if subject["kind"] == "disclosure":
        # the class the disclosure is grouped under in the graph (the server says when it differs from the report's)
        ctx.context = subject["id"]
        q = _context_query(ctx, _bounded=True) or f"disclosure={subject['id']}"
        if "disclosure=" not in q:
            q += f"&disclosure={subject['id']}"
    elif subject["kind"] == "class":
        q = _context_query(ctx, code=subject["code"], _bounded=True)
    else:
        rec = subject.get("data") or ctx.api.get("/graph/record?" + _context_query(ctx, node=subject["node"], _bounded=True))
        r = rec.get("record") or {}
        if r.get("type") == "cpc_class_pivot":
            q = _context_query(ctx, node=subject["node"], _bounded=True)
        else:
            groups = (r.get("fields") or {}).get("cpc_groups") or []
            groups = groups if isinstance(groups, list) else [groups]
            if not groups:
                fail("no patent class is recorded for this record.")
            q = _context_query(ctx, code=groups[0], _bounded=True)
    c = ctx.api.get("/graph/class?" + q)["class"]
    if ctx.out.as_json:
        return ctx.out.data(c)
    heading(ctx, {"name": f"Class {c['code']}", "node": c["node"]}, "CLS", f"in {c['graph']}")
    w = s.width

    def num(v):
        return "not recorded" if v is None else f"{v:,}" if isinstance(v, int) else str(v)

    ctx.p(f"  {s.dim('Patents'.ljust(18))}{num(c.get('total_patents'))}   {s.dim('in force')} {num(c.get('in_force'))}")
    if c.get("active_ratio") is not None:
        ctx.p(f"  {s.dim('Share in force'.ljust(18))}{draw.score_bar(s, c['active_ratio'], max(10, min(30, w - 40)))} {pct(c['active_ratio'], 0)}")
    ctx.p(f"  {s.dim('Distinct owners'.ljust(18))}{num(c.get('distinct_owners'))}")
    ctx.p(f"  {s.dim('Filings in all'.ljust(18))}{num(c.get('total_filings'))}   {s.dim('licences recorded')} {num(c.get('licences'))}")
    by_year = c.get("filings_by_year") or {}
    ctx.p()
    ctx.p(s.bold("Filings by year"))
    years = list(by_year)
    consecutive = all(int(b) - int(a) == 1 for a, b in zip(years, years[1:], strict=False))
    if len(by_year) >= 3 and consecutive:  # a line only across years that were all fetched; a gap is unknown, not zero
        vals = list(by_year.values())
        chart_w = max(12, min(60, w - 16))
        for row in draw.braille_line(s, vals, chart_w, 4):
            ctx.p("  " + row)
        ctx.p(s.dim(f"  {years[0]}{' ' * max(1, chart_w - 8)}{years[-1]}   peak {max(vals):,}"))
    elif by_year:
        why = "too few years to draw" if len(by_year) < 3 else "years missing in between, so no line is drawn"
        ctx.p("  " + "   ".join(f"{y}: {n:,}" for y, n in by_year.items()) + s.dim(f"   ({why})"))
    else:
        ctx.p(s.dim("  none recorded"))
    owners = c.get("owners_by_year") or {}
    if owners:
        ctx.p(f"  {s.dim('Owners filing, by year')}  " + "   ".join(f"{y}: {n:,}" for y, n in list(owners.items())[-6:]))
    if c.get("top_owners"):
        ctx.p()
        ctx.p(s.bold("Top owners"))
        for line in s.table([[o["owner"], o["patents"]] for o in c["top_owners"]], ["Owner", "Patents"], shrink=0).splitlines():
            ctx.p(line)
    ctx.p()
    for line in s.wrap(c.get("note", "")).splitlines():
        ctx.p(s.dim(line))
    if c.get("chosen"):
        for line in s.wrap(c["chosen"]).splitlines():
            ctx.p(s.dim(line))


# ------------------------------------------------------------------ score history


def _quote(v):
    from urllib.parse import quote

    return quote(str(v), safe="")


def _history(ctx, did, limit=20):
    return ctx.api.get(f"/disclosures/{_quote(did)}/history?limit={limit}")["history"]


def history_strip(ctx, did, width):
    """SCR's one-line score history: the deal chance of each kept version, oldest to newest. Nothing if the server
    keeps no history yet."""
    s = ctx.s
    try:
        h = _history(ctx, did, 12)
    except ApiError:
        return ""
    versions = [v for v in reversed(h.get("versions") or []) if v.get("deal_chance") is not None]
    if not versions:
        return ""
    first, last = versions[0], versions[-1]
    if len(versions) == 1:
        return s.dim(f"  History: one version, scored {last['scored_at'][:10]}.  HIST for details")
    values = [v["deal_chance"] for v in versions]
    spark = draw.sparkline(s, values, min(width, max(4, len(values) * 2)))
    return f"  History  {spark}  " + s.dim(f"{pct(first['deal_chance'])} on {first['scored_at'][:10]} to {pct(last['deal_chance'])} now, "
                                            f"{len(versions)} versions.  HIST for details")  # fmt: skip


def _move_text(m):
    v = m.get("from"), m.get("to")
    if m["what"] == "deal chance":
        v = pct(v[0]), pct(v[1])
    elif isinstance(v[0], float) or isinstance(v[1], float):
        v = tuple("none" if x is None else f"{x:.2f}" for x in v)
    return f"{m['what']} {v[0]} to {v[1]}"


def screen_hist(ctx, subject):
    s = ctx.s
    h = _history(ctx, subject["id"])
    if ctx.out.as_json:
        return ctx.out.data(h)
    versions = h.get("versions") or []
    heading(ctx, subject, "HIST", f"{len(versions)} version{'s' if len(versions) != 1 else ''} kept")
    if not versions:
        ctx.p("No scored versions are kept for this disclosure yet.")
        return
    values = [v["deal_chance"] for v in reversed(versions) if v.get("deal_chance") is not None]
    if len(values) > 1:
        ctx.p(f"  {draw.sparkline(s, values, min(40, len(values) * 3))}  " + s.dim("deal chance, oldest to newest"))
        ctx.p()
    ctx.p(s.bold(f"  {'Scored':<11} {'Deal':>7} {'Full':>7}  {'Rec.':<8} {'From':<21} What moved"))
    for v in versions:
        source = "data import" if v["source"] == "import" else f"re-score {v.get('job_public_id') or ''}".strip()
        moves = [_move_text(m) for m in v.get("moved") or []]
        moved = "; ".join(moves) or s.dim("first kept version" if v is versions[-1] else "nothing")
        rec = v.get("recommendation") or ""
        deal, full = pct(v.get("deal_chance")), pct(v.get("full_estimate"))
        row = f"  {v['scored_at'][:10]:<11} {deal:>7} {full:>7}  {rec:<8} {source[:21]:<21} "
        if visible_len(row + moved) <= s.width:
            ctx.p(row + moved)
        else:  # one move a line under the row, so none is cut
            ctx.p(row.rstrip())
            for m in moves:
                ctx.p(f"      {m}")
    why = h.get("why")
    if why and len(versions) > 1 and not versions[0].get("moved"):
        ctx.p()
        ctx.p(s.dim("Nothing moved between the two latest versions."))
    elif why:
        ctx.p()
        ctx.p(s.bold("Why the latest version moved") + s.dim("   the fitted model's terms in the two latest versions, in log-odds"))
        if not why.get("available"):
            ctx.p(s.dim("  Not shown: " + why.get("why_not_available", "not available") + ". Nothing is estimated in its place."))
        elif not why.get("inputs"):
            ctx.p(s.dim("  No input of the fitted model changed; the move is in the full estimate's assumed part or the recommendation."))
        else:
            changes = why["inputs"][:8]
            scale = max(abs(c["change"]) for c in changes) or 1
            label_w = min(42, max(len(c["label"]) for c in changes))
            bar_w = max(10, min(30, s.width - label_w - 34))
            for c in changes:
                label = c["label"] if len(c["label"]) <= label_w else c["label"][: label_w - 1] + "…"
                was = f"{c['from']:+.2f} to {c['to']:+.2f}"
                ctx.p(f"  {label.ljust(label_w)} {draw.diverging(s, c['change'], scale, bar_w)} {c['change']:+.2f}  {s.dim(was)}")
            ctx.p(s.dim(f"  In all {why['log_odds_change']:+.2f} log-odds. {why.get('note', '')}"))
    ctx.p(s.dim(f"Next: {subject['id']} SCR · WHY" if s.color else f"Next: {subject['id']} SCR, WHY"))


def _target(subject):
    return subject.get("id") or subject.get("node")


REL_SHOWN = 8
REL_CODE = {"classes": "CLS", "your other disclosures": "SCR"}  # what Enter opens for a group's records (else DES)


def related(ctx, did):
    return ctx.api.get(f"/disclosures/{_quote(did)}/related")["related"]


def screen_rel(ctx, subject):
    """REL: the disclosure's related knowledge graph, the same bounded view for every account."""
    s = ctx.s
    rel = related(ctx, subject["id"])
    if ctx.out.as_json:
        return ctx.out.data(rel)
    total = sum(g["count"] for g in rel["groups"])
    heading(ctx, subject, "REL", f"{total} records within its reach")
    if not rel["groups"]:
        ctx.p("Nothing in the knowledge graph is linked to this disclosure yet.")
    shown = 10**6 if ctx.opts.get("all") else REL_SHOWN
    for g in rel["groups"]:
        ctx.p(s.bold(f"{g['group'].capitalize()} ({g['count']})"))
        for r in g["records"][:shown]:
            links = "linked" if r.get("links") == 1 else f"{r['links']} links out" if r.get("links") else ""
            ctx.p(_fit(s, f"  {(r.get('name') or r['id'])[:60]:<60} {s.dim(r['id'])}  {s.dim(links)}"))
        if g["count"] > min(shown, len(g["records"])):
            ctx.p(s.dim(f"  and {g['count'] - min(shown, len(g['records']))} more: phaneris {subject['id']} REL --all"))
    ctx.p(s.dim(f"Open one: phaneris RECORD DES (or GRF, OWN, CLS), around {subject['id']}. The whole graph: phaneris ask --graph"))


PERSON_TYPES = ("inventor", "author", "person")


def is_person(subject):
    """A person (an inventor or author): one link out is often only their own patents, so GRAPH goes two out."""
    node = str(subject.get("node") or "")
    return subject["kind"] == "record" and (subject.get("type") in PERSON_TYPES or node.split(":", 1)[0] in ("inventor", "author"))


def subgraph(ctx, subject, depth=None, limit=None):
    """The subject's neighbourhood as nodes and edges, within the reach every lookup has: two links out unless a depth
    is given, the same reach as GRF (one link out from a disclosure is only its patents and owner; its inventors,
    authors, trials and grants sit on the second). A disclosure scored after the data import has no record of its own in
    the graph: its related records stand in for it."""
    node = subject.get("id") if subject["kind"] == "disclosure" else subject.get("node")
    if depth is None:
        depth = 2
    params = {"node": node, "depth": 2 if str(depth) == "2" else 1, "_bounded": True}
    if limit:
        params["limit"] = limit
    try:
        sub = ctx.api.get("/graph/subgraph?" + _context_query(ctx, **params))
    except ApiError as e:
        if subject["kind"] != "disclosure" or e.status not in (400, 404):
            raise
        ids = [r["id"] for g in related(ctx, node)["groups"] for r in g["records"]]
        sub = subgraph_of(ctx, ids, node, limit)
        sub["center"] = sub["nodes"][0]["id"] if sub["nodes"] else node
        sub["list_title"] = f"Records related to {node}"
        sub["list_meaning"] = (f"{node} has no record of its own in the knowledge graph yet (it was scored after the data import), "
                               "so the records related to it stand in.")  # fmt: skip
    return sub


def subgraph_of(ctx, ids, disclosure=None, limit=None):
    """The records an answer cited, their links and their one-step links (within the same reach)."""
    body = {"nodes": list(ids)[:100]}
    if disclosure and ctx.role != "admin":
        body["disclosure"] = disclosure
    if limit:
        body["limit"] = limit
    sub = ctx.api.post("/graph/subgraph", body)
    sub.setdefault("center", (sub.get("cited") or [None])[0])
    return sub


def graph_footer(s, sub, hidden=(), numbered=False):
    """The legend: each kind with its mark and count; numbered in the window, where the number shows or hides it."""
    from . import graphview
    from .graphread import kind_word

    parts = []
    for i, (kind, n, off) in enumerate(graphview.legend(sub, hidden), 1):
        glyph = graphview.GLYPH.get(kind, "•") if s.color else graphview.PLAIN_GLYPH.get(kind, ".")
        text = (f"{i} " if numbered else "") + f"{glyph} {kind_word(kind, n)} {n}" + (" (hidden)" if off else "")
        parts.append(s.rgb(graphview.kind_rgb(s.theme, kind), text) if s.color else text)
    line = "  ".join(parts)
    if sub.get("truncated"):
        left = ", ".join(f"{n} {kind_word(k, n)}" for k, n in sorted((sub.get("left_out") or {}).items()))
        line += s.dim(f"   showing {len(sub['nodes'])} nearest; left out: {left}")
    return line


def graph_map(s, reading, sub, every=False, ident=None):
    """GRAPH as a map: what the record is, then one branch per kind of link with what it means and its records (four
    each unless `every`). Lines of text, fitted to the width."""
    from . import graphview
    from .graphread import also_short, kind_word, kinds_text, short

    w = max(40, s.width)
    out = [*(ln for t in reading["summary"] for ln in textwrap.wrap(t, w)), ""]

    def mark(kind):
        glyph = graphview.GLYPH.get(kind, "•") if s.color else graphview.PLAIN_GLYPH.get(kind, ".")
        return s.rgb(graphview.kind_rgb(s.theme, kind), glyph) if s.color else glyph

    def fit(text, room):  # cut to the room, keeping its spacing (short() also tidies whitespace, which joins the pieces)
        room = max(8, room)
        return text if len(text) <= room else text[: room - 1] + "…"

    c = reading["center"]
    if c and not reading["cited"]:
        tail = f"  {kind_word(c['kind'])}, {c['id']}"
        out.append(f"{mark(c['kind'])} {s.bold(fit(short(c['label'], 200), w - 2 - len(tail)))}{s.dim(tail)}")
    per = None if every else 4
    for i, b in enumerate(reading["branches"]):
        last = i == len(reading["branches"]) - 1
        stem = "   " if last else "│  "
        out.append(s.dim("│"))
        kinds = "  " + kinds_text(b["kinds"])
        title = fit(b["title"], w - 3 - len(kinds))
        out.append(s.dim("└─ " if last else "├─ ") + s.bold(title) + s.dim(fit(kinds, w - 3 - len(title))))
        out += [s.dim(stem + ln) for ln in textwrap.wrap(b["meaning"], max(20, w - 3))]
        shown = b["members"] if per is None else b["members"][:per]
        for m in shown:
            n = m["node"]
            notes = [f"{len(m['onward'])} more link{'' if len(m['onward']) == 1 else 's'}" if m["onward"] else "", also_short(m.get("also"))]
            more = ("  " + ", ".join(x for x in notes if x)) if any(notes) else ""
            tail = f"  {n['id']}{more}"
            room = w - len(stem) - 4
            label = fit(short(n["label"], 200), min(60, room - len(tail)) if room - len(tail) > 16 else room)
            rest = fit(tail, room - len(label))
            out.append(s.dim(stem + "  ") + f"{mark(n['kind'])} {label}" + s.dim(rest))
        left = len(b["members"]) - len(shown)
        if left > 0:
            hint = f": phaneris {arg(ident)} GRAPH --all" if ident else ""
            out.append(s.dim(fit(f"{stem}  and {left} more{hint}", w)))
    out.append("")
    notes = ["How to read this: each branch is one way records link to it. Type a record's id and GRAPH to put it at the centre."]
    if any(b["comparison"] for b in reading["branches"]):
        notes.append("Branches named Compared with come from scoring: records Phaneris compared it with, not part of its own record.")
    if sub.get("truncated"):
        left = ", ".join(f"{n} {kind_word(k, n)}" for k, n in sorted((sub.get("left_out") or {}).items()))
        notes.append(f"Showing the {len(sub['nodes'])} nearest records; left out: {left}.")
    out += [s.dim(ln) for t in notes for ln in textwrap.wrap(t, w)]
    return out


def screen_graph(ctx, subject):
    """GRAPH on the command line: the same layout as the window, drawn once on a braille canvas sized to the terminal."""
    from . import graphview

    s = ctx.s
    sub = subgraph(ctx, subject, 2, ctx.opts.get("limit"))  # always its direct links and the records linked to those
    if ctx.out.as_json:
        return ctx.out.data(sub)
    heading(ctx, subject, "GRAPH", f"{len(sub['nodes'])} records")
    if not sub["nodes"]:
        ctx.p("Nothing in the knowledge graph is linked to it within reach.")
        return
    ident = subject.get("id") or subject.get("node")
    picture = bool(ctx.opts.get("picture"))
    if picture:
        cols = max(40, s.width)
        rows = int(ctx.opts.get("rows") or max(14, min(40, cols // 3)))
        pos = graphview.layout(sub["nodes"], sub["edges"], sub.get("center"))
        cells, _ = graphview.render(sub, pos, cols, rows, s.theme, selected=sub.get("center"), color=s.color)
        for line in graphview.to_ansi(cells, s):
            ctx._emit(line)
        ctx.p(graph_footer(s, sub))
        ctx.p(s.dim("The highlighted lines are the links of the record at the centre. Without --picture, GRAPH lists them in plain words."))
    else:
        from .graphread import read

        for line in graph_map(s, read(sub), sub, bool(ctx.opts.get("all")), ident):
            ctx._emit(line)
    ctx.p(s.dim((f"The map: phaneris {arg(ident)} GRAPH. " if picture else f"The picture: phaneris {arg(ident)} GRAPH --picture. ")
                + f"To walk it: phaneris tui {arg(ident)} GRAPH."))  # fmt: skip


def screen_usage(ctx, subject):
    """USAGE: the person's plan and limits, the same statement as phaneris usage."""
    from . import usage as usage_view

    res = ctx.api.get("/account/usage")
    if ctx.out.as_json:
        return ctx.out.data(res)
    for line in usage_view.statement(ctx.s, res):
        ctx.p(line)


def screen_users(ctx, subject):
    """USERS: the people directory, or one person (NAME USERS), as phaneris admin users and admin user show them."""
    from . import admin
    from .main import fail

    try:
        if subject["kind"] == "person":
            res = admin.person(ctx.api, subject["id"])
            text = admin.person_text(ctx.s, res)
        else:
            res = admin.directory(ctx.api)
            text = admin.directory_text(ctx.s, res)
    except admin.AdminFail as e:
        fail(e.message, e.hint)
    if ctx.out.as_json:
        return ctx.out.data(res)
    for line in text.split("\n"):
        ctx.p(line)


def screen_tickets(ctx, subject):
    """TICKETS: my open tickets, or one ticket (PHX-42 TICKETS), as phaneris ticket list and ticket show show them."""
    from . import tickets
    from .main import fail

    try:
        if subject["kind"] == "ticket":
            res = tickets.get(ctx.api, subject["id"])
            text = tickets.show_text(ctx.s, res)
        else:
            res = tickets.listing(ctx.api, status=",".join(tickets.OPEN))
            text = tickets.list_text(ctx.s, res)
    except tickets.TicketFail as e:
        fail(e.message, e.hint)
    if ctx.out.as_json:
        return ctx.out.data(res)
    for line in text.split("\n"):
        ctx.p(line)


SCREENS = {
    "DES": screen_des,
    "OWN": screen_own,
    "CLS": screen_cls,
    "HIST": screen_hist,
    "REL": screen_rel,
    "GRAPH": screen_graph,
    "SCR": screen_scr,
    "WHY": screen_why,
    "CMP": screen_cmp,
    "GRF": screen_grf,
    "ASK": screen_ask,
    "PORT": screen_port,
    "USAGE": screen_usage,
    "USERS": screen_users,
    "TICKETS": screen_tickets,
    "HELP": screen_help,
}


# ------------------------------------------------------------------ the command bar


def bar_question(ctx, question, explicit):
    """A question typed in the line-mode bar: about the disclosure opened last, or the whole graph with /kg."""
    from .main import explain, print_answer

    if explicit == "graph":
        scope = {"kind": "graph"}
    elif ctx.context:
        scope = {"kind": "disclosure", "disclosure": ctx.context}
    else:
        ctx.p(
            ctx.s.warn("No disclosure is open, so nothing was asked.")
            + ctx.s.dim("  Open one (T-000003 DES), or ask the whole knowledge graph: /kg QUESTION")
        )
        return
    about = "the whole knowledge graph (metered)" if scope["kind"] == "graph" else scope["disclosure"]
    ctx.p(ctx.s.dim(f"Asking about {about}..."))
    try:
        print_answer(ctx.api.post("/explore", {"question": question, "history": [], "scope": scope}), ctx.out, False)
    except ApiError as e:
        f = explain(e)
        ctx.p(ctx.s.bad(f.message) + (ctx.s.dim("  next: " + f.hint) if f.hint else ""))


def session_subjects(ctx):
    """Subjects seen in this session: what was opened, and the office's disclosure ids and names."""
    seen = list(ctx.recent)
    try:
        from .main import disclosure_rows

        for r in disclosure_rows(ctx.console()):
            seen += [r["id"], r["name"]]
    except ApiError:
        pass
    return list(dict.fromkeys(seen))


def _reader(ctx):
    """How the bar reads a line: the suggesting editor on a color terminal, readline elsewhere, plain input last."""
    from . import editor, history

    s = ctx.s
    prompt = s.accent("phaneris› ") if s.color else "phaneris> "

    def suggest(typed):
        return history.suggestions(typed, history.load(), list(CODES), session_subjects(ctx))

    if s.color and editor.available():
        return lambda: editor.read_line(prompt, suggest, history.load(), s.dim)
    try:
        import readline
    except ImportError:
        return lambda: input(prompt)
    for line in history.load():
        readline.add_history(line)
    state = {"options": []}

    def complete(text, n):
        if n == 0:
            state["options"] = suggest(readline.get_line_buffer())
        return state["options"][n] if n < len(state["options"]) else None

    readline.set_completer(complete)
    readline.set_completer_delims("")  # complete whole lines, so "SUBJECT CODE" suggestions fit
    if "libedit" in (readline.__doc__ or ""):
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("tab: complete")
        if hasattr(readline, "set_completion_display_matches_hook"):  # GNU readline: list best first, not sorted

            def show(substitution, matches, longest):
                print()
                for m in state["options"]:
                    print("  " + m)
                print(prompt + readline.get_line_buffer(), end="", flush=True)

            readline.set_completion_display_matches_hook(show)
    return lambda: input(prompt)


def command_bar(ctx):
    """A line-mode prompt: type a subject and a code, Enter runs it; ? is help; Ctrl-D leaves. Tab suggests from your
    own earlier commands first (see history.py); questions typed into a conversation are never kept."""
    from . import history
    from .main import Fail, Fail_and_exit, explain

    from . import idle

    s = ctx.s
    read = _reader(ctx)
    mins = idle.minutes(ctx.api)
    ctx.p(s.bold("Phaneris command bar.") + s.dim("  T-000003 SCR, then Enter. Tab suggests, ? helps, Ctrl-D leaves."))
    while True:
        try:
            line = idle.timed(read, mins * 60).strip()
        except idle.IdleTimeout:
            print()
            idle.lock_out(ctx.api, mins)
            return
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line in ("?", "help", "HELP"):
            screen_help(ctx, {"kind": "none"})
            ctx.p(ctx.s.dim("Guide topics: ? window, ? subjects, ? screens, ? questions, ? signin ... (all: ? guide)"))
            continue
        if line.startswith("?") or line.lower() == "guide" or line.lower().startswith("guide "):
            from . import guide

            name = line.lstrip("?").strip()
            name = name[5:].strip() if name.lower().startswith("guide") else name
            slug = guide.find(name) if name else None
            for row in guide.render(slug, ctx.s.width - 1) if slug else guide.contents(ctx.s.width - 1):
                ctx.p(row)
            continue
        if line.lower() in ("quit", "exit"):
            return
        question = question_of(line)
        if question:  # asked, not looked up; never written to the history file
            bar_question(ctx, *question)
            continue
        history.add(line)
        try:
            run(ctx, shlex.split(line))
        except Fail as f:
            Fail_and_exit(ctx.out, f, exit=False)
        except ApiError as e:
            Fail_and_exit(ctx.out, explain(e), exit=False)
        print()
