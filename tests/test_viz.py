from __future__ import annotations

import json
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from http.server import ThreadingHTTPServer

import pytest

from crm_agent.tools import build_registry
from crm_agent.viz import layout as L
from crm_agent.viz.drawio import build, write_drawio
from crm_agent.viz.live import last_turn, make_handler, write_standalone

BOX = {**{g["id"]: g for g in L.GROUPS}, **{n["id"]: n for n in L.NODES}}


def on_border(pt, b, tol=1):
    x, y = pt
    inside_x, inside_y = b["x"] - tol <= x <= b["x"] + b["w"] + tol, b["y"] - tol <= y <= b["y"] + b["h"] + tol
    on_v = (abs(x - b["x"]) <= tol or abs(x - b["x"] - b["w"]) <= tol) and inside_y
    on_h = (abs(y - b["y"]) <= tol or abs(y - b["y"] - b["h"]) <= tol) and inside_x
    return on_v or on_h


def test_diagram_matches_the_code_base():
    tool_nodes = {n["id"] for n in L.NODES if n.get("tool")}
    assert tool_nodes == {t.name for t in build_registry().all()}, "diagram and tool registry drifted apart"
    assert set(L.TOOL_RESOURCES) == tool_nodes


def test_every_edge_is_anchored_on_its_nodes_and_axis_aligned():
    ids = set()
    for e in L.EDGES:
        assert e["id"] not in ids
        ids.add(e["id"])
        assert e["src"] in BOX and e["dst"] in BOX, e["id"]
        assert on_border(e["a"], BOX[e["src"]]), f"{e['id']}: start is not on {e['src']}"
        assert on_border(e["b"], BOX[e["dst"]]), f"{e['id']}: end is not on {e['dst']}"
        pts = [e["a"], *e["via"], e["b"]]
        for p, q in zip(pts, pts[1:]):
            assert p[0] == q[0] or p[1] == q[1], f"{e['id']}: diagonal segment {p}->{q}"
    for ev in L.TOOL_RESOURCES.values():
        assert set(ev) <= ids


def test_nodes_stay_inside_the_canvas_and_do_not_overlap():
    leaves = [n for n in L.NODES]
    for n in leaves:
        assert n["x"] >= 0 and n["x"] + n["w"] <= L.W and n["y"] >= 0 and n["y"] + n["h"] <= L.H
    for i, a in enumerate(leaves):
        for b in leaves[i + 1:]:
            assert a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"], (a["id"], b["id"])


def test_drawio_file_is_valid_and_animated(tmp_path):
    p = write_drawio(tmp_path / "a.drawio")
    root = ET.parse(p).getroot()
    cells = list(root.iter("mxCell"))
    ids = {c.get("id") for c in cells}
    edges = [c for c in cells if c.get("edge") == "1"]
    assert len(edges) == len(L.EDGES)
    assert all(c.get("source") in ids and c.get("target") in ids for c in edges)
    assert all("flowAnimation=1" in c.get("style") for c in edges)
    assert {n["id"] for n in L.NODES} | {g["id"] for g in L.GROUPS} <= ids


def test_committed_diagram_is_up_to_date():
    """docs/architecture.drawio must be regenerated whenever layout.py changes."""
    from pathlib import Path
    committed = Path(__file__).resolve().parent.parent / "docs" / "architecture.drawio"
    if not committed.exists():
        pytest.skip("run `python -m crm_agent diagram`")
    fresh = ET.tostring(build().getroot(), encoding="unicode")
    assert ET.tostring(ET.parse(committed).getroot(), encoding="unicode") == fresh


def test_standalone_html_embeds_layout(tmp_path):
    html = write_standalone(tmp_path / "x.html").read_text(encoding="utf-8")
    assert '"edges"' in html and "standalone" in html and "__MODE__" not in html and "/*__LAYOUT__*/" not in html


def test_live_server_streams_trace_events_in_real_time(tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps({"kind": "turn_start", "turn": 1, "utterance": "old"}) + "\n", encoding="utf-8")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(trace))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert "Banking CRM Agent" in urllib.request.urlopen(base + "/").read().decode()
        resp = urllib.request.urlopen(base + "/events", timeout=5)
        time.sleep(0.3)
        with trace.open("a", encoding="utf-8") as fh:                       # the agent appends events...
            fh.write(json.dumps({"kind": "step_end", "tool": "score_value", "ms": 1.0}) + "\n")
            fh.flush()
        line = ""
        while not line.startswith("data:"):                                  # ...and the browser receives them
            line = resp.readline().decode().strip()
        assert json.loads(line[5:])["tool"] == "score_value"                 # only new events, not the old one
        assert last_turn(trace)[0]["utterance"] == "old"
        assert json.loads(urllib.request.urlopen(base + "/last_turn").read())[0]["kind"] == "turn_start"
    finally:
        srv.shutdown()
        srv.server_close()


def test_committed_drawio_svg_is_github_ready_and_matches_the_diagram():
    """docs/architecture.drawio.svg is what the README embeds; it must be safe, small, animated and editable."""
    import re
    from pathlib import Path
    svg = Path(__file__).resolve().parent.parent / "docs" / "architecture.drawio.svg"
    assert svg.exists(), "run `python -m crm_agent diagram --export-svg` (needs draw.io desktop)"
    text = svg.read_text(encoding="utf-8")
    assert len(text) < 300_000, "export too heavy - embedded fonts? use --embed-svg-fonts false"
    assert "<script" not in text and "light-dark(" not in text and "data:" not in text
    assert text.count("ge-flow-animation") >= len(L.EDGES)                     # every arrow animates
    root = ET.fromstring(text)
    embedded = ET.fromstring(root.get("content"))                              # the editable copy draw.io embeds

    def shape(tree):
        cells = list(tree.iter("mxCell"))
        return ({c.get("id") for c in cells if c.get("vertex") == "1"},
                {(c.get("source"), c.get("target")) for c in cells if c.get("edge") == "1"})
    assert shape(embedded) == shape(build().getroot()), "re-export the SVG: `python -m crm_agent diagram --export-svg`"
    assert all("flowAnimation=1" in c.get("style") for c in embedded.iter("mxCell") if c.get("edge") == "1")
    assert re.search(r"background:\s*#ffffff", text)                           # readable on GitHub dark mode
