"""Support tickets and the support view from the terminal.

Tickets: anyone signed in can report a problem, read the tickets they reported or take part in, reply, follow and
close their own. Phaneris staff and admins signed in to the Phaneris Admin workspace also see the whole queue and can
assign, set priority and move any ticket. The server decides who may do what; this module only asks and shows.

The support view (phaneris support NAME) is for Phaneris admins and staff in the Phaneris Admin workspace: one person's
errors (grouped), tickets, disclosures with their scoring jobs, and latest activity. It is read only, and the server
records each time it is opened.
"""

import re
from urllib.parse import quote, urlencode

from .admin import action_label, ago, who
from .api import ApiError

CATEGORIES = ("bug", "question", "data", "access", "other")
PRIORITIES = ("low", "normal", "high", "urgent")
STATUSES = ("open", "in_progress", "waiting", "resolved", "closed")
STATUS_LABEL = {"open": "Open", "in_progress": "In progress", "waiting": "Waiting on reporter", "resolved": "Resolved", "closed": "Closed"}
OPEN = ("open", "in_progress", "waiting")
REASON = {"reporter": "reported it", "assignee": "assigned", "mention": "mentioned", "follow": "follows", "added": "added", "comment": "replied"}
KEY_RX = re.compile(r"^(?:PHX-)?\d+$", re.I)


class TicketFail(Exception):
    def __init__(self, message, hint=None):
        super().__init__(message)
        self.message, self.hint = message, hint


def norm_key(key):
    """'phx-42' or '42' as the server takes it: 'PHX-42' (the server also accepts the bare number)."""
    k = str(key or "").strip().upper()
    if not KEY_RX.match(k):
        raise TicketFail(f"'{key}' is not a ticket key.", "Ticket keys look like PHX-42. See yours: phaneris ticket list")
    return k if k.startswith("PHX-") else f"PHX-{k}"


def norm_status(text):
    s = str(text or "").strip().lower().replace("-", "_").replace(" ", "_")
    s = {"inprogress": "in_progress", "progress": "in_progress", "reopen": "open", "waiting_on_reporter": "waiting"}.get(s, s)
    if s not in STATUSES:
        raise TicketFail(f"'{text}' is not a status.", "One of: open, in_progress, waiting, resolved, closed")
    return s


def call(api, method, path, body=None, key=None, background=False):
    try:
        return api.call(method, path, body, background=background)
    except ApiError as e:
        if e.status == 404 and key:
            raise TicketFail(f"no ticket {key} that you can see.", "See yours: phaneris ticket list") from None
        if e.status == 403 and path.startswith("/support"):
            raise TicketFail(e.message, "The support view is for Phaneris staff and admins: phaneris login --office phaneris") from None
        if e.status == 403 and "scope=queue" in path:
            raise TicketFail(e.message, "The queue is for Phaneris staff and admins: phaneris login --office phaneris") from None
        if e.status == 403:  # the server says who may; its words are the answer
            raise TicketFail(e.message, None) from None
        raise


def _t(key):
    return "/tickets/" + quote(norm_key(key), safe="")


# ------------------------------------------------------------------ tickets


def listing(api, queue=False, status=None, assignee=None, category=None, priority=None, search=None, sort=None, page=1):
    q = {"scope": "queue" if queue else "mine"}
    for k, v in (("status", status), ("assignee", assignee), ("category", category), ("priority", priority), ("q", search), ("sort", sort)):
        if v:
            q[k] = v
    q["page"] = int(page or 1)
    return call(api, "GET", "/tickets?" + urlencode(q))


def create(api, title, description, category, priority, disclosure=None):
    body = {"title": title, "description": description, "category": category, "priority": priority}
    if disclosure:
        body["disclosure_id"] = disclosure
    return call(api, "POST", "/tickets", body)


def get(api, key):
    return call(api, "GET", _t(key), key=norm_key(key))


def comment(api, key, body):
    return call(api, "POST", _t(key) + "/comments", {"body": body}, key=norm_key(key))


def set_status(api, key, status, note=None):
    body = {"status": norm_status(status)}
    if note:
        body["note"] = note
    return call(api, "POST", _t(key) + "/status", body, key=norm_key(key))


def assign(api, key, username):
    return call(api, "POST", _t(key) + "/assign", {"username": username or None}, key=norm_key(key))


def set_priority(api, key, priority):
    return call(api, "POST", _t(key) + "/priority", {"priority": priority}, key=norm_key(key))


def follow(api, key, on=True):
    return call(api, "POST", _t(key) + "/follow", {"follow": bool(on)}, key=norm_key(key))


def add_participant(api, key, username):
    return call(api, "POST", _t(key) + "/participants", {"username": username}, key=norm_key(key))


def notifications(api):
    return call(api, "GET", "/notifications")


def mark_read(api, ids=None, everything=False):
    return call(api, "POST", "/notifications/read", {"all": True} if everything else {"ids": list(ids or ())})


# ------------------------------------------------------------------ support view


def people(api, search="", background=False):
    return call(api, "GET", "/support/people?" + urlencode({"q": search or ""}), background=background)


def support(api, username, background=False):
    return call(api, "GET", "/support/people/" + quote(username, safe=""), background=background)


# ------------------------------------------------------------------ text


def _name(p):
    if not p:
        return ""
    return who(p.get("name"), p.get("username"))


def _n(n, noun):
    return f"{n} {noun}{'' if n == 1 else 's'}"


def status_of(t):
    return t.get("status_label") or STATUS_LABEL.get(t.get("status"), str(t.get("status", "")))


def _status_color(s):
    return lambda c: s.good(c) if c.startswith(("Resolved", "Closed")) else s.warn(c) if c.startswith("Waiting") else c


def counts_line(counts):
    return "  ".join(f"{STATUS_LABEL[k]} {counts.get(k, 0)}" for k in STATUSES)


def ticket_rows(tickets, queue=False):
    rows = []
    for t in tickets:
        row = [t["key"], status_of(t), t.get("priority", ""), t.get("title", "")]
        if queue:
            row += [t.get("office_name") or "", (t.get("reporter") or {}).get("name") or ""]
        row += [(t.get("assignee") or {}).get("name") or "", ago(t.get("updated_at"))[:10], t.get("comments", 0)]
        rows.append(row)
    return rows


def ticket_table(s, tickets, queue=False):
    head = ["Ticket", "Status", "Priority", "Title"] + (["Office", "Reporter"] if queue else []) + ["Assigned", "Updated", "Replies"]
    return s.table(ticket_rows(tickets, queue), head, {1: _status_color(s), 2: lambda c: s.bad(c) if c.startswith("urgent") else c}, shrink=3)


def list_text(s, d, queue=False, page_hint="phaneris ticket list"):
    lines = [s.dim(counts_line(d.get("counts") or {})), ""]
    if d["tickets"]:
        lines.append(ticket_table(s, d["tickets"], queue))
    else:
        lines.append("No tickets match." if queue else "No tickets. Report a problem: phaneris ticket new")
    if d.get("more"):
        lines += ["", s.dim(f"More: {page_hint} --page {int(d.get('page') or 1) + 1}")]
    lines += ["", s.dim("One ticket: phaneris ticket show PHX-42")]
    return "\n".join(lines)


def event_lines(e):
    actor = _name(e.get("actor")) or "Phaneris"
    d = e.get("detail") or {}
    kind = e.get("kind")
    if kind == "created":
        what = "opened the ticket"
    elif kind == "comment":
        what = "replied"
    elif kind == "status":
        what = f"changed the status from {STATUS_LABEL.get(d.get('from'), d.get('from'))} to {STATUS_LABEL.get(d.get('to'), d.get('to'))}"
    elif kind == "assign":
        what = f"assigned it to {d['to']}" if d.get("to") else "removed the assignee"
    elif kind == "priority":
        what = f"changed the priority from {d.get('from')} to {d.get('to')}"
    elif kind == "participant":
        what = f"added {d.get('name')}" + (f" ({REASON.get(d.get('reason'), d.get('reason'))})" if d.get("reason") else "")
    else:
        what = str(kind or "").replace("_", " ")
    out = [f"{ago(e.get('created_at'))}  {actor} {what}"]
    body = (e.get("body") or "").strip()
    if body and kind != "created":
        out += ["    " + line for line in body.splitlines()]
    return out


def show_text(s, d):
    t, can = d["ticket"], d.get("can") or {}
    lines = [s.bold(f"{t['key']}  {t['title']}")]
    facts = f"{status_of(t)}, {t.get('priority')} priority, {t.get('category')}"
    if t.get("office_name"):
        facts += f", {t['office_name']}"
    lines.append(facts)
    rep = _name(t.get("reporter")) or "someone no longer here"
    lines.append(
        f"Reported by {rep} on {ago(t.get('created_at'))}. " + (f"Assigned to {_name(t['assignee'])}." if t.get("assignee") else "Not assigned.")
    )
    if t.get("disclosure_id"):
        lines.append(f"About disclosure {t['disclosure_id']}")
    lines.append(s.dim("You follow this ticket." if t.get("following") else "You do not follow this ticket."))
    lines += ["", *((t.get("description") or "").strip().splitlines() or ["(no description)"])]
    parts = t.get("participants") or []
    lines += ["", s.bold(f"People ({len(parts)})")]
    for p in parts:
        lines.append(f"  {_name(p)}  {s.dim(REASON.get(p.get('reason'), p.get('reason') or ''))}")
    files = t.get("attachments") or []
    if files:
        lines += ["", s.bold(f"Files ({len(files)})")]
        for f in files:
            size = f"{max(1, (f.get('size') or 0) // 1024)} KB"
            lines.append(f"  {f.get('filename')}  {s.dim(size + (', expired' if f.get('expired') else ''))}")
    events = sorted(t.get("events") or [], key=lambda e: (e.get("created_at") or "", e.get("id") or 0))
    lines += ["", s.bold(f"Thread ({len(events)})")]
    for e in events:
        lines += ["  " + x for x in event_lines(e)]
    nxt = []
    if can.get("comment"):
        nxt.append(f"Reply: phaneris ticket comment {t['key']} TEXT")
    allowed = [x for x in can.get("status") or [] if x != t.get("status")]
    if allowed:
        nxt.append(f"Status: phaneris ticket status {t['key']} {'|'.join(allowed)}")
    if nxt:
        lines += ["", *(s.dim(x) for x in nxt)]
    return "\n".join(lines)


def notifications_text(s, d, everything=False):
    items = [n for n in d.get("items") or [] if everything or not n.get("read")]
    head = f"{_n(d.get('unread', 0), 'unread notification')}."
    if not items:
        return head
    rows = [
        [n.get("ticket") or "", ago(n.get("created_at")), ("" if n.get("read") else "new "), n.get("text") or n.get("title") or ""] for n in items
    ]
    return head + "\n" + s.table(rows, ["Ticket", "When", "", "What"], shrink=3) + "\n" + s.dim("Mark them read: phaneris notifications --read-all")


# ------------------------------------------------------------------ support view text


def people_text(s, d):
    rows = [
        [p.get("label") or p.get("display_name") or "", p["username"], p.get("role", ""), p.get("errors_7d", 0), p.get("open_tickets", 0),
         ago(p.get("last_seen_at"))]
        for p in d.get("people") or []
    ]  # fmt: skip
    if not rows:
        return "No one matches."
    return (
        s.table(rows, ["Person", "Username", "Role", "Errors 7d", "Open tickets", "Last seen"], shrink=0)
        + "\n"
        + s.dim("One person: phaneris support USERNAME")
    )


def job_text(job):
    if not job:
        return "no scoring job"
    text = str(job.get("status") or "")
    if job.get("stage"):
        text += f", {job['stage']}"
        if job.get("stage_progress") is not None:
            p = job["stage_progress"]
            text += f" {round(p * 100) if isinstance(p, float) and p <= 1 else p}%"
    if (job.get("attempts") or 0) > 1:
        text += f", attempt {job['attempts']}"
    if job.get("error"):
        text += f": {job['error']}"
    elif job.get("finished_at"):
        text += f", finished {ago(job['finished_at'])}"
    return text


def support_text(s, d):
    p = d["person"]
    lines = [
        s.bold(who(p.get("label") or p.get("display_name"), p["username"])),
        f"{p.get('role')}, {p.get('office_name') or p.get('office') or 'no office'}, {'active' if p.get('active') else 'disabled'}, "
        f"two-step {'on' if p.get('two_step') else 'off'}, last seen {ago(p.get('last_seen_at'))}",
    ]
    err = d.get("errors") or {}
    groups = err.get("groups") or []
    lines += ["", s.bold(f"Errors in the last 7 days ({err.get('total_7d', 0)})")]
    if groups:
        rows = [
            [g.get("count", 0), ago(g.get("last_at")), f"{g.get('method', '')} {g.get('route', '')}".strip(),
             f"{g.get('status', '')}{' ' + g['code'] if g.get('code') else ''}", g.get("message") or ""]
            for g in groups
        ]  # fmt: skip
        lines.append(
            s.table(rows, ["Count", "Last", "Request", "Answer", "Message"], {3: lambda c: s.bad(c) if c.startswith("5") else s.warn(c)}, shrink=4)
        )
    else:
        lines.append("  none")
    tickets = d.get("tickets") or []
    open_ones = [t for t in tickets if t.get("status") in OPEN]
    lines += ["", s.bold(f"Open tickets ({len(open_ones)})")]
    lines.append(ticket_table(s, open_ones) if open_ones else "  none")
    if len(tickets) > len(open_ones):
        lines.append(s.dim(f"  and {len(tickets) - len(open_ones)} resolved or closed (--json lists them)"))
    discs = d.get("disclosures") or []
    lines += ["", s.bold(f"Disclosures ({len(discs)})")]
    if discs:
        rows = [
            [x.get("disclosure_id") or "", x.get("title") or "", ago(x.get("submitted_at"))[:10], x.get("status") or "", job_text(x.get("job"))]
            for x in discs
        ]
        lines.append(s.table(rows, ["Disclosure", "Title", "Submitted", "Status", "Scoring job"], shrink=1))
    else:
        lines.append("  none")
    acts = d.get("activity") or []
    lines += ["", s.bold("Latest activity")]
    for a in acts:
        line = f"  {ago(a.get('at'))}  {who(a.get('actor_label'), a.get('actor'))} {action_label(a.get('action'))}"
        if a.get("target") and a.get("target") != a.get("actor"):
            line += f" for {a['target']}"
        if a.get("via"):
            line += s.dim(f" ({a['via']})")
        lines.append(line)
    if not acts:
        lines.append("  none")
    lines += ["", s.dim(f"As of {ago(d.get('now'))}. Opening this view is recorded in the audit log.")]
    return "\n".join(lines)
