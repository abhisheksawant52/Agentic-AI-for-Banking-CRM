"""Generate docs/architecture.drawio from viz/layout.py.

Edges carry `flowAnimation=1`, so draw.io (desktop and app.diagrams.net) plays the arrows as
moving dashes. Required flows use long dashes; optional ones (LLM) use short pink dots.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from . import layout as L

_BOX = {**{g["id"]: g for g in L.GROUPS}, **{n["id"]: n for n in L.NODES}}


def _frac(box: dict[str, Any], pt: tuple[int, int]) -> tuple[float, float]:
    fx = min(1.0, max(0.0, (pt[0] - box["x"]) / box["w"]))
    fy = min(1.0, max(0.0, (pt[1] - box["y"]) / box["h"]))
    return round(fx, 4), round(fy, 4)


def _cell(root: ET.Element, id_: str, value: str, style: str, x: float, y: float, w: float, h: float) -> None:
    c = ET.SubElement(root, "mxCell", id=id_, value=value, style=style, vertex="1", parent="1")
    ET.SubElement(c, "mxGeometry", {"x": str(x), "y": str(y), "width": str(w), "height": str(h), "as": "geometry"})


def build() -> ET.ElementTree:
    mxfile = ET.Element("mxfile", host="app.diagrams.net", agent="crm_agent.viz", version="24.7.0")
    diagram = ET.SubElement(mxfile, "diagram", id="crm-agent-architecture", name="Architecture")
    model = ET.SubElement(diagram, "mxGraphModel", dx="1500", dy="800", grid="1", gridSize="10", guides="1",
                          tooltips="1", connect="1", arrows="1", fold="1", page="1", pageScale="1",
                          pageWidth=str(L.W + 100), pageHeight=str(L.H + 100), math="0", shadow="0",
                          background="#ffffff")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")

    _cell(root, "title", "<b style='font-size:18px'>Banking CRM Agent - architecture</b><br>"
          "<font style='font-size:11px' color='#555555'>Animated arrows show control and data flow. "
          "Dashed pink = optional LLM path (system degrades to offline mode).</font>",
          "text;html=1;align=left;verticalAlign=top;whiteSpace=wrap;", 470, 14, 570, 60)

    for g in L.GROUPS:
        style = (f"rounded=1;arcSize=2;whiteSpace=wrap;html=1;fillColor={L.GROUP_FILL[g['style']]};"
                 "strokeColor=#b8c2cc;dashed=0;verticalAlign=top;align=left;spacingLeft=12;spacingTop=4;"
                 "fontStyle=1;fontSize=12;fontColor=#37474f;")
        _cell(root, g["id"], g["label"], style, g["x"], g["y"], g["w"], g["h"])

    for n in L.NODES:
        fill, stroke = L.PALETTE[n["kind"]]
        small = n["h"] <= 56
        sub = f"<br><font style='font-size:{9 if small else 10}px' color='#555555'>{n['sub']}</font>" if n["sub"] else ""
        value = f"<b style='font-size:{11 if small else 12}px'>{n['label']}</b>{sub}"
        shape = "shape=cylinder3;boundedLbl=1;size=8;" if n["id"] in ("db",) else "rounded=1;arcSize=12;"
        style = (f"{shape}whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};strokeWidth=2;"
                 "fontColor=#222222;shadow=0;")
        _cell(root, n["id"], value, style, n["x"], n["y"], n["w"], n["h"])

    for e in L.EDGES:
        src, dst = _BOX[e["src"]], _BOX[e["dst"]]
        ex, ey = _frac(src, e["a"])
        nx, ny = _frac(dst, e["b"])
        optional = e["dashed"]
        color = "#d6336c" if optional else L.PALETTE.get(src.get("kind", "orch"), L.PALETTE["orch"])[1]
        if src["id"].startswith("g_"):
            color = "#d6336c" if optional else "#2f9e5b"
        style = ("edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;jettySize=auto;orthogonalLoop=1;"
                 f"exitX={ex};exitY={ey};exitDx=0;exitDy=0;entryX={nx};entryY={ny};entryDx=0;entryDy=0;"
                 f"strokeWidth=2;strokeColor={color};endArrow=block;endFill=1;"
                 + ("startArrow=block;startFill=1;" if e["both"] else "")
                 + ("dashed=1;dashPattern=2 6;" if optional else "dashed=1;dashPattern=10 5;")
                 + "flowAnimation=1;fontSize=10;fontColor=#333333;labelBackgroundColor=#ffffff;")
        c = ET.SubElement(root, "mxCell", id="e_" + e["id"], value=e["label"], style=style, edge="1", parent="1",
                          source=e["src"], target=e["dst"])
        g = ET.SubElement(c, "mxGeometry", {"relative": "1", "as": "geometry"})
        if e["via"]:
            pts = ET.SubElement(g, "Array", {"as": "points"})
            for x, y in e["via"]:
                ET.SubElement(pts, "mxPoint", {"x": str(x), "y": str(y)})
    ET.indent(mxfile, space="  ")
    return ET.ElementTree(mxfile)


def write_drawio(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build().write(path, encoding="utf-8", xml_declaration=False)
    return path


def find_drawio() -> str | None:
    """Locate the draw.io desktop binary (env DRAWIO_BIN wins)."""
    cands = [os.environ.get("DRAWIO_BIN"), shutil.which("drawio"), shutil.which("draw.io"),
             r"C:\Program Files\draw.io\draw.io.exe", "/Applications/draw.io.app/Contents/MacOS/draw.io",
             "/opt/drawio/drawio", "/usr/bin/drawio"]
    return next((c for c in cands if c and Path(c).exists()), None)


def export_svg(drawio: Path, svg: Path, timeout: int = 180) -> Path:
    """Export with draw.io itself, so the animated arrows and an editable copy of the diagram are preserved.

    Flags: light theme (stable colours on GitHub dark mode), no embedded fonts (1 MB -> ~100 KB),
    uncompressed embedded diagram (readable, checkable), small border.
    """
    exe = find_drawio()
    if not exe:
        raise FileNotFoundError("draw.io desktop not found (set DRAWIO_BIN, or open docs/architecture.drawio in draw.io "
                                "and use File > Export as > SVG with 'Include a copy of my diagram').")
    svg.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([exe, "-x", "-f", "svg", "-e", "-u", "--theme", "light", "--embed-svg-fonts", "false",
                        "-b", "10", "-o", str(svg), str(drawio)], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 or not svg.exists():
        raise RuntimeError(f"draw.io export failed ({r.returncode}): {r.stderr.strip() or r.stdout.strip()}")
    return svg
