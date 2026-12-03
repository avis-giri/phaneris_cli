"""Reading and packing a graph export for phaneris push-graph: pieces under the size limit, the same graph back when
joined, the same hash every time, and the held fields kept apart."""

import gzip
import json

import pytest

from phaneris_cli import graphfile

GRAPHML = """<?xml version='1.0' encoding='utf-8'?>
<graphml xmlns="http://graphml.graphdrawing.org/xmlns">
<key id="d0" for="node" attr.name="type" attr.type="string"/>
<key id="d1" for="node" attr.name="title" attr.type="string"/>
<key id="d2" for="node" attr.name="claims_text" attr.type="string"/>
<key id="d5" for="edge" attr.name="relation" attr.type="string"/>
<graph edgedefault="directed">
{nodes}
{edges}
</graph></graphml>"""


def export(tmp_path, n=300):
    nodes = "\n".join(
        f'<node id="pat:{i}"><data key="d0">patent</data><data key="d1">Patent {i} {"x" * 200}</data>'
        f"<data key=\"d2\">['1. A claim number {i}.']</data></node>"
        for i in range(n)
    )
    edges = "\n".join(f'<edge source="pat:{i}" target="pat:{i + 1}"><data key="d5">cites</data></edge>' for i in range(n - 1))
    path = tmp_path / "g.graphml"
    path.write_text(GRAPHML.format(nodes=nodes, edges=edges + '\n<edge source="pat:0" target="gone"><data key="d5">cites</data></edge>'))
    return path


def joined(pieces):
    graph = {"nodes": {}, "edges": []}
    for line in gzip.decompress(b"".join(pieces)).split(b"\n"):
        if line.strip():
            part = json.loads(line)
            graph["nodes"].update(part.pop("nodes", {}))
            graph["edges"].extend(part.pop("edges", []))
            graph.update(part)
    return graph


def test_pieces_fit_the_limit_and_join_back_into_the_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(graphfile, "TARGET", 20_000)
    monkeypatch.setattr(graphfile, "NODES_PER_LINE", 20)
    decl, gp, dp, summary = graphfile.pack(export(tmp_path), limit=6_000, note="test")
    assert len(gp) > 1 and all(len(p) <= 6_000 for p in gp + dp)
    g = joined(gp)
    assert len(g["nodes"]) == 300 and len(g["edges"]) == 300 and g["details"] == decl["graph_sha"]
    assert "claims_text" not in g["nodes"]["pat:0"] and g["nodes"]["pat:0"]["_held"] == ["claims_text"]
    rows = [r for p in dp for r in json.loads(gzip.decompress(p))]
    assert len(rows) == decl["details_rows"] == 300 and rows[0][1] == "claims_text"
    assert decl["counts"]["nodes"] == 300 and decl["counts"]["patents"] == 300 and summary["loose_edges"] == 1
    again = graphfile.pack(export(tmp_path), limit=6_000)[0]
    assert again["graph_sha"] == decl["graph_sha"] and again["pack_sha"] == decl["pack_sha"]  # the same file, the same bytes


def test_a_graph_the_server_would_refuse_is_stopped_here(tmp_path):
    path = tmp_path / "empty.graphml"
    path.write_text(GRAPHML.format(nodes="", edges=""))
    with pytest.raises(ValueError, match="no nodes"):
        graphfile.pack(path, limit=3_500_000)
