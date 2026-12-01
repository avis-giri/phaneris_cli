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
