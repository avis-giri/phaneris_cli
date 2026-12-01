"""The knowledge graph read aloud: a record's links grouped by what they mean, in plain words, for people who have never
read a node-link drawing. The same rules and wording as the browser terminal (src/terminal/graphread.ts on the server).

A subgraph around a record (nodes with a depth, edges with a relation) becomes branches: each branch is one way records
link to the record at the centre ("Patents filed on it", "Inventors", "Compared with for FTO risk"), with a sentence
saying what that means, its records nearest first, and for each record the links it has onward. Comparison records (the
links scoring promotes) are kept apart from the record's own links. Standard library only.
"""

import re

KIND_WORDS = {
    "disclosure": ("disclosure", "disclosures"),
    "patent": ("patent", "patents"),
    "person": ("person", "people"),
    "owner": ("owner", "owners"),
    "company": ("company", "companies"),
    "class": ("patent class", "patent classes"),
    "trial": ("clinical trial", "clinical trials"),
    "grant": ("grant or award", "grants and awards"),
    "funding": ("funding round", "funding rounds"),
    "deal": ("deal or exit", "deals and exits"),
    "paper": ("paper", "papers"),
    "topic": ("research field", "research fields"),
    "group": ("comparison group", "comparison groups"),
    "other": ("record", "records"),
}


def kind_word(kind, n=1):
    one, many = KIND_WORDS.get(kind, KIND_WORDS["other"])
    return one if n == 1 else many


def counted(n, kind):
    return f"{n} {kind_word(kind, n)}"


def a_kind(kind):
    w = kind_word(kind)
    return ("an " if w[:1].lower() in "aeiou" else "a ") + w


def cap(s):
    return s[:1].upper() + s[1:]


def short(label, width):
    label = " ".join(str(label or "").split())
    return label if len(label) <= width else label[: max(1, width - 1)] + "…"


# (title, meaning, one, many) seen from the record at the centre: "out" when the centre is where the link starts
PHRASES = {
    "protected_by": (
        1,
        ("Patents filed on it", "Patents that protect this disclosure.", "patent filed on it", "patents filed on it"),
        ("Disclosures it protects", "Disclosures this patent was filed to protect.", "disclosure it protects", "disclosures it protects"),
    ),
    "invented_by": (
        2,
        ("Inventors", "People listed as its inventors.", "inventor", "inventors"),
        ("What they invented", "Patents and disclosures that list this person as an inventor.", "record they invented", "records they invented"),
    ),
    "is_pi": (
        3,
        ("Led by", "The principal investigator of this grant.", "principal investigator", "principal investigators"),
        ("Grants they led", "Grants where this person is the principal investigator.", "grant they led", "grants they led"),
    ),
    "authored_by": (
        3,
        ("Authors", "People who wrote it.", "author", "authors"),
        ("Papers they wrote", "Papers this person wrote.", "paper they wrote", "papers they wrote"),
    ),
    "owned_by": (
        4,
        ("Owned by", "The institution that owns it.", "owner", "owners"),
        ("Disclosures it owns", "Disclosures this institution owns.", "disclosure it owns", "disclosures it owns"),
    ),
    "assigned_to": (
        5,
        ("Assigned to", "Who the rights were assigned to, from patent office records.", "owner on record", "owners on record"),
        ("Assigned to it", "Patents and deals assigned to this owner or company.", "record assigned to it", "records assigned to it"),
    ),
    "same_entity_as": (
        6,
        ("Same organization", "The same organization recorded under another name.", "other name", "other names"),
        ("Same organization", "The same organization recorded under another name.", "other name", "other names"),
    ),
    "challenged_in": (
        6,
        ("Challenges at the patent office", "Proceedings at the patent office that challenged this patent.", "challenge", "challenges"),
        ("Patents it challenged", "Patents challenged in this proceeding.", "patent challenged", "patents challenged"),
    ),
    "funded_by": (
        7,
        ("Funded by", "Grants that funded the work.", "grant", "grants"),
        ("Disclosures it funded", "Disclosures this grant funded.", "disclosure it funded", "disclosures it funded"),
    ),
    "from_funder": (
        8,
        ("Funder", "The agency that gave this grant.", "funder", "funders"),
        ("Grants it gave", "Grants from this agency.", "grant it gave", "grants it gave"),
    ),
    "studied_in": (
        8,
        ("Clinical trials", "Clinical trials that study it.", "clinical trial", "clinical trials"),
        ("Disclosures it studies", "Disclosures this trial studies.", "disclosure it studies", "disclosures it studies"),
    ),
    "sponsored_by": (
        9,
        ("Sponsor", "The company or institution running this trial.", "sponsor", "sponsors"),
        ("Trials it sponsors", "Clinical trials this organization sponsors.", "trial it sponsors", "trials it sponsors"),
    ),
    "regulated_by": (
        9,
        ("FDA records", "FDA records for products from it.", "FDA record", "FDA records"),
        ("Disclosures behind it", "Disclosures linked to this FDA record.", "disclosure", "disclosures"),
    ),
    "issued_by": (
        10,
        ("Company", "The company behind this funding round or exit.", "company", "companies"),
        ("Funding rounds and exits", "Funding rounds and exits filed by this company.", "funding round or exit", "funding rounds and exits"),
    ),
    "progression_of": (
        11,
        ("Follows on from", "An earlier award this one continues.", "earlier award", "earlier awards"),
        ("Followed by", "Later awards that continue this one.", "later award", "later awards"),
    ),
    "described_by": (
        11,
        ("Papers about it", "Papers that describe the work.", "paper about it", "papers about it"),
        ("Disclosures it describes", "Disclosures this paper describes.", "disclosure it describes", "disclosures it describes"),
    ),
    "described_by_topic": (
        12,
        ("Research field", "The research field it was placed in.", "research field", "research fields"),
        ("Disclosures in this field", "Disclosures placed in this research field.", "disclosure in this field", "disclosures in this field"),
    ),
    "in_domain": (
        13,
        ("Disease area", "The disease area used to find comparable clinical trials.", "disease area", "disease areas"),
        ("Disclosures in this disease area", "Disclosures placed in this disease area.", "disclosure in this area", "disclosures in this area"),
    ),
    "published_in": (
        13,
        ("Published in", "The journal it appeared in.", "journal", "journals"),
        ("Papers in this journal", "Papers published in this journal.", "paper", "papers"),
    ),
    "classified_as": (
        14,
        (
            "Classes and groups",
            "The patent classes and comparison groups it belongs to. Phaneris finds comparable records through them.",
            "class or group",
            "classes and groups",
        ),
        ("Records in this class or group", "Records that belong to this class or comparison group.", "record in it", "records in it"),
    ),
}

# the scores comparison records are promoted for: (name, what the records are, order)
METRICS = {
    "fto_risk": ("FTO risk", "The closest patents that could block it.", 1),
    "technical_advantage": ("Technical advantage", "The closest earlier patents, used to judge how new it is.", 2),
    "market_signal": ("Market signal", "Records close to it in its market.", 3),
    "translational_funding": ("Translational funding", "Awards in its grant category.", 4),
    "capital_path": ("Capital path", "Funding rounds, exits and awards close to it.", 5),
    "capital_path.peers": ("Capital path", "Other disclosures compared with it.", 6),
}
COMPARE_NOTE = ("Phaneris compared it with these when scoring; the report lists them under Compared with. Only records dated on or "
                "before the disclosure date are used.")  # fmt: skip


def linkage(relation, out):
    """What a link means seen from one end: `out` when that end is where the link starts. A dict with key, title,
    meaning, one, many, rank and comparison."""
    rel = str(relation or "").strip()
    key = f"{rel}|{'out' if out else 'in'}"
    m = re.match(r"^promoted_in\s*\|\s*(.+)$", rel)
    if m:
        ident = m.group(1).strip()
        name, what, order = METRICS.get(ident, (re.sub(r"[._]", " ", ident), "Records compared with it.", 9))
        base = {"key": key, "rank": 20 + order, "comparison": True}
        if ident == "capital_path.peers":
            if out:
                return {**base, "title": "Peer disclosures for Capital path", "meaning": f"{what} {COMPARE_NOTE}",
                        "one": "peer disclosure for Capital path", "many": "peer disclosures for Capital path"}  # fmt: skip
            return {**base, "title": "Disclosures that compare with it for Capital path",
                    "meaning": "Disclosures that use this one as a peer when scoring Capital path.",
                    "one": "disclosure comparing with it", "many": "disclosures comparing with it"}  # fmt: skip
        if out:
            return {**base, "title": f"Compared with for {name}", "meaning": f"{what} {COMPARE_NOTE}",
                    "one": f"comparison record for {name}", "many": f"comparison records for {name}"}  # fmt: skip
        return {**base, "title": f"Disclosures that compare with it for {name}",
                "meaning": f"Disclosures that use this record as a comparison when scoring {name}.",
                "one": "disclosure comparing with it", "many": "disclosures comparing with it"}  # fmt: skip
    p = PHRASES.get(rel)
    if not p:
        return {"key": "other", "title": "Other links", "meaning": "Records linked to it in other ways.", "one": "other link",
                "many": "other links", "rank": 40, "comparison": False}  # fmt: skip
    rank, o, i = p
    title, meaning, one, many = o if out else i
    return {"key": key, "title": title, "meaning": meaning, "one": one, "many": many, "rank": rank, "comparison": False}


KIND_ORDER = ["disclosure", "patent", "person", "owner", "company", "grant", "funding", "deal", "trial", "paper", "class", "topic", "group", "other"]


def _kind_rank(k):
    return KIND_ORDER.index(k) if k in KIND_ORDER else 99


def _importance(n):
    return (_kind_rank(n["kind"]), -(n.get("degree") or 0), str(n.get("label") or "").lower(), n["id"])


def kinds_of(nodes):
    counts = {}
    for n in nodes:
        counts[n["kind"]] = counts.get(n["kind"], 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], _kind_rank(kv[0])))


def list_words(parts):
    parts = list(parts)
    if len(parts) <= 1:
        return parts[0] if parts else ""
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def kinds_text(kinds):
    return list_words(counted(n, k) for k, n in kinds)


ORG_FILLER = {"the", "of", "and", "inc", "llc", "ltd", "corp", "corporation", "co", "company", "plc", "gmbh", "ag", "sa", "lp", "limited"}


def identity_of(n):
    """Who a record is, so one person or organization stored as several records shows once: people by their name's words
    in any order without initials (Gordon, Evan and EVAN GORDON), organizations by their name without filler words. The
    same rule as the server's search (phaneris_api/facts/tools.py identity)."""
    words = re.findall(r"[a-z0-9]+", str(n.get("label") or "").lower())
    if n["kind"] == "person":
        w = sorted(x for x in words if len(x) > 1)
        return "person:" + " ".join(w) if len(w) >= 2 else None
    if n["kind"] in ("owner", "company"):
        w = [x for x in words if x not in ORG_FILLER]
        return "org:" + " ".join(w) if len("".join(w)) >= 4 else None
    return None


def fold(items):
    """Members (best first) with the same identity folded into the first, their onward links joined."""
    out, at = [], {}
    for m in items:
        key = identity_of(m["node"])
        first = at.get(key) if key else None
        if first is None:
            out.append(m)
            if key:
                at[key] = m
            continue
        first.setdefault("also", []).append(m["node"])
        if "onward" in first and "onward" in m:
            have = {first["node"]["id"], *(o["node"]["id"] for o in first["onward"])}
            first["onward"] = first["onward"] + [o for o in m["onward"] if o["node"]["id"] not in have]
    return out


def also_short(also):
    """'with its patent' or 'also an author record': the short note for a folded record."""
    if not also:
        return ""
    patents = sum(1 for a in also if a.get("kind") == "patent")
    others = [a for a in also if a.get("kind") != "patent"]
    parts = [f"with its patent{'' if patents == 1 else 's'}" if patents else "",
             ("also " + list_words(dict.fromkeys(f"{a['id'].split(':')[0]} record" for a in others))) if others else ""]  # fmt: skip
    return ", ".join(x for x in parts if x)


def fold_patents(members, links):
    """Within one branch, a patent filed on a disclosure in the same branch is the same invention: shown once, as the
    disclosure with its patent noted (a person's inventions list both otherwise)."""
    owner = {}
    for d in (m for m in members if m["node"]["kind"] == "disclosure"):
        for j, rel, out in links.get(d["node"]["id"], []):
            if rel == "protected_by" and out:
                owner[j] = d
    if not owner:
        return members
    out = []
    for m in members:
        d = owner.get(m["node"]["id"]) if m["node"]["kind"] == "patent" else None
        if d is None:
            out.append(m)
            continue
        d.setdefault("also", []).append(m["node"])
        have = {d["node"]["id"], m["node"]["id"], *(o["node"]["id"] for o in d["onward"])}
        d["onward"] = [o for o in d["onward"] if o["node"]["id"] != m["node"]["id"]] + [o for o in m["onward"] if o["node"]["id"] not in have]
    return out


def reach_words(depth):
    """What one or two links out means, in plain words."""
    return "its direct links only" if str(depth) == "1" else "its direct links and the records linked to those"


def _links_of(sub, hidden):
    known = {n["id"] for n in sub["nodes"] if n["kind"] not in hidden}
    out = {}
    for e in sub.get("edges", []):
        a, b = e["from"], e["to"]
        if a == b or a not in known or b not in known:
            continue
        out.setdefault(a, []).append((b, e["relation"], True))
        out.setdefault(b, []).append((a, e["relation"], False))
    return out


def read(sub, hidden=()):
    """The subgraph as branches around its centre (or around an answer's cited records). A dict: center (node or None),
    cited, branches (each a linkage dict plus members and kinds; a member is {node, onward: [{node, link}]}), direct,
    further and summary (sentences)."""
    hidden = set(hidden or ())
    by_id = {n["id"]: n for n in sub.get("nodes", [])}
    links = _links_of(sub, hidden)

    def visible(i):
        return i in by_id and by_id[i]["kind"] not in hidden

    def onward_of(i, skip):
        items = [{"node": by_id[j], "link": linkage(rel, out)} for j, rel, out in links.get(i, []) if j not in skip and visible(j)]
        return fold(sorted(items, key=lambda o: (o["link"]["rank"], _importance(o["node"]))))

    cited = [i for i in (sub.get("cited") or []) if i in by_id]
    if sub.get("cited") and cited:
        skip = set(cited)
        members = fold([{"node": by_id[i], "onward": onward_of(i, skip)} for i in cited if visible(i)])
        ring = {o["node"]["id"] for m in members for o in m["onward"]}
        branch = {"key": "cited", "title": sub.get("list_title") or "Records the answer cited",
                  "meaning": sub.get("list_meaning") or "The records the answer used, with what each of them links to.",
                  "one": "cited record", "many": "cited records", "rank": 0, "comparison": False, "members": members,
                  "kinds": kinds_of([m["node"] for m in members])}  # fmt: skip
        more = (f"{'1 more record links' if len(ring) == 1 else f'{len(ring)} more records link'} to them." if ring
                else "Nothing else in reach links to them.")  # fmt: skip
        return {"center": None, "cited": True, "branches": [branch] if members else [], "direct": len(members), "further": len(ring),
                "summary": [f"{branch['title']}: {kinds_text(branch['kinds'])}.", more]}  # fmt: skip

    center_id = sub.get("center") if sub.get("center") in by_id else (sub["nodes"][0]["id"] if sub.get("nodes") else None)
    if center_id is None:
        return {"center": None, "cited": False, "branches": [], "direct": 0, "further": 0, "summary": []}
    center = by_id[center_id]
    groups, seen = {}, set()
    for j, rel, out in links.get(center_id, []):
        if not visible(j):
            continue
        lk = linkage(rel, out)
        g = groups.setdefault(lk["key"], {**lk, "members": [], "kinds": []})
        if any(m["node"]["id"] == j for m in g["members"]):
            continue
        g["members"].append({"node": by_id[j], "onward": onward_of(j, {center_id})})
        seen.add(j)
    branches = []
    for g in groups.values():
        g["members"] = fold_patents(fold(sorted(g["members"], key=lambda m: _importance(m["node"]))), links)
        g["kinds"] = kinds_of([m["node"] for m in g["members"]])
        branches.append(g)
    branches.sort(key=lambda b: (b["rank"], b["title"]))
    direct = len({m["node"]["id"] for b in branches for m in b["members"]})
    further = sum(1 for n in sub["nodes"] if n["id"] != center_id and n["id"] not in seen and visible(n["id"]))
    return {"center": center, "cited": False, "branches": branches, "direct": direct, "further": further,
            "summary": _summarize(center, branches, further)}  # fmt: skip


def _summarize(center, branches, further):
    direct = len({m["node"]["id"] for b in branches for m in b["members"]})
    first = f"{cap(a_kind(center['kind']))}. {'1 record links' if direct == 1 else f'{direct} records link'} to it directly"
    out = [first + (f", and {further} more are one step further out." if further else ".")]
    own = [b for b in branches if not b["comparison"]]
    compared = [b for b in branches if b["comparison"]]
    if own:
        out.append("Its own links: " + list_words(f"{len(b['members'])} {b['one'] if len(b['members']) == 1 else b['many']}" for b in own) + ".")
    if compared:
        n = len({m["node"]["id"] for b in compared for m in b["members"]})
        scores = list(dict.fromkeys(re.sub(r"^.* for ", "", b["title"]) for b in compared))
        out.append(f"{'1 record was' if n == 1 else f'{n} records were'} compared with it when scoring {list_words(scores)}; "
                   "these come from scoring, not from its own record.")  # fmt: skip
    return out


# ------------------------------------------------------------------ the map as rows (the window walks these)


def branch_key(b):
    return f"b:{b['key']}"


def member_key(b, m):
    return f"m:{b['key']}:{m['node']['id']}"


def rows(reading, open_keys, per=12, all_keys=(), onward_max=12):
    """The rows shown: dicts with type (center, branch, member, onward, more) and key. Open branches list their records
    (at most `per` unless the branch is in `all_keys`), open records their onward links."""
    out = []
    if reading["center"]:
        out.append({"type": "center", "key": "center", "node": reading["center"]})
    for b in reading["branches"]:
        bk = branch_key(b)
        is_open = bk in open_keys
        out.append({"type": "branch", "key": bk, "branch": b, "open": is_open})
        if not is_open:
            continue
        limit = len(b["members"]) if bk in all_keys else per
        for m in b["members"][:limit]:
            mk = member_key(b, m)
            m_open = mk in open_keys and bool(m["onward"])
            out.append({"type": "member", "key": mk, "branch": b, "member": m, "open": m_open})
            if m_open:
                for o in m["onward"][:onward_max]:
                    out.append({"type": "onward", "key": f"{mk}>{o['node']['id']}", "parent": m, "branch": b, "onward": o})
        if len(b["members"]) > limit:
            out.append({"type": "more", "key": f"{bk}:more", "branch": b, "left": len(b["members"]) - limit})
    return out


def first_open(reading):
    """The branches open at first: the record's own links; the comparison branches wait to be opened."""
    own = [b for b in reading["branches"] if not b["comparison"]]
    return {branch_key(b) for b in (own or reading["branches"][:1])}


def row_node(r):
    if not r:
        return None
    return {"center": lambda: r["node"], "member": lambda: r["member"]["node"], "onward": lambda: r["onward"]["node"]}.get(r["type"], lambda: None)()


def onward_text(m):
    return kinds_text(kinds_of([o["node"] for o in m["onward"]]))


def explain(r, reading):
    """The guide for a row: (heading, sentences, what to do next)."""
    if not r:
        return "", [], []
    centre = short(reading["center"]["label"], 60) if reading["center"] else "the cited records"
    if r["type"] == "center":
        n = r["node"]
        return (n["label"], [f"{cap(a_kind(n['kind']))}, {n['id']}.", *reading["summary"][1:], "Each branch below is one way records link to it."],
                ["Down arrow to walk the branches", "Right to open one", "d for its profile"])  # fmt: skip
    if r["type"] == "branch":
        b = r["branch"]
        return (f"{b['title']} ({len(b['members'])})", [b["meaning"], cap(kinds_text(b["kinds"])) + "."],
                ["Down arrow to its records", "Left to close it"] if r["open"] else ["Right or Enter to open it"])  # fmt: skip
    if r["type"] == "more":
        return (f"{r['left']} more in {r['branch']['title']}", ["Only the first records of a branch are listed, nearest and best connected first."],
                ["Enter to list them all"])  # fmt: skip
    n = row_node(r)
    if r["type"] == "member":
        how = cap(r["branch"]["one"]) + ("" if reading["cited"] else f" ({centre})") + "."
        onward = [f"It links on to {onward_text(r['member'])}."] if r["member"]["onward"] else ["Nothing else in this map links to it."]
    else:
        how = f"Linked to {short(r['parent']['node']['label'], 50)}: {r['onward']['link']['one']}."
        onward = []
    also = (r["member"] if r["type"] == "member" else r["onward"]).get("also") or []
    patents = [a for a in also if a.get("kind") == "patent"]
    others = [a for a in also if a.get("kind") != "patent"]
    if patents:
        which = list_words(f"{short(a['label'], 50)} ({a['id']})" for a in patents)
        how += f"\nShown with {'its patent' if len(patents) == 1 else 'its patents'} {which}, filed to protect it: one invention, listed once."
    if others:
        how += "\nAlso in the graph as " + list_words(f"{a['id'].split(':')[0]} record {a['id']}" for a in others) + "; shown once here."
    nxt = ["Enter puts it at the centre"] + (["Right shows its links"] if r["type"] == "member" and r["member"]["onward"] else [])
    nxt += ["d its profile"] + (["s its scores"] if n["kind"] == "disclosure" else [])
    return n["label"], [f"{cap(a_kind(n['kind']))}, {n['id']}.", *how.split("\n"), *onward], nxt


# ------------------------------------------------------------------ a record's profile


TYPE_WORDS = {"inventor": "inventor", "author": "author", "asset": "disclosure", "assignee": "owner", "institution": "owner",
              "cpc_class_pivot": "patent class", "cached_award": "grant or award", "cached_topic": "paper", "offering": "funding round",
              "exit": "exit"}  # fmt: skip


def profile_text(p):
    """A record's profile (the API's /graph/profile) as Rich text for the window: the facts the graph holds, what it
    does not record, its history and who and what it links to."""
    from rich.text import Text

    out = []
    for f in p.get("facts") or []:
        out.append(Text.assemble((f"{f['label']}: ", "dim"), str(f["value"])))
    if p.get("not_recorded"):
        out.append(Text(f"Not in the graph for this record: {', '.join(p['not_recorded'])}.", style="dim"))
    items = ((p.get("timeline") or {}).get("items")) or []
    if items:
        out += [Text(""), Text("History", style="bold")]
        for t in items:
            later = " (after the disclosure date)" if t.get("hindsight") else ""
            out.append(Text.assemble((f"{t['date']}  ", "dim"), t["what"], (later, "dim")))
    for sec in p.get("sections") or []:
        out += [Text(""), Text.assemble((sec["title"], "bold"), (f"  {sec['total']}", "dim"))]
        for it in sec["items"]:
            extra = ", ".join(x for x in (it.get("date"), it.get("note")) if x)
            out.append(Text.assemble("  ", it["name"], (f"  {extra}" if extra else "", "dim")))
        if sec["total"] > len(sec["items"]):
            out.append(Text(f"  and {sec['total'] - len(sec['items'])} more", style="dim"))
    also = p.get("also_seen") or []
    if also:
        words = list_words(f"{TYPE_WORDS.get(a.get('type'), a.get('type'))} record {a.get('name') or a['id']}" for a in also)
        out += [Text(""), Text(f"Also in the graph as {words}.", style="dim")]
    return Text("\n").join(out) if out else Text("No more details are recorded.", style="dim")
