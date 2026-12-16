"""Planners: free text -> `Intent`.

`LLMPlanner` asks the model for a schema-constrained JSON intent and falls back to
`RulePlanner` on any failure, so the agent keeps working offline or during an outage.
The rule planner is intentionally conservative: it only patches what it recognises and
never invents parameters.
"""
from __future__ import annotations

import json
import re
from typing import Any

from ..llm.base import LLMClient, LLMError
from .intent import FILTER_KEYS, GOALS, HORIZONS, PRODUCTS, RANKINGS, TONES, Intent, sanitize
from .state import SessionState

LANG_WORDS = {"hindi": "hi", "english": "en", "marathi": "mr", "tamil": "ta", "telugu": "te",
              "kannada": "kn", "bengali": "bn", "gujarati": "gu"}
ORDINALS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
            "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7, "eighth": 8, "8th": 8,
            "ninth": 9, "9th": 9, "tenth": 10, "10th": 10}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
_NUM = r"(\d+|" + "|".join(NUMBER_WORDS) + r")"


def _n(tok: str) -> int:
    return int(tok) if tok.isdigit() else NUMBER_WORDS[tok]


def _amount(num: str, unit: str | None) -> int:
    v = float(num.replace(",", ""))
    u = (unit or "").lower()
    return int(v * (1e5 if u in ("lakh", "lakhs", "lac", "l") else 1e7 if u in ("crore", "cr") else 1e3 if u == "k" else 1))


class RulePlanner:
    source = "rules"

    def __init__(self, cities: list[str]):
        self.cities = cities

    def parse(self, text: str, session: SessionState) -> Intent:
        low = text.lower().strip()
        has_list = bool(session.artifacts.get("shortlist"))
        it = Intent(utterance=text, source=self.source)

        explain = re.search(r"\bwhy\b|\bexplain\b|\bhow (?:come|was|did|is|were)\b|\breasons?\b|\bjustify\b|what (?:made|drove)", low)
        export = re.search(r"\bexport\b|\bsave\b|\bdownload\b|\bcsv\b|\boutbox\b", low)
        profile = re.search(r"tell me (?:more )?about|\bprofile\b|\bdetails? (?:of|on|about|for)\b|\bsnapshot\b|\b360\b|\bshow me\b.*\b(?:account|portfolio|holdings)\b", low)
        search = re.search(r"\b(find|identify|search|list|who|which|target|shortlist|look for|get me|give me|suggest|recommend|show me|pitch)\b", low) \
            and re.search(r"customers?|clients?|prospects?|people|likely|convert", low)
        search = bool(search) or bool(re.search(r"likely to (?:convert|buy|take)|high[- ]value customers", low))
        regen = bool(re.search(r"regenerate|rewrite|re-write|redo|translate|make (?:it|them|the messages?) (?:a (?:bit|little) |much |slightly )?(?:shorter|longer|more|less|formal|casual|friendly|concise|brief|crisp|warm)|"
                               r"shorter|longer|more formal|less formal|change the (?:tone|language)|different version|"
                               r"in (?:hindi|english|marathi|tamil|telugu|kannada|bengali|gujarati)\b", low))
        wants_msg = bool(re.search(r"messages?|whatsapp|outreach|drafts?|campaign|\btext\b|\bwrite\b|reach out", low))

        refine = bool(has_list) and not (search or explain or export or profile or regen) and bool(
            re.search(r"\bonly\b|\bjust\b|\bnarrow\b|\blimit\b|\bexclude\b|\bremove\b|top \d+|\b\d+ (?:customers|only)|\brank\b|\bsort\b|\bre-?order\b|make it \d+", low)
            or any(c.lower() in low for c in self.cities) or re.search(r"salaried|self[- ]employed|priority|private|affluent|income|credit score", low))

        # ------------------------------------------------------------- goals
        if explain and not search:
            it.goals = ["explanation"]
        elif export and not search:
            it.goals = ["export"]
        elif profile and not search and not regen:
            it.goals = ["profile"]
        elif search:
            it.goals = ["messages"] if wants_msg else ["shortlist"]
            it.new_search = not re.search(r"\b(also|those|them|same list|narrow|among these|from these|of these)\b", low)
        elif regen or (has_list and wants_msg):
            it.goals = ["messages"]
        elif refine:
            it.goals = ["messages"] if session.artifacts.get("messages") else ["shortlist"]
        else:
            it.goals = ["help"]
        it.regenerate = regen

        # -------------------------------------------------- targets (ordinals, top N, ids)
        for m in re.finditer(r"(?:#|number\s+|no\.?\s*|customer\s+)(\d{1,2})\b", low):
            it.targets.append(m.group(1))
        for w, n in ORDINALS.items():
            if re.search(rf"\b{w}\b", low):
                it.targets.append(str(n))
        for m in re.finditer(r"\bc\d{5}\b", low):
            it.targets.append(m.group(0).upper())
        scope_followup = it.goals[0] in ("explanation", "export", "profile") or (regen and not search)
        if scope_followup and (m := re.search(rf"\b(?:top|first)\s+{_NUM}\b", low)) and m.group(1) != "one":
            it.targets.append(f"top:{_n(m.group(1))}")       # "first one" is an ordinal, not "top 1"

        # ---------------------------------------------------------------- patch
        if it.goals[0] in ("shortlist", "messages", "recommendations") or regen or refine:
            self._patch(low, it, allow_count=not scope_followup)
        return sanitize(it)

    # ------------------------------------------------------------------ helpers
    def _patch(self, low: str, it: Intent, allow_count: bool) -> None:
        p, f = it.patch, it.filters_patch
        if re.search(r"credit\s*cards?|\bcards?\b(?! utili)", low):
            p["product"] = "credit_card"
        elif re.search(r"fixed\s*deposits?|\bfds?\b|\bdeposits?\b", low):
            p["product"] = "fixed_deposit"
        elif re.search(r"personal\s*loans?|\bpl\b|\bloans?\b", low):
            p["product"] = "personal_loan"
        if re.search(r"this week|next 7 days|7 days", low):
            p["horizon"] = "this_week"
        elif re.search(r"this quarter|next 3 months|90 days|three months", low):
            p["horizon"] = "this_quarter"
        elif re.search(r"this month|next 30 days|30 days|next month", low):
            p["horizon"] = "this_month"
        if allow_count and (m := re.search(rf"\b(?:top|first|best)\s+{_NUM}\b|\b{_NUM}\s+(?:[a-z-]+\s+){{0,3}}?(?:customers|clients|prospects|leads)\b", low)):
            p["top_n"] = _n(next(g for g in m.groups() if g))
        if re.search(r"high[- ]value|premium customers|\bhnis?\b|valuable customers|top[- ]tier", low):
            p["high_value_only"] = True
        elif re.search(r"\ball customers\b|any customers?|not just high[- ]value|regardless of value", low):
            p["high_value_only"] = False
        if re.search(r"most likely|highest likelihood|likelihood first|by likelihood|by probability", low):
            p["rank_by"] = "likelihood"
        elif re.search(r"expected (?:value|revenue)|by revenue|biggest opportunit|revenue potential|most revenue", low):
            p["rank_by"] = "expected_value"
        elif re.search(r"by value|highest value first|most valuable first|by customer value", low):
            p["rank_by"] = "value"
        # message style
        for word, code in LANG_WORDS.items():
            if re.search(rf"\bin {word}\b|\b{word} (?:message|messages|version|language)\b", low):
                p["language"] = code
        if re.search(r"preferred language|their (?:own |native |regional )?language|native language|regional language", low):
            p["language"] = "auto"
        if re.search(r"formal|professional", low):
            p["tone"] = "formal"
        elif re.search(r"shorter|short\b|brief|concise|crisp", low):
            p["tone"] = "concise"
        elif re.search(r"casual|friendly|warm|informal|conversational", low):
            p["tone"] = "friendly"
        if re.search(r"no emojis?|without emojis?|remove (?:the )?emojis?|drop (?:the )?emojis?", low):
            p["emoji"] = False
        elif re.search(r"add emojis?|with emojis?|use emojis?", low):
            p["emoji"] = True
        m = re.search(r"\b(sms|email|e-mail|telegram|call)\b", low)
        if m and not re.search(r"whatsapp", low):
            p["channel"] = m.group(1)
        # filters
        cities = [c for c in self.cities if re.search(rf"\b{re.escape(c.lower())}\b", low)]
        if cities:
            f["cities"] = cities
        segs = [s for s in ("mass", "affluent", "priority", "private") if re.search(rf"\b{s}\b", low)]
        if segs:
            f["segments"] = segs
        emp = []
        if re.search(r"salaried", low):
            emp.append("salaried")
        if re.search(r"self[- ]employed|business owners?", low):
            emp.append("self_employed")
        if re.search(r"\bprofessionals?\b|doctors?|chartered accountants?", low):
            emp.append("professional")
        if emp:
            f["employment_types"] = emp
        if m := re.search(r"(?:income|salary|earning)[^\d]{0,25}?(?:above|over|more than|at least|>=?|exceeding)\s*(?:rs\.?|₹|inr)?\s*([\d,\.]+)\s*(lakhs?|lacs?|l|k|crore|cr)?", low):
            f["min_monthly_income"] = _amount(m.group(1), m.group(2))
        if m := re.search(r"credit\s*score[^\d]{0,25}?(?:above|over|at least|>=?|more than|exceeding)\s*(\d{3})", low):
            f["min_credit_score"] = int(m.group(1))
        if m := re.search(r"(?:aged?|age)\s*(?:between\s*)?(\d{2})\s*(?:-|to|and)\s*(\d{2})", low):
            f["min_age"], f["max_age"] = int(m.group(1)), int(m.group(2))
        elif m := re.search(r"(?:under|below|younger than)\s*(\d{2})\b(?!\s*(?:k|lakh))", low):
            f["max_age"] = int(m.group(1))
        elif m := re.search(r"(?:over|above|older than)\s*(\d{2})\s*(?:years|yrs|yo)\b", low):
            f["min_age"] = int(m.group(1))
        if re.search(r"all cities|any city|remove (?:the )?(?:city|filters?)|clear (?:the )?filters?|no filters?", low):
            it.clear_filters = True


# ============================================================================ LLM planner
SYSTEM = """You are the intent parser for a banking CRM assistant used by a Relationship Manager (RM).
Convert the RM's latest message into a structured intent. Do not answer the RM and do not invent data.

goals (pick the outputs the RM wants; they build on each other, so list only the final one(s)):
- shortlist: a ranked list of customers.   - messages: shortlist plus personalised WhatsApp drafts.
- recommendations: shortlist plus product recommendations.   - export: save approved drafts to a file.
- explanation: why customers are (not) ranked as they are.   - profile: details about specific customers.
- help: greetings, unclear requests or anything outside CRM outreach.

Rules:
- Only fill a parameter the RM actually specified or changed in THIS message; use the "unspecified"/0/""/[] sentinels otherwise.
- new_search is true when the RM starts a fresh question (e.g. 'Find customers for a credit card'), false for refinements and follow-ups.
- targets lists customers the RM refers to: ordinals as digits ("2"), 'top 3' as "top:3", customer ids, or names as written.
- For follow-ups like 'regenerate in Hindi for the top 3', set goals=["messages"], regenerate=true, language="hi", targets=["top:3"], new_search=false.
- Products are personal_loan, credit_card, fixed_deposit. Languages: auto (customer's preferred), en, hi, mr, ta, te, kn, bn, gu.
- If you genuinely cannot tell what is wanted, set goals=["help"] and put a short question in clarification."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "goals": {"type": "array", "items": {"type": "string", "enum": list(GOALS)}},
        "new_search": {"type": "boolean"},
        "regenerate": {"type": "boolean"},
        "product": {"type": "string", "enum": [*PRODUCTS, "unspecified"]},
        "horizon": {"type": "string", "enum": [*HORIZONS, "unspecified"]},
        "top_n": {"type": "integer"},
        "high_value_only": {"type": "string", "enum": ["yes", "no", "unspecified"]},
        "rank_by": {"type": "string", "enum": [*RANKINGS, "unspecified"]},
        "language": {"type": "string"},
        "tone": {"type": "string", "enum": [*TONES, "unspecified"]},
        "emoji": {"type": "string", "enum": ["yes", "no", "unspecified"]},
        "channel": {"type": "string"},
        "cities": {"type": "array", "items": {"type": "string"}},
        "segments": {"type": "array", "items": {"type": "string"}},
        "employment_types": {"type": "array", "items": {"type": "string"}},
        "min_monthly_income": {"type": "integer"},
        "min_credit_score": {"type": "integer"},
        "min_age": {"type": "integer"},
        "max_age": {"type": "integer"},
        "clear_filters": {"type": "boolean"},
        "targets": {"type": "array", "items": {"type": "string"}},
        "clarification": {"type": "string"},
    },
    "required": ["goals", "new_search", "regenerate", "product", "horizon", "top_n", "high_value_only", "rank_by",
                 "language", "tone", "emoji", "channel", "cities", "segments", "employment_types",
                 "min_monthly_income", "min_credit_score", "min_age", "max_age", "clear_filters", "targets",
                 "clarification"],
    "additionalProperties": False,
}


class LLMPlanner:
    source = "llm"

    def __init__(self, llm: LLMClient, fallback: RulePlanner):
        self.llm, self.fallback = llm, fallback

    def parse(self, text: str, session: SessionState) -> Intent:
        ctx = {
            "current_parameters": {k: v for k, v in session.params.items() if k not in ("value_threshold", "min_propensity")},
            "shortlist": [{"rank": r["rank"], "customer_id": r["customer_id"], "name": r["name"]}
                          for r in session.shortlist_rows()],
            "messages_drafted": bool(session.artifacts.get("messages")),
            "known_cities": self.fallback.cities,
        }
        try:
            out = self.llm.complete_json(system=SYSTEM, user=json.dumps({"context": ctx, "rm_message": text}, ensure_ascii=False),
                                         schema=SCHEMA, effort="low", max_tokens=4000)
            return self._to_intent(out, text)
        except LLMError as e:
            it = self.fallback.parse(text, session)
            it.notes.append(f"LLM planner unavailable ({e}); used the rule-based planner.")
            return it

    @staticmethod
    def _to_intent(o: dict[str, Any], text: str) -> Intent:
        def pick(v: Any) -> Any:
            return None if v in ("unspecified", "", None) else v
        yn = {"yes": True, "no": False}
        patch = {"product": pick(o.get("product")), "horizon": pick(o.get("horizon")),
                 "top_n": o.get("top_n") or None, "high_value_only": yn.get(o.get("high_value_only")),
                 "rank_by": pick(o.get("rank_by")), "language": pick(o.get("language")),
                 "tone": pick(o.get("tone")), "emoji": yn.get(o.get("emoji")), "channel": pick(o.get("channel"))}
        filters = {k: o.get(k) for k in FILTER_KEYS if o.get(k)}
        it = Intent(goals=list(o.get("goals") or []), patch={k: v for k, v in patch.items() if v is not None},
                    filters_patch=filters, new_search=bool(o.get("new_search")), clear_filters=bool(o.get("clear_filters")),
                    targets=list(o.get("targets") or []), regenerate=bool(o.get("regenerate")),
                    clarification=(o.get("clarification") or "").strip(), source="llm", utterance=text)
        return sanitize(it) if it.goals else sanitize(Intent(goals=["help"], source="llm", utterance=text,
                                                              clarification=it.clarification))
