"""The graph in plain words: the same branches, sentences and rows as the browser terminal (graphread.ts)."""

import pytest

from phaneris_cli import graphread as gr


def disclosure_graph():
    def n(i, kind, label, depth, degree=1):
        return {"id": i, "kind": kind, "label": label, "depth": depth, "degree": degree}

    return {
        "center": "T-1",
        "depth": 2,
        "nodes": [n("T-1", "disclosure", "Brain imaging device", 0, 6), n("pat:1", "patent", "Neuromodulation devices", 1, 3),
                  n("pat:2", "patent", "Imaging methods", 1, 2), n("inv:a", "person", "Dosenbach, Nico", 1, 4),
                  n("institution:w", "owner", "Washington University in St. Louis", 1, 900), n("pat:9", "patent", "A competitor patent", 1, 2),
                  n("inv:b", "person", "Gordon, Evan", 2, 2), n("cpc:A61B", "class", "Patent class A61B: Diagnosis", 2, 40)],
        "edges": [{"from": "T-1", "to": "pat:1", "relation": "protected_by"}, {"from": "T-1", "to": "pat:2", "relation": "protected_by"},
                  {"from": "T-1", "to": "inv:a", "relation": "invented_by"}, {"from": "T-1", "to": "institution:w", "relation": "owned_by"},
                  {"from": "T-1", "to": "pat:9", "relation": "promoted_in | fto_risk"}, {"from": "pat:1", "to": "inv:a", "relation": "invented_by"},
                  {"from": "pat:1", "to": "inv:b", "relation": "invented_by"}, {"from": "pat:1", "to": "cpc:A61B", "relation": "classified_as"},
                  {"from": "pat:9", "to": "cpc:A61B", "relation": "classified_as"}],
    }  # fmt: skip


def test_every_link_is_named_from_the_side_it_is_read_never_with_its_internal_name():
    assert gr.linkage("protected_by", True)["title"] == "Patents filed on it"
    assert gr.linkage("protected_by", False)["title"] == "Disclosures it protects"
    assert gr.linkage("promoted_in | fto_risk", True)["title"] == "Compared with for FTO risk"
    assert gr.linkage("promoted_in | capital_path.peers", True)["title"] == "Peer disclosures for Capital path"
    assert gr.linkage("promoted_in | market_signal", False)["title"] == "Disclosures that compare with it for Market signal"
    assert gr.linkage("weird_new_relation", True)["title"] == "Other links"
    for rel in [*gr.PHRASES, "promoted_in | fto_risk", "weird_new_relation"]:
        for out in (True, False):
            lk = gr.linkage(rel, out)
            words = " ".join(lk[k] for k in ("title", "meaning", "one", "many"))
            assert "_" not in words and "promoted_in" not in words and "—" not in words, (rel, out)


def test_branches_own_links_first_then_comparisons_with_onward_links():
    r = gr.read(disclosure_graph())
    assert r["center"]["id"] == "T-1" and (r["direct"], r["further"]) == (5, 2)
    assert [b["title"] for b in r["branches"]] == ["Patents filed on it", "Inventors", "Owned by", "Compared with for FTO risk"]
    patents = r["branches"][0]
    assert [m["node"]["id"] for m in patents["members"]] == ["pat:1", "pat:2"]
    assert [f"{o['link']['title']}: {o['node']['id']}" for o in patents["members"][0]["onward"]] == [
        "Inventors: inv:a", "Inventors: inv:b", "Classes and groups: cpc:A61B"]  # fmt: skip
    assert r["summary"][0] == "A disclosure. 5 records link to it directly, and 2 more are one step further out."
    assert r["summary"][1] == "Its own links: 2 patents filed on it, 1 inventor and 1 owner."
    assert r["summary"][2].startswith("1 record was compared with it when scoring FTO risk; these come from scoring")


def test_a_hidden_kind_leaves_every_branch():
    assert [b["title"] for b in gr.read(disclosure_graph(), {"patent"})["branches"]] == ["Inventors", "Owned by"]


def test_an_answers_cited_records_read_as_one_list():
    r = gr.read({**disclosure_graph(), "center": None, "cited": ["pat:1", "inv:a"]})
    assert r["cited"] and [b["title"] for b in r["branches"]] == ["Records the answer cited"]
    assert r["summary"][0] == "Records the answer cited: 1 patent and 1 person."


@pytest.mark.parametrize("per", [12, 1])
def test_rows_and_the_guide(per):
    r = gr.read(disclosure_graph())
    open_keys = gr.first_open(r)
    assert [x["type"] for x in gr.rows(r, open_keys)] == ["center", "branch", "member", "member", "branch", "member", "branch", "member", "branch"]
    patents = r["branches"][0]
    open_keys.add(gr.member_key(patents, patents["members"][0]))
    rows = gr.rows(r, open_keys, per=per)
    assert len([x for x in rows if x["type"] == "onward"]) == 3
    assert [x["left"] for x in rows if x["type"] == "more"] == ([1] if per == 1 else [])
    head, lines, nxt = gr.explain(next(x for x in rows if x["type"] == "member"), r)
    assert head == "Neuromodulation devices" and "A patent, pat:1." in lines and "It links on to 2 people and 1 patent class." in lines
    assert nxt[0] == "Enter puts it at the centre"


def test_one_person_stored_as_an_inventor_and_an_author_shows_once():
    sub = disclosure_graph()
    sub["nodes"] += [{"id": "author:EVAN GORDON", "kind": "person", "label": "EVAN GORDON", "depth": 1, "degree": 1},
                     {"id": "inv:c", "kind": "person", "label": "Gordon, Evan", "depth": 1, "degree": 3}]  # fmt: skip
    sub["edges"] += [
        {"from": "T-1", "to": "author:EVAN GORDON", "relation": "invented_by"},
        {"from": "T-1", "to": "inv:c", "relation": "invented_by"},
    ]
    r = gr.read(sub)
    inventors = next(b for b in r["branches"] if b["title"] == "Inventors")
    assert [m["node"]["id"] for m in inventors["members"]] == ["inv:a", "inv:c"]
    assert [a["id"] for a in inventors["members"][1]["also"]] == ["author:EVAN GORDON"] and "2 inventors" in r["summary"][1]
    row = next(x for x in gr.rows(r, {gr.branch_key(inventors)}) if x["key"].endswith(":inv:c"))
    assert "Also in the graph as author record author:EVAN GORDON; shown once here." in gr.explain(row, r)[1]
    assert gr.also_short(inventors["members"][1]["also"]) == "also author record"


def test_a_merged_search_record_says_where_else_it_was_seen():
    from phaneris_cli import term

    h = {"id": "inventor:1", "also_seen": [{"id": "author:EVAN GORDON", "why": "the same name, as author"},
                                           {"id": "inventor:1", "why": "the same record in the demo graph"}]}  # fmt: skip
    assert term.also_seen(h) == "as author (author:EVAN GORDON), in the demo graph"


def test_a_profile_reads_as_text_and_names_what_is_not_recorded():
    p = {"id": "pat:1", "type": "patent", "name": "Neuromodulation", "facts": [{"label": "Claims", "value": "20"}],
         "not_recorded": [],
         "timeline": {"items": [{"date": "2018-03-02", "what": "filed"}, {"date": "2021-07-06", "what": "granted", "hindsight": True}]},
         "sections": [{"title": "Inventors", "total": 13, "items": [{"id": "inventor:1", "name": "Gordon, Evan"}]}],
         "also_seen": []}  # fmt: skip
    text = gr.profile_text(p).plain
    assert "Claims: 20" in text and "2018-03-02  filed" in text and "granted (after the disclosure date)" in text
    assert "Inventors  13" in text and "and 12 more" in text
    person = {"id": "inventor:1", "type": "inventor", "name": "Gordon, Evan", "facts": [], "not_recorded": ["h-index", "Affiliations"],
              "timeline": None, "sections": [], "also_seen": [{"id": "author:EVAN GORDON", "type": "author", "name": "EVAN GORDON"}]}  # fmt: skip
    text = gr.profile_text(person).plain
    assert "Not in the graph for this record: h-index, Affiliations." in text and "Also in the graph as author record EVAN GORDON." in text


def test_a_persons_invention_shows_once_with_its_patent_noted():
    def n(i, kind, label, depth=1):
        return {"id": i, "kind": kind, "label": label, "depth": depth, "degree": 2}

    sub = {"center": "inv:p", "depth": 2,
           "nodes": [n("inv:p", "person", "Patti, Gary", 0), n("T-9", "disclosure", "Compositions for tumor treatment"),
                     n("pat:9", "patent", "COMPOSITIONS FOR TUMOR TREATMENT"), n("T-8", "disclosure", "Scalable metabolomic workflow")],
           "edges": [{"from": "T-9", "to": "inv:p", "relation": "invented_by"}, {"from": "pat:9", "to": "inv:p", "relation": "invented_by"},
                     {"from": "T-8", "to": "inv:p", "relation": "invented_by"},
                     {"from": "T-9", "to": "pat:9", "relation": "protected_by"}]}  # fmt: skip
    r = gr.read(sub)
    inventions = r["branches"][0]
    assert inventions["title"] == "What they invented" and [m["node"]["id"] for m in inventions["members"]] == ["T-9", "T-8"]
    assert gr.also_short(inventions["members"][0]["also"]) == "with its patent"
    row = next(x for x in gr.rows(r, {gr.branch_key(inventions)}) if x["key"].endswith(":T-9"))
    assert any("Shown with its patent COMPOSITIONS FOR TUMOR TREATMENT (pat:9)" in x for x in gr.explain(row, r)[1])
    assert gr.reach_words(1) == "its direct links only"
