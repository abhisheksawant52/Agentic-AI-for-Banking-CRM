"""Scripted demo scenarios (used for the demo video and for sample transcripts).

Scenarios are *conversations*, not canned outputs: every answer is computed live by the
agent from the database. Placeholders such as {top1} or {ineligible} are filled in from
the session state at run time so the script stays valid for any seed.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from .agent import CRMAgent, SessionState
from .agent.planner import RulePlanner
from .agent.responder import format_plan, format_trace

HEADLINE = ("Find high-value customers likely to convert for a personal loan this month "
            "and generate personalized WhatsApp messages.")

SCENARIOS: dict[str, dict[str, Any]] = {
    "headline": {
        "title": "Use case 1 - the headline request, with full reasoning transparency",
        "turns": [HEADLINE, "Why is #1 ranked on top?", "Why isn't {ineligible} on the list?",
                  "Why is {excluded} not there?"],
    },
    "conversation": {
        "title": "Use case 2 - stateful conversation: follow-ups reuse state instead of recomputing",
        "turns": [HEADLINE, "Regenerate the messages in Hindi for the top 3, more formal, no emojis.",
                  "Now only salaried customers in Mumbai, top 5", "Tell me about {top1}", "Export the drafts"],
    },
    "cross_product": {
        "title": "Use case 3 - other products, other filters, adaptive shortlist sizing",
        "turns": ["Which salaried customers should I pitch a credit card this week? Top 5, with WhatsApp messages.",
                  "Find the top 8 customers for a fixed deposit this quarter, priority and private segments",
                  "Find the 25 most likely customers for a personal loan this month"],
    },
    "safety": {
        "title": "Use case 4 - safety net: a misbehaving writer is caught by the compliance gate",
        "turns": ["Find the top 3 high-value customers for a personal loan this month and write WhatsApp messages."],
        "writer": "misbehaving",
    },
}


class MisbehavingWriter:
    """Test double that plays an LLM writer which invents a rate and promises approval.
    It exists only to demonstrate (and test) the repair loop; it is never used in normal runs."""
    name = "simulated-misbehaving-writer"
    available = True
    reason = ""

    def __init__(self) -> None:
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def complete_json(self, *, system: str, user: str, schema: dict[str, Any], **_: Any) -> dict[str, Any]:
        self.usage["calls"] += 1
        facts = json.loads(user)["facts"]
        return {"message": (f"Hi {facts['first_name']}! Guaranteed approval on a personal loan of ₹50 lakh at just 6.99% "
                            f"- the lowest rate in the market. Act now! Reply YES.")}


def _fill(template: str, agent: CRMAgent, sess: SessionState) -> str | None:
    if "{" not in template:
        return template
    sl = sess.artifacts.get("shortlist")
    if not sl:
        return None
    names = {r["customer_id"]: f"{r['first_name']} {r['last_name']}" for r in agent.repo.roster()}
    pick: dict[str, Callable[[], str | None]] = {
        "top1": lambda: sl["rows"][0]["name"],
        "ineligible": lambda: next((names[c] for c, d in sl["dropped"].items() if d["stage"] == "ineligible"), None),
        "excluded": lambda: next((names[c] for c in sess.artifacts["candidates"]["excluded"]), None),
    }
    out = template
    for k, fn in pick.items():
        if "{" + k + "}" in out:
            v = fn()
            if v is None:
                return None
            out = out.replace("{" + k + "}", v)
    return out


def run_scenario(agent: CRMAgent, key: str, *, trace: bool = False, echo=print) -> str:
    sc = SCENARIOS[key]
    sess = agent.new_session()
    lines: list[str] = []

    def out(s: str = "") -> None:
        lines.append(s)
        echo(s)

    out("=" * 100)
    out(sc["title"])
    out("=" * 100)
    for t in sc["turns"]:
        q = _fill(t, agent, sess)
        if q is None:
            continue
        out(f"\nRM> {q}\n")
        r = agent.handle(q, sess)
        out(r.text)
        out("\n  --- how the agent handled this turn ---")
        out(f"  intent [{r.intent.source}]: goals={r.intent.goals} patch={r.intent.patch} "
            f"filters={r.intent.filters_patch} targets={r.intent.targets}")
        out("  plan:\n" + format_plan(r.plan))
        if trace:
            out(format_trace(r.events))
    return "\n".join(lines)


def build_agent_for(key: str, settings, base_agent_factory) -> CRMAgent:
    agent = base_agent_factory(settings)
    if SCENARIOS[key].get("writer") == "misbehaving":
        agent.llm = MisbehavingWriter()
        agent.executor.llm = agent.llm
        agent.planner = RulePlanner(agent.repo.cities())      # planning stays rule-based; only the writer is simulated
    return agent
