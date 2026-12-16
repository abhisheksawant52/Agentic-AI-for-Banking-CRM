"""Analytics tools: value, eligibility, propensity, and the ranking that combines them."""
from __future__ import annotations

from typing import Any

from ..domain.eligibility import check_eligibility
from ..domain.recommend import expected_annual_revenue, pick_offer
from ..domain.scorecards import HORIZON_DAYS, ScorecardModel, horizon_adjust
from ..domain.value import score_value
from .base import Tool, ToolContext, ToolResult

PROPENSITY_MODEL = ScorecardModel()       # swap for a trained model implementing PropensityModel


class ScoreValue(Tool):
    name = "score_value"
    description = ("Score customer value 0-100 from balances, underwriting income, product depth, tenure and "
                   "primary-bank behaviour; assign a tier and a high-value flag.")
    requires = ("features",)
    provides = ("value_scores",)

    def run(self, ctx: ToolContext) -> ToolResult:
        policy = ctx.settings.policy
        out = {cid: score_value(f, policy) for cid, f in ctx.artifact("features").items()}
        hv = sum(v["high_value"] for v in out.values())
        return ToolResult({"value_scores": out},
                          f"Scored value for {len(out)} customers; {hv} at or above the high-value bar "
                          f"({policy.value_threshold:g})", stats={"high_value": hv})


class CheckEligibility(Tool):
    name = "check_eligibility"
    description = ("Apply underwriting policy (KYC, age, credit score, delinquency, income, FOIR headroom) and size a "
                   "pre-approved offer: amount, rate, tenure, EMI. Falls back to a secured offer when possible.")
    requires = ("features",)
    provides = ("eligibility",)
    params = ("product",)

    def run(self, ctx: ToolContext) -> ToolResult:
        fam, policy = ctx.params["product"], ctx.settings.policy
        out = {cid: check_eligibility(fam, f, policy) for cid, f in ctx.artifact("features").items()}
        ok = sum(e["eligible"] for e in out.values())
        fb = sum((not e["eligible"]) and bool(e.get("fallback")) for e in out.values())
        return ToolResult({"eligibility": out},
                          f"{ok} of {len(out)} eligible for {fam.replace('_', ' ')}"
                          + (f"; {fb} more qualify for a secured alternative" if fb else ""),
                          stats={"eligible": ok, "fallback": fb})


class ScorePropensity(Tool):
    name = "score_propensity"
    description = ("Estimate P(customer converts within the horizon) with an explainable scorecard: every fired rule "
                   "contributes log-odds and a human-readable reason; 30-day odds are rescaled to the horizon.")
    requires = ("features",)
    provides = ("propensity",)
    params = ("product", "horizon")

    def run(self, ctx: ToolContext) -> ToolResult:
        fam, horizon = ctx.params["product"], ctx.params["horizon"]
        days = HORIZON_DAYS[horizon]
        out = {}
        for cid, f in ctx.artifact("features").items():
            s = PROPENSITY_MODEL.score(fam, f)
            s["horizon_days"] = days
            s["p"] = round(horizon_adjust(s["p30"], days), 4)
            out[cid] = s
        ps = sorted((s["p"] for s in out.values()), reverse=True)
        top = ps[0] if ps else 0.0
        med = ps[len(ps) // 2] if ps else 0.0
        return ToolResult({"propensity": out},
                          f"Scored {len(out)} customers over a {days}-day horizon (median {med:.0%}, max {top:.0%})",
                          stats={"median": med, "max": top})


class SelectShortlist(Tool):
    name = "select_shortlist"
    description = ("Combine value, eligibility and propensity: apply the high-value and likelihood floors, rank by "
                   "expected value (P x annual revenue) and keep the top N, recording why everyone else was dropped.")
    requires = ("candidates", "features", "value_scores", "eligibility", "propensity")
    provides = ("shortlist",)
    params = ("product", "top_n", "high_value_only", "value_threshold", "min_propensity", "rank_by")

    def run(self, ctx: ToolContext) -> ToolResult:
        p = {**ctx.params, **ctx.args}                       # critic overrides win
        cand, feats = ctx.artifact("candidates"), ctx.artifact("features")
        vals, elig, prop = ctx.artifact("value_scores"), ctx.artifact("eligibility"), ctx.artifact("propensity")
        fam, top_n, floor, thr = p["product"], int(p["top_n"]), float(p["min_propensity"]), float(p["value_threshold"])

        dropped: dict[str, dict[str, str]] = {}
        rows: list[dict[str, Any]] = []
        n_value = n_elig = 0
        near_miss = 0
        for cid in cand["ids"]:
            v, e, pr, f = vals[cid], elig[cid], prop[cid], feats[cid]
            if p["high_value_only"] and v["score"] < thr:
                dropped[cid] = {"stage": "not_high_value", "detail": f"Value score {v['score']} is below {thr:g}"}
                continue
            n_value += 1
            offer, source = pick_offer(e)
            if offer is None:
                dropped[cid] = {"stage": "ineligible", "detail": "; ".join(e["fail_reasons"])}
                continue
            n_elig += 1
            if pr["p"] < floor:
                dropped[cid] = {"stage": "low_propensity",
                                "detail": f"P(convert) {pr['p']:.0%} is below the {floor:.0%} floor"}
                if pr["p"] >= 0.5 * floor:
                    near_miss += 1
                continue
            rev = expected_annual_revenue(fam, offer, source)
            rows.append({
                "customer_id": cid, "name": cand["names"][cid], "first_name": f["first_name"], "city": f["city"],
                "segment": f["segment"], "tier": v["tier"], "value_score": v["score"],
                "p": pr["p"], "p30": pr["p30"], "annual_revenue": round(rev, 0),
                "expected_value": round(pr["p"] * rev, 0),
                "offer": {"offer_amount": offer["offer_amount"], "rate": offer["rate"],
                          "tenure_months": offer["tenure_months"], "emi": offer["emi"], "source": source},
                "reasons": pr["reasons"][:3], "risks": pr["risks"][:2],
            })
        key = {"expected_value": lambda r: -r["expected_value"], "likelihood": lambda r: -r["p"],
               "value": lambda r: -r["value_score"]}[p["rank_by"]]
        rows.sort(key=lambda r: (key(r), -r["expected_value"]))      # ties broken by expected value
        selected = rows[:top_n]
        for i, r in enumerate(rows[top_n:], start=top_n + 1):
            dropped[r["customer_id"]] = {"stage": "ranked_below_cutoff",
                                         "detail": f"Ranked #{i}; only the top {top_n} are kept"}
        for i, r in enumerate(selected, start=1):
            r["rank"] = i

        funnel = {"book": cand["book_size"], "filter_matches": cand["filter_matches"],
                  "contactable": len(cand["ids"]),
                  "high_value": n_value if p["high_value_only"] else None,
                  "eligible": n_elig, "above_floor": len(rows), "selected": len(selected)}
        shortlist = {"rows": selected, "funnel": funnel, "dropped": dropped,
                     "applied": {"top_n": top_n, "min_propensity": floor, "value_threshold": thr,
                                 "high_value_only": bool(p["high_value_only"]), "rank_by": p["rank_by"]},
                     "diagnostics": {"shortfall": max(0, top_n - len(rows)), "near_miss_propensity": near_miss},
                     "relaxed": list(ctx.args.get("relaxed_notes", []))}
        return ToolResult({"shortlist": shortlist},
                          f"Selected {len(selected)} of {len(rows)} qualifying customers "
                          f"(floor {floor:.0%}, ranked by {p['rank_by'].replace('_', ' ')})",
                          stats={"selected": len(selected), "qualifying": len(rows), **funnel})
