"""Single source of truth for the architecture diagram.

Both renderers consume this module:
  * viz/drawio.py  -> docs/architecture.drawio   (edges use draw.io's `flowAnimation`)
  * viz/live.html  -> live view that lights nodes/edges up from real trace events

Coordinates are absolute pixels on a 1500 x 770 canvas. Edge anchors are absolute points,
so every edge is axis-aligned (optionally through `via` waypoints) in both renderers.
Node ids for tools equal the tool names, which is exactly the `node` field in trace events.
"""
from __future__ import annotations

from typing import Any

W, H = 1500, 770

# kind -> (fill, stroke) ; used by both renderers
PALETTE = {
    "actor":   ("#f1f3f5", "#868e96"),
    "orch":    ("#e7f0ff", "#3b6fd4"),
    "state":   ("#f1e8ff", "#7e57c2"),
    "tool":    ("#e6f6ec", "#2f9e5b"),
    "domain":  ("#fff3e0", "#ef8a17"),
    "data":    ("#e3f6f8", "#1a8a99"),
    "llm":     ("#fde8ef", "#d6336c"),
    "out":     ("#fff9db", "#c99a06"),
}
GROUP_FILL = {"core": "#f5f9ff", "tools": "#f4fbf7", "domain": "#fffaf2", "data": "#f4fbfc"}

GROUPS: list[dict[str, Any]] = [
    dict(id="g_core", label="Orchestration", x=30, y=115, w=990, h=255, style="core"),
    dict(id="g_tools", label="Tool layer  -  every tool declares requires / provides / params", x=30, y=410, w=990, h=190, style="tools"),
    dict(id="g_domain", label="Domain logic  -  pure functions, no I/O, unit-tested", x=30, y=630, w=990, h=110, style="domain"),
    dict(id="g_data", label="Data & services", x=1060, y=115, w=400, h=625, style="data"),
]

NODES: list[dict[str, Any]] = [
    dict(id="rm", label="Relationship Manager", sub="natural-language request", x=40, y=20, w=160, h=70, kind="actor"),
    dict(id="cli", label="CLI / chat", sub="REPL | ask | demo | live view", x=250, y=20, w=180, h=70, kind="actor"),
    # --- orchestration
    dict(id="planner", label="1  Intent Planner", sub="LLM (JSON) | rule fallback", x=50, y=160, w=160, h=80, kind="orch"),
    dict(id="reconcile", label="2  Reconcile", sub="patch params, invalidate stale", x=250, y=160, w=160, h=80, kind="orch"),
    dict(id="plan_builder", label="3  Plan Builder", sub="backward-chain tool contracts", x=450, y=160, w=160, h=80, kind="orch"),
    dict(id="executor", label="4  Executor", sub="run steps, trace, isolate faults", x=650, y=160, w=170, h=80, kind="orch"),
    dict(id="critic", label="5  Critic", sub="relax, repair, halt", x=860, y=160, w=140, h=80, kind="orch"),
    dict(id="responder", label="6  Responder", sub="drafts only, never auto-sent", x=50, y=275, w=160, h=80, kind="orch"),
    dict(id="session_state", label="Session State (JSON)", sub="params | artifacts | memo | per-customer prefs", x=250, y=275, w=360, h=80, kind="state"),
    # --- data & services
    dict(id="llm", label="LLM provider (optional)", sub="schema-constrained JSON, auto-fallback offline", x=1085, y=150, w=350, h=80, kind="llm"),
    dict(id="trace", label="Trace  (var/trace.jsonl)", sub="plan | steps | critic | replan events", x=1085, y=260, w=350, h=70, kind="data"),
    dict(id="live", label="Live architecture view", sub="this diagram, animated by real events", x=1085, y=350, w=350, h=70, kind="out"),
    dict(id="db", label="CRM database (SQLite)", sub="read-only | RM-scoped repository | bound SQL", x=1085, y=460, w=350, h=85, kind="data"),
    dict(id="outbox", label="Outbox", sub="CSV + JSON | PENDING_RM_APPROVAL", x=1085, y=590, w=350, h=70, kind="out"),
]

_TOOLS = [
    ("search_customers", "consent | DND | KYC"), ("build_features", "6m txns -> signals"),
    ("score_value", "0-100 + tier"), ("check_eligibility", "policy + offer sizing"),
    ("score_propensity", "explainable scorecard"), ("select_shortlist", "filter | rank | top N"),
    ("recommend_products", "variant + attach"), ("generate_messages", "LLM or template"),
    ("compliance_gate", "mandatory checks"), ("export_drafts", "pending approval"),
    ("explain_customer", "why / why not"), ("customer_profile", "360 snapshot"),
]
for i, (name, sub) in enumerate(_TOOLS):
    NODES.append(dict(id=name, label=name, sub=sub, x=45 + (i % 6) * 160, y=450 if i < 6 else 525,
                      w=145, h=56, kind="tool", tool=True))

_DOMAIN = ["features", "value", "eligibility", "scorecards", "recommend", "compliance", "messaging"]
for i, name in enumerate(_DOMAIN):
    NODES.append(dict(id=f"d_{name}", label=name, sub="", x=45 + i * 138, y=675, w=125, h=50, kind="domain"))


def _e(id_: str, src: str, dst: str, a: tuple[int, int], b: tuple[int, int], label: str = "",
       via: list[tuple[int, int]] | None = None, both: bool = False, dashed: bool = False,
       side: str = "right") -> dict[str, Any]:
    """`side` places the label of a vertical edge: right | left | rot (rotated along the line)."""
    return dict(id=id_, src=src, dst=dst, a=a, b=b, label=label, via=via or [], both=both, dashed=dashed, side=side)


EDGES: list[dict[str, Any]] = [
    _e("rm__cli", "rm", "cli", (200, 55), (250, 55), "request"),
    _e("cli__planner", "cli", "planner", (340, 90), (130, 160), "utterance", via=[(340, 100), (130, 100)]),
    _e("planner__llm", "planner", "llm", (178, 160), (1260, 150), "optional: intent as JSON", via=[(178, 108), (1260, 108)], dashed=True),
    _e("planner__reconcile", "planner", "reconcile", (210, 200), (250, 200)),
    _e("reconcile__plan_builder", "reconcile", "plan_builder", (410, 200), (450, 200)),
    _e("plan_builder__executor", "plan_builder", "executor", (610, 200), (650, 200)),
    _e("executor__critic", "executor", "critic", (820, 200), (860, 200), both=True),
    _e("reconcile__session_state", "reconcile", "session_state", (330, 240), (330, 275), "read / patch", both=True),
    _e("session_state__plan_builder", "session_state", "plan_builder", (530, 275), (530, 240), "cache"),
    _e("executor__g_tools", "executor", "g_tools", (735, 240), (735, 410), "run step (inputs checked vs. contract)"),
    _e("g_tools__session_state", "g_tools", "session_state", (430, 410), (430, 355), "artifacts", both=True),
    _e("session_state__responder", "session_state", "responder", (250, 315), (210, 315)),
    _e("responder__rm", "responder", "rm", (50, 315), (40, 55), "answer", via=[(14, 315), (14, 55)], side="rot"),
    _e("g_tools__db", "g_tools", "db", (1020, 505), (1085, 505), "SQL"),
    _e("g_tools__llm", "g_tools", "llm", (1020, 470), (1085, 190), "", via=[(1040, 470), (1040, 190)], dashed=True),
    _e("g_tools__outbox", "g_tools", "outbox", (1020, 560), (1085, 625), "", via=[(1050, 560), (1050, 625)]),
    _e("g_tools__g_domain", "g_tools", "g_domain", (525, 600), (525, 630), "pure calls"),
    _e("executor__trace", "executor", "trace", (735, 160), (1085, 295), "events", via=[(735, 125), (1052, 125), (1052, 295)]),
    _e("trace__live", "trace", "live", (1260, 330), (1260, 350)),
]

# Which external resources a tool touches (the live view pulses these edges while the tool runs).
TOOL_RESOURCES: dict[str, list[str]] = {
    "search_customers": ["g_tools__db"], "build_features": ["g_tools__db", "g_tools__g_domain"],
    "score_value": ["g_tools__g_domain"], "check_eligibility": ["g_tools__g_domain"],
    "score_propensity": ["g_tools__g_domain"], "select_shortlist": ["g_tools__g_domain"],
    "recommend_products": ["g_tools__db", "g_tools__g_domain"],
    "generate_messages": ["g_tools__llm", "g_tools__db", "g_tools__g_domain"],
    "compliance_gate": ["g_tools__g_domain"], "export_drafts": ["g_tools__outbox"],
    "explain_customer": ["g_tools__db"], "customer_profile": ["g_tools__db", "g_tools__g_domain"],
}


def as_dict() -> dict[str, Any]:
    return {"w": W, "h": H, "palette": PALETTE, "group_fill": GROUP_FILL, "groups": GROUPS, "nodes": NODES,
            "edges": EDGES, "tool_resources": TOOL_RESOURCES}
