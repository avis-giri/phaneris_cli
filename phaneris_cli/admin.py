"""People management for admins from the terminal: the directory, one person, their limits, sign-outs, office
defaults and presets. The server decides everything (who may call these, what a limit can be) and records every
change; this module only asks and shows.

Reading needs an admin signed in to the Phaneris Admin workspace (phaneris login --office phaneris). Every change also
needs the admin's password and two-step code, asked here without echo (or two lines on standard input with
--password-stdin) and sent with that one request only; nothing is stored.
"""

import getpass
import sys
from urllib.parse import quote, urlencode

from .api import ApiError

ACTION_LABEL = {  # the same words the console uses (src/domain/people.ts)
    "create_user": "created the account",
    "reset_password": "reset the password",
    "set_role": "changed the role",
    "enable_user": "enabled the account",
    "disable_user": "disabled the account",
    "sign_out": "signed out every session",
    "question_credits": "changed the bought questions",
    "question_pack_requested": "asked to buy 100 questions",
    "sign_in": "signed in",
    "sign_in_failed": "failed to sign in",
    "sign_in_refused": "was refused at sign-in",
    "signed_out": "signed out",
    "idle_sign_out": "was signed out after a while without activity",
    "reauth": "confirmed their password",
    "reauth_failed": "failed to confirm their password",
    "password_changed": "changed their password",
    "two_step_enabled": "turned on two-step sign-in",
    "two_step_disabled": "turned off two-step sign-in",
    "two_step_reset": "reset two-step sign-in",
    "session_revoked": "ended a sign-in",
    "cli_login_approved": "signed in to the command line",
    "cli_token_revoked": "ended a command-line sign-in",
    "cli_password_sign_in": "signed in to the command line with a password",
    "policy_changed": "changed limits and permissions",
    "office_policy_changed": "changed an office's defaults",
    "preset_saved": "saved a preset",
    "preset_deleted": "deleted a preset",
    "bulk_apply": "applied limits to several people",
    "bulk_suspend": "suspended several people",
    "bulk_reactivate": "reactivated several people",
    "bulk_sign_out": "signed out several people",
}
FILTERS = ("read_only", "suspended", "restricted", "near_limit", "no_two_step", "inactive_30", "expired", "disabled", "admins")
FILTER_LABEL = {
    "read_only": "Read only",
    "suspended": "Suspended",
    "restricted": "Own limits",
    "near_limit": "Near a limit",
    "no_two_step": "No two-step",
    "inactive_30": "Inactive 30 days",
    "expired": "Access ended",
    "disabled": "Disabled",
    "admins": "Admins",
}
SOURCE = {"site": "site default", "office": "office default", "person": "set for this person", "role": "always on for admins"}
LEVEL = {"full": "Full", "read_only": "Read only", "suspended": "Suspended"}


class AdminFail(Exception):
    def __init__(self, message, hint=None):
        super().__init__(message)
        self.message, self.hint = message, hint


def action_label(a):
    return ACTION_LABEL.get(a, str(a).replace("_", " "))


def who(label, username):
    """'Jane Doe, Aldermoor University (jdoe)': the same order as the console; the username only when it adds something."""
    text = label or username or ""
    return f"{text} ({username})" if username and username not in (text, "terminal") else text


def show_value(kind, value):
    if value is None or value == "" or value == []:
        return {"int_or_none": "no cap", "date": "no end date", "networks": "anywhere"}.get(kind, "not set")
    if kind == "access":
        return LEVEL.get(value, str(value))
    if kind == "bool":
        return "yes" if value else "no"
    if kind == "networks":
        return ", ".join(value) if isinstance(value, list) else str(value)
    if kind == "minutes":
        return f"{value} min"
    return str(value)


def parse_value(text):
    """FIELD=VALUE text into what the server takes. 'default' (or nothing) clears the field so it falls through."""
    t = text.strip()
    low = t.lower()
    if low in ("", "default", "none", "null", "reset"):
        return None
    if low in ("yes", "true", "on"):
        return True
    if low in ("no", "false", "off"):
        return False
    if t.lstrip("-").isdigit():
        return int(t)
    if "/" in t or "," in t or t.count(".") == 3 or ":" in t:  # addresses and ranges
        parts = [p for p in t.replace(",", " ").split() if p]
        if all(any(ch.isdigit() for ch in p) for p in parts):
            return parts
    return low.replace("-", "_") if low in ("read-only", "read_only", "full", "suspended") else t


def parse_assignments(items, resets=()):
    fields = {}
    for item in items or ():
        if "=" not in item:
            raise AdminFail(f"'{item}' is not FIELD=VALUE.", "For example: max_disclosures_per_day=5 access_level=read_only")
        k, v = item.split("=", 1)
        fields[k.strip().replace("-", "_")] = parse_value(v)
    for k in resets or ():
        fields[k.strip().replace("-", "_")] = None
    return fields


def proof(password_stdin=False, stdin=None, ask=getpass.getpass):
    """The admin's password and two-step code for one change. Never an argument, never stored."""
    if password_stdin:
        src = stdin or sys.stdin
        password = src.readline().rstrip("\r\n")
        code = src.readline().strip()
    else:
        if not sys.stdin.isatty():
            raise AdminFail("no terminal to ask for your password.", "Use --password-stdin: the password, then the code, one per line.")
        password = ask("Your password (to confirm the change): ")
        code = ask("Your two-step code: ").strip()
    if not password or not code:
        raise AdminFail("a change needs your password and two-step code.")
    return {"password": password, "code": code}


def call(api, method, path, body=None):
    try:
        return api.call(method, "/admin" + path, body)
    except ApiError as e:
        if e.status == 403 and not e.code:
            raise AdminFail("these commands are for administrators.", "Ask an administrator for what you need.") from None
        if e.code == "admin_workspace_only":
            raise AdminFail(e.message, "Sign in to the admin workspace: phaneris login --office phaneris") from None
        if e.code == "browser_only":
            raise AdminFail(e.message, "Turn on two-step sign-in in the console (Settings), then sign in here again.") from None
        if e.code == "reauth_failed":
            raise AdminFail(e.message, "Nothing was changed. Run the command again.") from None
        if e.code == "self_lockout":
            raise AdminFail(e.message, None) from None
        raise


# ------------------------------------------------------------------ reading


def directory(api, search="", filters=(), sort="name", page=1):
    q = {"search": search or "", "filter": ",".join(filters or ()), "sort": sort or "name", "page": page or 1}
    return call(api, "GET", "/people?" + urlencode(q))


def person(api, username):
    return call(api, "GET", f"/people/{quote(username, safe='')}")


def history(api, username, page=1):
    return call(api, "GET", f"/people/{quote(username, safe='')}/activity?page={int(page)}")


def presets(api):
    return call(api, "GET", "/presets")


def office(api, workspace):
    return call(api, "GET", f"/offices/{quote(workspace, safe='')}/policy")


# ------------------------------------------------------------------ changing


def set_policy(api, username, fields, note, reauth):
    body = {"fields": fields, "reauth": reauth}
    if note is not None:
        body["notes"] = note
    return call(api, "PUT", f"/people/{quote(username, safe='')}/policy", body)


def bulk(api, usernames, action, reauth, fields=None, preset=None):
    body = {"usernames": list(usernames), "action": action, "reauth": reauth}
    if fields is not None:
        body["fields"] = fields
    if preset:
        body["preset"] = preset
    return call(api, "POST", "/people/bulk", body)


def end_sign_in(api, username, kind, sid, reauth):
    return call(api, "POST", f"/people/{quote(username, safe='')}/sessions/{kind}/{int(sid)}/end", {"reauth": reauth})


def set_office(api, workspace, fields, reauth):
    return call(api, "PUT", f"/offices/{quote(workspace, safe='')}/policy", {"fields": fields, "reauth": reauth})


def save_preset(api, name, fields, description, reauth):
    return call(api, "POST", "/presets", {"name": name, "fields": fields, "description": description or "", "reauth": reauth})


def delete_preset(api, name, reauth):
    found = [p for p in presets(api)["presets"] if p["name"].lower() == name.lower()]
    if not found:
        raise AdminFail(f"no preset named {name}.", "See them with: phaneris admin presets")
    return call(api, "DELETE", f"/presets/{found[0]['id']}", {"reauth": reauth})


# ------------------------------------------------------------------ text


def _n(n, noun):
    return f"{n} {noun}{'' if n == 1 else 's'}"


def ago(iso):
    return (iso or "never")[:16].replace("T", " ")


def directory_text(s, d):
    chips = "  ".join(f"{FILTER_LABEL[f]} {d['counts'].get(f, 0)}" for f in FILTERS)
    rows = []
    for r in d["people"]:
        u = r["usage_30d"]
        access = r["status"] + (", near a limit" if r["near_limit"] else "") + ("" if r["two_step"] else ", no 2-step")
        if r["overrides"]:
            access += f", {len(r['overrides'])} own"
        rows.append(
            [
                r.get("label") or r["display_name"],
                r["username"],
                access,
                (r["last_active"] or "never")[:10],
                r["last_ip"] or "",
                f"{u['disclosures']}/{u['disclosure_questions'] + u['graph_questions']}/{u['lookups']}",
            ]
        )
    pages = max(1, -(-d["total"] // d["page_size"]))
    lines = [s.dim(chips), ""]
    if rows:
        color = {2: lambda c: s.bad(c) if c.startswith(("suspended", "disabled", "expired")) else s.warn(c) if "read only" in c or "near" in c else c}
        lines.append(s.table(rows, ["Person", "Username", "Access", "Last active", "Address", "30d D/Q/L"], color, shrink=2))
    else:
        lines.append("No one matches.")
    lines += [
        "",
        s.dim(
            f"{d['total']} {'person' if d['total'] == 1 else 'people'}"
            + (f", page {d['page']} of {pages}" if pages > 1 else "")
            + ".  D/Q/L: disclosures, questions, lookups in 30 days."
        ),
    ]
    return "\n".join(lines)


def event_line(e):
    out = f"{ago(e['at'])}  {who(e.get('actor_label'), e['actor'])} {action_label(e['action'])}"
    if e.get("target") and e["target"] != e["actor"]:
        out += f" for {who(e.get('target_label'), e['target'])}"
    lines = [out]
    detail = e.get("detail") or {}
    if e["action"] == "policy_changed":
        before, after = detail.get("before") or {}, detail.get("after") or {}
        for k in sorted(set(before) | set(after)):
            if before.get(k) != after.get(k):
                lines.append(f"      {k.replace('_', ' ')}: {before.get(k, 'default')} to {after.get(k, 'default')}")
    return lines


def person_text(s, p):
    pr, pol = p["profile"], p["policy"]
    level = pol["effective"]["access_level"]["value"]
    state = "disabled" if not pr["active"] else LEVEL.get(level, level).lower()
    lines = [
        s.bold(who(pr.get("label"), pr["username"])),
        f"{pr['role']}, {state}, two-step {'on' if pr['two_step'] else 'off'}, last active {ago(pr['last_seen_at'] or pr['last_login_at'])}"
        + (f" from {pr['last_ip']}" if pr.get("last_ip") else ""),
        "",
    ]
    summ = pol["summary"]
    lines += [s.good("Can"), *(f"  {x}" for x in summ["can"] or ["nothing"])]
    lines += [s.bad("Cannot"), *(f"  {x}" for x in summ["cannot"] or ["no restrictions"])]
    if summ.get("notes"):
        lines += [s.dim("Also"), *(f"  {x}" for x in summ["notes"])]
    lines += ["", s.bold("Limits and permissions")]
    rows = []
    for k, meta in pol["fields"].items():
        eff = pol["effective"].get(k) or {}
        rows.append([k, show_value(meta["kind"], eff.get("value")), SOURCE.get(eff.get("source"), eff.get("source", ""))])
    lines.append(s.table(rows, ["Field", "Value", "From"], {2: lambda c: s.accent(c) if c.startswith("set for") else s.dim(c)}))
    if pol.get("notes"):
        lines.append(s.dim(f"Why: {pol['notes']}"))
    lines += ["", s.bold(f"Signed in now ({len(p['sessions'])})")]
    if p["sessions"]:
        lines.append(
            s.table(
                [[f"{x['kind']}:{x['id']}", x["device"], x.get("last_ip") or x.get("ip") or "", ago(x["last_active"])] for x in p["sessions"]],
                ["Sign-in", "Device", "Address", "Last active"],
            )
        )
    else:
        lines.append("  nowhere")
    if p["addresses"]:
        lines += ["", s.bold("Addresses used"), *(f"  {a['ip']:<40} {ago(a['last_seen'])}" for a in p["addresses"])]
    days = p["usage"]["days"]
    tot = {k: sum(d[k] for d in days) for k in ("disclosures", "disclosure_questions", "graph_questions", "lookups")}
    lines += [
        "",
        s.bold("Last 30 days"),
        f"  {_n(tot['disclosures'], 'disclosure')} filed, {_n(tot['disclosure_questions'], 'question')} about disclosures, "
        f"{_n(tot['graph_questions'], 'whole-graph question')}, {_n(tot['lookups'], 'graph lookup')}",
    ]
    if p["activity"]["latest"]:
        lines += ["", s.bold("Latest")]
        for e in p["activity"]["latest"]:
            lines += ["  " + x for x in event_line(e)]
        lines.append(s.dim(f"  Full history: phaneris admin user {pr['username']} --history"))
    return "\n".join(lines)


def office_text(s, o):
    rows = [[k, show_value(meta["kind"], o["effective"][k]["value"]), SOURCE.get(o["effective"][k]["source"], "")] for k, meta in o["fields"].items()]
    head = f"{o['office']}: defaults for everyone working here ({o['people']} people have worked here)"
    return head + "\n" + s.table(rows, ["Field", "Value", "From"], {2: lambda c: s.accent(c) if c.startswith("office") else s.dim(c)})


def presets_text(s, d):
    out = []
    for p in d["presets"]:
        meta = d.get("fields") or {}
        body = ", ".join(f"{k}={show_value((meta.get(k) or {}).get('kind', 'int'), v)}" for k, v in p["fields"].items())
        out += [s.bold(p["name"]) + (f"  {s.dim(p['description'])}" if p["description"] else ""), f"  {body or 'changes nothing'}"]
    return "\n".join(out) or "No presets."


def bulk_text(r):
    text = f"Done for {len(r['done'])}: {', '.join(r['done']) or 'no one'}."
    if r["skipped"]:
        text += " Skipped: " + "; ".join(f"{x['username']} ({x['why']})" for x in r["skipped"]) + "."
    return text
