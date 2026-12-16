from __future__ import annotations

from ..domain.catalog import FAMILIES
from ..domain.eligibility import check_eligibility
from ..domain.recommend import pick_offer, recommend
from .base import Tool, ToolContext, ToolResult
from .scoring import PROPENSITY_MODEL


class RecommendProducts(Tool):
    name = "recommend_products"
    description = ("For each shortlisted customer pick the best-fitting product *variant* (e.g. instant pre-approved loan "
                   "vs. loan transfer + top-up vs. loan against FD), suggest attach-ons, and flag other products "
                   "they are likely to want (cross-sell).")
    requires = ("shortlist", "features", "eligibility")
    provides = ("recommendations",)
    params = ("product",)

    def run(self, ctx: ToolContext) -> ToolResult:
        fam, policy = ctx.params["product"], ctx.settings.policy
        feats, elig = ctx.artifact("features"), ctx.artifact("eligibility")
        catalog = {p["variant"]: p for p in ctx.repo.catalog()}
        recs, variants = {}, {}
        for row in ctx.artifact("shortlist")["rows"]:
            cid = row["customer_id"]
            f = feats[cid]
            offer, source = pick_offer(elig[cid])
            cross = {}
            for other in FAMILIES:
                if other == fam:
                    continue
                e = check_eligibility(other, f, policy)
                cross[other] = {"p30": PROPENSITY_MODEL.score(other, f)["p30"], "eligible": e["eligible"]}
            recs[cid] = recommend(fam, f, offer, source, cross, catalog)
            variants[recs[cid]["variant"]] = variants.get(recs[cid]["variant"], 0) + 1
        mix = ", ".join(f"{n}x {v}" for v, n in sorted(variants.items(), key=lambda kv: -kv[1]))
        return ToolResult({"recommendations": recs},
                          f"Recommended products for {len(recs)} customers ({mix or 'none'})",
                          stats={"variants": variants})
