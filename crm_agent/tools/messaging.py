"""Message generation: LLM when available, deterministic composer otherwise.

The writer is *untrusted*: whatever it produces goes through the compliance gate, and
failed drafts come back here with the list of violations to fix (self-repair loop).
After two failed attempts the deterministic composer takes over, so the pipeline can
never stall on a misbehaving model.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any

from ..config import BANK_NAME
from ..domain.messaging import _EN, LANG_NAME, OFFLINE_LANGS, MessageFacts, build_message_facts, compose_offline
from ..llm.base import LLMClient, LLMError
from .base import Tool, ToolContext, ToolResult

SYSTEM_PROMPT = """You draft short WhatsApp messages on behalf of a bank's Relationship Manager (RM).

Hard rules:
- Use ONLY the facts in the JSON you are given. Never invent numbers, rates, fees, benefits, deadlines or eligibility.
- Copy every amount, rate, tenure and EMI exactly as written in the *_display fields (for example "₹8.5 lakh" or "11.49%"), even when you write in another language.
- Personalise lightly with the `hook_examples` themes; they are already privacy-safe. Never mention the customer's spending, balances, credit score, debts, health, or that their activity was observed.
- Address the customer by first name. In the first line, introduce the RM and the bank.
- Exactly one call to action: reply YES.
- Finish with the legal footer in the message language: a 'T&C apply' line and an opt-out line ('Reply STOP to opt out').
- Never promise approval and avoid pressure or urgency language.
- Follow `tone` (friendly | formal | concise), `language`, and the `emoji` flag. Stay under `max_chars` characters.
- WhatsApp style: short paragraphs; use *bold* only for the product name; no headings.
Return JSON: {"message": "<the full message text>"}."""

SCHEMA = {"type": "object", "properties": {"message": {"type": "string"}},
          "required": ["message"], "additionalProperties": False}


def llm_message(llm: LLMClient, facts: MessageFacts, problems: list[str] | None) -> str:
    payload = facts.llm_payload()
    payload["language_name"] = LANG_NAME.get(facts.language, facts.language)
    payload["hook_examples"] = [_EN["hooks"][h][0] for h in facts.hooks[:2] if h in _EN["hooks"]]
    payload.pop("hooks", None)
    user = json.dumps({"facts": payload, "fix_these_problems_from_your_previous_draft": problems or []},
                      ensure_ascii=False)
    out = llm.complete_json(system=SYSTEM_PROMPT, user=user, schema=SCHEMA, effort="low", max_tokens=4000)
    msg = out.get("message")
    if not isinstance(msg, str) or not msg.strip():
        raise LLMError("Writer returned no message text.")
    return msg.strip()


class GenerateMessages(Tool):
    name = "generate_messages"
    description = ("Write a personalised WhatsApp draft per shortlisted customer in their preferred (or requested) language "
                   "and tone, grounded in the sized offer and privacy-safe hooks. Reuses unchanged drafts (memoised).")
    requires = ("shortlist", "recommendations", "features")
    provides = ("message_drafts",)
    params = ("channel", "language", "tone", "emoji")
    accepts_targets = True

    def run(self, ctx: ToolContext) -> ToolResult:
        policy = ctx.settings.policy
        rows = ctx.artifact("shortlist")["rows"]
        recs, feats = ctx.artifact("recommendations"), ctx.artifact("features")
        catalog = {p["variant"]: p for p in ctx.repo.catalog()}
        rm, bank = ctx.repo.rm(), ctx.repo.meta("bank_name", BANK_NAME)
        all_ids = [r["customer_id"] for r in rows]
        only = ctx.args.get("only_ids") or ctx.args.get("targets")
        feedback: dict[str, list[str]] = ctx.args.get("feedback", {})
        attempt = int(ctx.args.get("attempt", 0))
        force_template = bool(ctx.args.get("force_template", False))
        memo = ctx.session.memo.setdefault("messages", {})

        prior = ctx.maybe("message_drafts") or {}
        drafts = {c: d for c, d in prior.items() if c in all_ids}
        warnings: list[str] = []
        jobs: list[tuple[str, MessageFacts, str]] = []
        skipped = []
        stats = {"reused": 0, "llm": 0, "template": 0}

        for cid in [c for c in (only or all_ids) if c in all_ids]:
            rec = recs.get(cid)
            if not rec or not rec["offerable"]:
                skipped.append(cid)
                continue
            prefs = ctx.session.customer_prefs.get(cid, {})
            lang = prefs.get("language") or ctx.params["language"]
            if lang == "auto":
                lang = feats[cid]["preferred_language"]
            requested = lang
            if not ctx.llm.available and lang not in OFFLINE_LANGS:
                warnings.append(f"{feats[cid]['first_name']}: '{requested}' needs the LLM writer; "
                                "offline mode used English instead")
                lang = "en"
            facts = build_message_facts(
                feats[cid], rec, rec["offer"], catalog[rec["variant"]], language=lang,
                tone=prefs.get("tone") or ctx.params["tone"], emoji=bool(prefs.get("emoji", ctx.params["emoji"])),
                rm_name=rm["name"], bank_name=bank, max_chars=policy.max_message_chars)
            key = facts.cache_key()
            if key in memo and cid not in feedback:
                drafts[cid] = {**memo[key], "facts": facts.compliance_facts(), "requested_language": requested}
                stats["reused"] += 1
                continue
            jobs.append((cid, facts, requested))

        def write(job: tuple[str, MessageFacts, str]) -> tuple[str, dict[str, Any], str | None]:
            cid, facts, requested = job
            note = None
            if ctx.llm.available and not force_template and attempt < 2:
                try:
                    text = llm_message(ctx.llm, facts, feedback.get(cid))
                    return cid, {"text": text, "source": "llm", "language": facts.language}, None
                except LLMError as e:
                    note = f"{facts.first_name}: LLM writer failed ({e}); used the template composer"
            use = facts if facts.language in OFFLINE_LANGS else replace(facts, language="en")
            return cid, {"text": compose_offline(use), "source": "template", "language": use.language}, note

        results = []
        if ctx.llm.available and len(jobs) > 1:
            with ThreadPoolExecutor(max_workers=4) as ex:
                results = list(ex.map(write, jobs))
        else:
            results = [write(j) for j in jobs]

        by_id = {j[0]: j for j in jobs}
        for cid, d, note in results:
            _, facts, requested = by_id[cid]
            final_facts = facts if d["language"] == facts.language else replace(facts, language=d["language"])
            draft = {**d, "attempt": attempt, "requested_language": requested, "facts": final_facts.compliance_facts()}
            drafts[cid] = draft
            if cid not in feedback:
                memo[facts.cache_key()] = {"text": d["text"], "source": d["source"], "language": d["language"],
                                           "attempt": attempt}
            stats[d["source"]] += 1
            if note:
                warnings.append(note)

        parts = [f"{stats['llm']} written by the LLM" if stats["llm"] else "",
                 f"{stats['template']} composed from templates" if stats["template"] else "",
                 f"{stats['reused']} reused unchanged" if stats["reused"] else ""]
        summary = f"Drafted {len(jobs)} message(s): " + (", ".join(p for p in parts if p) or "nothing new")
        if skipped:
            warnings.append(f"{len(skipped)} customer(s) have no offerable product and got no message")
        return ToolResult({"message_drafts": drafts}, summary, stats=stats, warnings=warnings)
