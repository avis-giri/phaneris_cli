"""Reading a knowledge graph export on this computer and packing it for `phaneris push-graph`. Standard library only.

The reading and the hash are the same as the server's own loader (phaneris_api/facts/graph_formats.py in the host
repository), so a graph uploaded from here and one loaded by an admin get the same hash. Keep the two in step.

Packing: the graph without its bulky fields becomes lines of JSON (the details hash, then nodes a few hundred at a
time, then edges), grouped into gzip pieces of at most `limit` bytes; the bulky fields (sources, claim and description
texts) become gzip pieces of [node id, field, value] rows. The server checks each piece as it arrives and the joined
whole inside its database, so it never has to read the graph back.
"""

import ast
import gzip
import hashlib
import html
import json
import xml.etree.ElementTree as ET

GRAPHML_NS = {"g": "http://graphml.graphdrawing.org/xmlns"}
VIS_PREFIX_TYPES = {
    "pat": "patent",
    "author": "inventor",
    "inventor": "inventor",
    "cpc": "cpc_class_pivot",
    "assignee": "assignee",
    "institution": "institution",
}
HELD_FIELDS = ("sources", "claims_text", "description_text")
FORMAT = 1
NODES_PER_LINE = 500
EDGES_PER_LINE = 2000
TARGET = 10_000_000  # unpacked bytes per piece to start from; halved until the packed piece fits


def _parse_value(v):
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            pass
        try:
            return ast.literal_eval(v)
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return v
    return v


def _vis_type(node_id):
    prefix = node_id.split(":", 1)[0] if ":" in node_id else ""
    if prefix in VIS_PREFIX_TYPES:
        return VIS_PREFIX_TYPES[prefix]
    if node_id.startswith("T-"):
        return "asset"
    return prefix or "unknown"


def read_graphml(path):
    root = ET.parse(path).getroot()  # noqa: S314  the person's own pipeline export
    keys = {k.get("id"): k.get("attr.name") for k in root.findall("g:key", GRAPHML_NS)}
    graph = root.find("g:graph", GRAPHML_NS)
    nodes, edges = {}, []
    for n in graph.findall("g:node", GRAPHML_NS):
        fields = {keys[d.get("key")]: _parse_value(d.text) for d in n.findall("g:data", GRAPHML_NS)}
        fields["_type"] = str(fields.get("type") or fields.get("node_type") or "unknown").lower()
        nodes[n.get("id")] = fields
    for e in graph.findall("g:edge", GRAPHML_NS):
        fields = {keys[d.get("key")]: _parse_value(d.text) for d in e.findall("g:data", GRAPHML_NS)}
        relation = fields.pop("relation", None) or "linked"
        edges.append({"from": e.get("source"), "to": e.get("target"), "relation": relation, **fields})
    return {"nodes": nodes, "edges": edges}


def read_vis_json(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    nodes, edges = {}, []
    for n in data["nodes"]:
        fields = json.loads(html.unescape(n["full_json"])) if n.get("full_json") else {}
        fields["_type"] = _vis_type(n["id"])
        nodes[n["id"]] = fields
    for e in data["edges"]:
        edges.append({"from": e["from"], "to": e["to"], "relation": e.get("label") or e.get("title") or "linked"})
    return {"nodes": nodes, "edges": edges}


def read_graph(path):
    path = str(path)
    return read_graphml(path) if path.endswith((".graphml", ".xml")) else read_vis_json(path)


def split_details(graph):
    """The graph without its bulky fields, the hash that keys them, and the held rows (node id, field, JSON text)."""
    rows = []
    for node_id, fields in graph["nodes"].items():
        held = [k for k in HELD_FIELDS if fields.get(k) not in (None, "", [], {})]
        for k in held:
            rows.append((node_id, k, json.dumps(fields.pop(k), ensure_ascii=False, default=str)))
        for k in HELD_FIELDS:
            fields.pop(k, None)
        if held:
            fields["_held"] = held
    digest = hashlib.sha256()
    for r in rows:
        digest.update("\x1f".join(r).encode())
    digest.update(json.dumps(graph, sort_keys=True, default=str).encode())
    sha = digest.hexdigest()
    graph["details"] = sha
    return graph, sha, rows


def check(graph):
    """Problems that would stop the server taking the graph, and edges that point at no node (allowed, counted)."""
    problems = []
    if not graph["nodes"]:
        problems.append("the graph has no nodes")
    untyped = [k for k, f in graph["nodes"].items() if not isinstance(f.get("_type"), str) or not k or len(k) > 400]
    if untyped:
        problems.append(f"{len(untyped)} nodes have no type or an id longer than 400 characters (first: {untyped[0][:60]})")
    bad = [e for e in graph["edges"] if not all(isinstance(e.get(x), str) and e.get(x) for x in ("from", "to", "relation"))]
    if bad:
        problems.append(f"{len(bad)} edges have no from, to or relation")
    loose = sum(1 for e in graph["edges"] if e.get("from") not in graph["nodes"] or e.get("to") not in graph["nodes"])
    return problems, loose


def counts(graph):
    by = {}
    for f in graph["nodes"].values():
        by[f["_type"]] = by.get(f["_type"], 0) + 1
    return {"nodes": len(graph["nodes"]), "edges": len(graph["edges"]), "disclosures": by.get("asset", 0),
            "patents": by.get("patent", 0), "inventors": by.get("inventor", 0)}  # fmt: skip


def _gz(data):
    return gzip.compress(data, 9, mtime=0)


def _fit(chunks, join, limit):
    """Group encoded chunks into gzip pieces of at most `limit` bytes, starting from TARGET unpacked bytes a piece and
    splitting any piece that packs too large."""
    groups, cur, size = [], [], 0
    for c in chunks:
        if cur and size + len(c) > TARGET:
            groups.append(cur)
            cur, size = [], 0
        cur.append(c)
        size += len(c)
    if cur:
        groups.append(cur)
    pieces = []
    while groups:
        g = groups.pop(0)
        packed = _gz(join(g))
        if len(packed) <= limit:
            pieces.append(packed)
        elif len(g) > 1:
            half = len(g) // 2
            groups[:0] = [g[:half], g[half:]]
        else:
            raise ValueError(f"one part of the graph packs to {len(packed):,} bytes, more than the {limit:,} allowed per piece")
    return pieces


def pack(path, limit, name="phaneron", note=""):
    """Read and pack a graph export. Returns (declaration for the server, graph pieces, details pieces, summary)."""
    graph = read_graph(path)
    light, sha, rows = split_details(graph)
    problems, loose = check(light)
    if problems:
        raise ValueError("; ".join(problems))
    items = list(light["nodes"].items())
    lines = [{"details": sha}]
    lines += [{"nodes": dict(items[i : i + NODES_PER_LINE])} for i in range(0, len(items), NODES_PER_LINE)]
    lines += [{"edges": light["edges"][i : i + EDGES_PER_LINE]} for i in range(0, len(light["edges"]), EDGES_PER_LINE)]
    encoded = [(json.dumps(x, ensure_ascii=False, default=str, separators=(",", ":")) + "\n").encode() for x in lines]
    graph_pieces = _fit(encoded, b"".join, limit)
    row_chunks = [json.dumps(list(r), ensure_ascii=False).encode() for r in rows]
    details_pieces = _fit(row_chunks, lambda g: b"[" + b",".join(g) + b"]", limit) if rows else []
    whole = b"".join(graph_pieces)
    declaration = {
        "format": FORMAT,
        "name": name,
        "graph_sha": sha,
        "pack_sha": hashlib.sha256(whole).hexdigest(),
        "graph_parts": [{"sha256": hashlib.sha256(p).hexdigest(), "bytes": len(p)} for p in graph_pieces],
        "details_parts": [{"sha256": hashlib.sha256(p).hexdigest(), "bytes": len(p)} for p in details_pieces],
        "details_rows": len(rows),
        "counts": counts(light),
        "note": note,
    }
    summary = {"loose_edges": loose, "graph_bytes": len(whole), "details_bytes": sum(len(p) for p in details_pieces)}
    return declaration, graph_pieces, details_pieces, summary
