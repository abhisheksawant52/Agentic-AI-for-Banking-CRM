"""Intent: the structured meaning of one RM utterance.

The planner's only job is to turn free text into an `Intent` (what outputs are wanted,
which parameters changed, which customers are referred to). *How* to produce those
outputs is decided later, deterministically, from the tool contracts. Both the LLM
planner and the rule-based fallback produce exactly this object, and `sanitize()` is
the single validation boundary for both.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

GOALS = ("shortlist", "messages", "recommendations", "export", "explanation", "profile", "help")
GOAL_ARTIFACT = {"shortlist": "shortlist", "messages": "messages", "recommendations": "recommendations",
                 "export": "export", "explanation": "explanation", "profile": "profile"}

PRODUCTS = ("personal_loan", "credit_card", "fixed_deposit")
HORIZONS = ("this_week", "this_month", "this_quarter")
TONES = ("friendly", "formal", "concise")
RANKINGS = ("expected_value", "likelihood", "value")
CHANNELS = ("whatsapp",)                    # the only channel this build can draft for
LANGS = ("auto", "en", "hi", "mr", "ta", "te", "kn", "bn", "gu")
FILTER_KEYS = ("cities", "segments", "employment_types", "min_monthly_income", "min_credit_score",
               "min_age", "max_age")
MESSAGE_KEYS = ("language", "tone", "emoji")     # params that can be overridden per customer


@dataclass
class Intent:
    goals: list[str] = field(default_factory=list)
    patch: dict[str, Any] = field(default_factory=dict)          # scalar parameter changes
    filters_patch: dict[str, Any] = field(default_factory=dict)  # merged into params["filters"]
    new_search: bool = False         # a fresh question: reset filters/top_n/product to defaults first
    clear_filters: bool = False
    targets: list[str] = field(default_factory=list)             # raw mentions: "2", "top:3", "C10161", "Fatima"
    regenerate: bool = False         # rewrite messages even if no parameter changed
    notes: list[str] = field(default_factory=list)
    clarification: str = ""
    source: str = "rules"
    utterance: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("goals", "patch", "filters_patch", "new_search", "targets",
                                              "regenerate", "notes", "source")}


def _int(v: Any, lo: int, hi: int) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def sanitize(intent: Intent) -> Intent:
    """Drop anything that is not a known, valid value. Nothing the planner emits is trusted."""
    p, clean = intent.patch, {}
    if p.get("product") in PRODUCTS:
        clean["product"] = p["product"]
    if p.get("horizon") in HORIZONS:
        clean["horizon"] = p["horizon"]
    if (n := _int(p.get("top_n"), 1, 25)) is not None:
        clean["top_n"] = n
    if isinstance(p.get("high_value_only"), bool):
        clean["high_value_only"] = p["high_value_only"]
    if p.get("tone") in TONES:
        clean["tone"] = p["tone"]
    if isinstance(p.get("emoji"), bool):
        clean["emoji"] = p["emoji"]
    if p.get("rank_by") in RANKINGS:
        clean["rank_by"] = p["rank_by"]
    if isinstance(p.get("language"), str) and p["language"].lower() in LANGS:
        clean["language"] = p["language"].lower()
    ch = p.get("channel")
    if ch in CHANNELS:
        clean["channel"] = ch
    elif ch:
        intent.notes.append(f"Channel '{ch}' is not supported yet - drafting for WhatsApp.")
    intent.patch = clean

    f, cf = intent.filters_patch, {}
    for k in ("cities", "segments", "employment_types"):
        if isinstance(f.get(k), list) and f[k]:
            cf[k] = [str(x).lower() for x in f[k]]
    for k, lo, hi in (("min_monthly_income", 0, 10_000_000), ("min_credit_score", 300, 900),
                      ("min_age", 18, 100), ("max_age", 18, 100)):
        if (n := _int(f.get(k), lo, hi)):
            cf[k] = n
    intent.filters_patch = cf
    intent.goals = [g for g in intent.goals if g in GOALS] or []
    intent.targets = [str(t) for t in intent.targets][:25]
    return intent
