"""Responder: render session artifacts as the answer an RM reads.

Pure presentation. Nothing here makes a business decision; every number printed comes
from an artifact produced (and traced) by a tool.
"""
from __future__ import annotations

import textwrap
from typing import Any

from ..domain.catalog import FAMILY_LABEL
from ..domain.formatting import inr, inr_compact, pct
from ..domain.value import WEIGHTS
from .executor import ExecutionReport
from .intent import Intent
from .state import SessionState
from .targets import Resolution

HORIZON_LABEL = {"this_week": "next 7 days", "this_month": "next 30 days", "this_quarter": "next 90 days"}
STAGE_TEXT = {
    "not_high_value": "is below the high-value bar",
    "ineligible": "fails eligibility policy",
    "low_propensity": "is not likely enough to convert in the window",
    "ranked_below_cutoff": "qualified but ranked below the cut-off",
}
HELP = """I help you find customers likely to buy a product and draft compliant WhatsApp outreach for them.

Try:
  - Find high-value customers likely to convert for a personal loan this month and generate personalized WhatsApp messages.
  - Which salaried customers in Mumbai should I pitch a credit card this week? Top 5.
  - Why is #1 ranked on top?  /  Why isn't <customer name> on the list?
  - Regenerate the messages in Hindi for the top 3, more formal, no emojis.
  - Tell me about <customer name>.   /   Export the drafts.

Drafts are never sent automatically: you review, approve and send."""


def _offer_str(family: str, o: dict[str, Any]) -> str:
    if family == "personal_loan":
        s = f"up to {inr_compact(o['offer_amount'])} @ {pct(o['rate'])}"
        return s + (f", EMI {inr(o['emi'])} x {o['tenure_months']}m" if o.get("emi") else "")
    if family == "credit_card":
        return f"indicative limit {inr_compact(o['offer_amount'])}"
    return f"~{inr_compact(o['offer_amount'])} @ {pct(o['rate'])}"


def _funnel(fn: dict[str, Any], applied: dict[str, Any]) -> str:
    parts = [f"{fn['book']} in your book"]
    if fn["filter_matches"] != fn["book"]:
        parts.append(f"{fn['filter_matches']} match filters")
    parts.append(f"{fn['contactable']} contactable")
    if fn["high_value"] is not None:
        parts.append(f"{fn['high_value']} high-value")
    parts += [f"{fn['eligible']} eligible", f"{fn['above_floor']} above {applied['min_propensity'] * 100:.3g}% likelihood",
              f"top {fn['selected']}"]
    return " -> ".join(parts)


def _describe_filters(f: dict[str, Any]) -> str:
    bits = []
    if f.get("cities"):
        bits.append("/".join(c.title() for c in f["cities"]))
    if f.get("segments"):
        bits.append("/".join(f["segments"]))
    if f.get("employment_types"):
        bits.append("/".join(f["employment_types"]).replace("_", "-"))
    if f.get("min_monthly_income"):
        bits.append(f"income >= {inr_compact(f['min_monthly_income'])}/mo")
    if f.get("min_credit_score"):
        bits.append(f"credit score >= {f['min_credit_score']}")
    if f.get("min_age") or f.get("max_age"):
        bits.append(f"age {f.get('min_age', '')}-{f.get('max_age', '')}")
    return ", ".join(bits)


def _wrap(s: str, indent: str, width: int = 96) -> str:
    return textwrap.fill(s, width=width, initial_indent=indent, subsequent_indent=indent + "  ")


def _shortlist_section(session: SessionState, with_detail: bool, focus: list[str] | None = None) -> list[str]:
    """`focus` = only show these customers' detail blocks (a targeted rewrite), without the table."""
    sl = session.artifacts["shortlist"]
    p = session.params
    fam = p["product"]
    out = []
    flt = _describe_filters(p["filters"])
    title = (f"{FAMILY_LABEL[fam]} | {HORIZON_LABEL[p['horizon']]} | {p['channel'].title()}"
             + (" | high-value only" if p["high_value_only"] else "") + (f" | {flt}" if flt else ""))
    recs = session.artifacts.get("recommendations", {})
    if focus:
        out += [f"Updated drafts for {len(focus)} customer(s) - the rest of the list is unchanged:", ""]
    else:
        out += [title, "Funnel: " + _funnel(sl["funnel"], sl["applied"]), ""]
        hdr = f"{'#':>2}  {'Customer':<22} {'Tier':<9} {'P(conv)':>7}  {'Offer':<44}" + (" Product" if recs else "")
        out += [hdr, "-" * len(hdr)]
        for r in sl["rows"]:
            rec = recs.get(r["customer_id"])
            out.append(f"{r['rank']:>2}  {r['name']:<22} {r['tier']:<9} {r['p']:>6.0%}   {_offer_str(fam, r['offer']):<44}"
                       + (f" {rec['product_name']}" if rec else ""))
    if with_detail:
        msgs = session.artifacts.get("messages", {})
        out.append("")
        for r in sl["rows"]:
            cid = r["customer_id"]
            if focus and cid not in focus:
                continue
            rec = recs.get(cid)
            out.append(f"#{r['rank']} {r['name']} ({cid}) | {r['tier']} | P(convert) {r['p']:.0%} | "
                       f"expected annual value {inr_compact(r['expected_value'])}")
            if rec:
                out.append(f"   Recommend: {rec['product_name']} - {rec['rationale']}")
            out.append(_wrap("Why now: " + "; ".join(r["reasons"]), "   ") if r["reasons"] else "   Why now: baseline profile")
            if r["risks"]:
                out.append(_wrap("Watch-outs: " + "; ".join(r["risks"]), "   "))
            if rec and rec["attach_ons"]:
                out.append("   Attach: " + ", ".join(a["name"] for a in rec["attach_ons"]))
            if rec and rec["cross_sell"]:
                out.append("   Also likely: " + ", ".join(f"{c['label']} ({c['p30']:.0%})" for c in rec["cross_sell"]))
            m = msgs.get(cid)
            if m:
                badge = "compliance OK" if m["status"] == "OK" else "BLOCKED: " + "; ".join(v["detail"] for v in m["blocking"])
                out.append(f"   WhatsApp draft [{m['source']}, {m['language']}, {badge}]")
                if m["status"] == "OK":
                    out += ["   | " + ln for ln in m["text"].splitlines()]
                for w in m["warnings"]:
                    out.append(f"   ! {w['detail']}")
            out.append("")
    return out


def _explain_section(session: SessionState) -> list[str]:
    ex = session.artifacts["explanation"]
    out = []
    for it in ex["items"]:
        head = f"{it.get('name', it['customer_id'])} ({it['customer_id']})"
        st = it["status"]
        if st == "shortlisted":
            r, v, pr, e = it["row"], it["value"], it["propensity"], it["eligibility"]
            out.append(f"Why {head} is #{it['rank']}")
            comp = " + ".join(f"{k} {v['components'][k]:.0f}x{WEIGHTS[k]:g}" for k in WEIGHTS)
            out.append(f"  Value {v['score']} ({v['tier']}) = {comp}")
            out.append(f"  Likelihood {pr['p']:.0%} over {pr['horizon_days']} days "
                       f"(30-day odds {pr['p30']:.0%}); logit {pr['logit']:+.2f} = intercept {pr['intercept']:+.1f}")
            for c in sorted(pr["contributions"], key=lambda c: -abs(c["weight"])):
                out.append(f"     {c['weight']:+.1f}  {c['reason']}")
            if e["eligible"] and e.get("foir_after") is not None:
                out.append(f"  Eligible: offer {inr_compact(e['offer_amount'])} @ {pct(e['rate'])} for {e['tenure_months']}m; "
                           f"obligations {e['foir_before']:.0%} -> {e['foir_after']:.0%} of income after the new EMI")
            elif e["eligible"]:
                out.append(f"  Eligible: offer {inr_compact(e['offer_amount'])}")
            else:
                out.append(f"  Not eligible for the unsecured product ({'; '.join(e['fail_reasons'])}); "
                           f"secured alternative offered")
            out.append(f"  Ranked by {it['applied']['rank_by'].replace('_', ' ')}. For reference, expected value = "
                       f"{r['p']:.0%} x annual revenue {inr_compact(r['annual_revenue'])} = {inr_compact(r['expected_value'])}")
        elif st == "not_in_book":
            out.append(f"{head}: {it['detail']}")
        elif st in STAGE_TEXT:
            out.append(f"{head} is NOT on the list: {STAGE_TEXT[st]}.")
            out.append(f"  {it['detail']}")
            pr = it.get("propensity") or {}
            if it.get("value") and pr.get("p") is not None:
                out.append(f"  Value {it['value']['score']} ({it['value']['tier']}); likelihood {pr['p']:.0%}")
        else:
            out.append(f"{head} is NOT on the list: {it['detail']}")
        out.append("")
    m = ex["method"]
    out.append(f"Method: contactable -> {'high-value -> ' if m['applied']['high_value_only'] else ''}eligible -> "
               f"likelihood floor -> ranked by {m['applied']['rank_by'].replace('_', ' ')}.")
    out.append("Funnel: " + _funnel(m["funnel"], m["applied"]))
    return out


def _profile_section(session: SessionState) -> list[str]:
    out = []
    for cid, p in session.artifacts["profile"].items():
        f, v = p["features"], p["value"]
        out += [f"{f['first_name']} {f['last_name']} ({cid}) | {f['age']}y | {f['city']} | {f['segment']} | "
                f"{f['employment_type'].replace('_', '-')} | {f['preferred_language']}",
                f"  Value {v['score']} ({v['tier']}) | tenure {f['tenure_months']}m | credit score {f['credit_score']}",
                f"  Income (underwriting) {inr_compact(f['income_uw'])}/mo | liquid {inr_compact(f['liquid_balance'])} | "
                f"FD {inr_compact(f['fd_balance'])} | MF {inr_compact(f['mf_balance'])}",
                f"  EMIs {inr(f['emi_total'])}/mo ({f['foir']:.0%} of income) | card util {f['cc_util']:.0%}"
                + (" | loan closing soon" if f["own_loan_closing_days"] is not None else ""),
                f"  Signals 30d: logins {f['app_logins_30d']}, loan pages {f['loan_views_30d']}, EMI calc {f['emi_calc_30d']}, "
                f"card pages {f['cc_views_30d']}, invest pages {f['invest_views_30d']}",
                f"  Reachability: WhatsApp {'yes' if f['whatsapp_opt_in'] else 'NO'}, DND {'yes' if f['dnd'] else 'no'}, "
                f"KYC {'ok' if f['kyc_ok'] else 'PENDING'}, last contacted {p['last_contacted'] or 'never'}"]
        for fam, x in p["families"].items():
            out.append(f"  {FAMILY_LABEL[fam]:<14} P(30d) {x['p30']:.0%} | "
                       + ("eligible, " + _offer_str(fam, {'offer_amount': x['offer_amount'], 'rate': 0, 'emi': 0, 'tenure_months': 0}).split(' @')[0]
                          if x["eligible"] else "not eligible: " + "; ".join(x["fail_reasons"]))
                       + (f" | {x['reasons'][0]}" if x["reasons"] else ""))
        out.append("")
    return out


def render(intent: Intent, session: SessionState, rep: ExecutionReport, res: Resolution,
           llm_name: str) -> str:
    if rep.error:
        return f"Something went wrong while working on that: {rep.error}\nNothing was sent."
    out: list[str] = []
    for mention, cands in res.ambiguous.items():
        out.append(f"'{mention}' matches several customers - which one do you mean? "
                   + "; ".join(f"{c['name']} ({c['customer_id']})" for c in cands))
    if res.unresolved:
        out.append("I could not find: " + ", ".join(res.unresolved) + " (in your book / in the current list).")
    if rep.halted:
        out.append(rep.halted)
        out += [f"- {n}" for n in rep.notes if n != rep.halted]
        out.append("Try loosening a filter or asking about a different product.")
        return "\n".join(out)

    goal = intent.goals[0] if intent.goals else "help"
    a = session.artifacts
    if goal == "explanation" and "explanation" in a:
        out += _explain_section(session)
    elif goal == "profile" and "profile" in a:
        out += _profile_section(session)
    elif goal in ("shortlist", "recommendations", "messages", "export") and "shortlist" in a:
        focus = res.ids if (intent.regenerate and res.ids and goal == "messages") else None
        out += _shortlist_section(session, with_detail=goal in ("messages", "recommendations", "export"), focus=focus)
        if goal == "export" and "export" in a:
            e = a["export"]
            out.append(f"Exported {e['count']} draft(s) (status PENDING_RM_APPROVAL):")
            out += [f"  {k.upper()}: {v}" for k, v in e["files"].items()]
    elif not out:
        out.append(HELP)

    notes = [*intent.notes, *rep.notes]
    notes += [w for w in rep.warnings if w not in notes]
    sl = a.get("shortlist")
    if sl and sl["relaxed"]:
        notes += [n for n in sl["relaxed"] if n not in notes]
    if notes:
        out += ["Notes:"] + [_wrap("- " + n, "  ") for n in dict.fromkeys(notes)]
    if goal in ("shortlist", "recommendations", "messages") and "shortlist" in a:
        hint = "Drafts are NOT sent - review, then say 'export' to save them to the outbox. " if goal == "messages" else \
            "Say 'generate messages' to draft WhatsApp outreach. "
        out.append(hint + "Ask 'why is #1 on top?', or tweak: 'in Hindi for the top 3', 'only Mumbai', 'top 5'.")
    return "\n".join(l for l in out).rstrip()


def format_plan(steps: list[dict[str, Any]]) -> str:
    if not steps:
        return "  (nothing to run - every requested artifact is already up to date)"
    return "\n".join(f"  {s['id']:>3}. {s['tool']:<20} {s['why']}" for s in steps)


def format_trace(events: list[dict[str, Any]]) -> str:
    lines = []
    for e in events:
        k = e["kind"]
        if k == "intent":
            lines.append(f"  intent[{e['source']}] goals={e['goals']} patch={e['patch']} filters={e['filters']} "
                         f"targets={e['targets']}")
        elif k == "invalidate":
            lines.append(f"  state: params changed {e['changed']} -> invalidated {e['dropped'] or 'nothing'}")
        elif k == "plan":
            lines.append("  plan: " + " -> ".join(e["tools"]) if e["tools"] else "  plan: (empty)")
        elif k == "step_end":
            lines.append(f"  [{e['step']}] {e['tool']:<20} {e['ms']:>7.1f} ms  {e['summary']}")
        elif k == "step_error":
            lines.append(f"  [{e['step']}] {e['tool']} ERROR {e['error']}")
        elif k == "critic":
            lines.append(f"  critic: {e['note']}")
        elif k == "replan":
            lines.append(f"  replan: +{e['added']}")
        elif k == "halt":
            lines.append(f"  halt: {e['reason']}")
    return "\n".join(lines)
