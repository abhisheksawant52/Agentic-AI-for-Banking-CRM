"""Data-retrieval tools: who can we talk about, and what do we know about them?"""
from __future__ import annotations

from collections import Counter
from datetime import date

from ..domain.compliance import CONTACT_REASON_TEXT, check_contactability
from ..domain.eligibility import check_eligibility
from ..domain.features import build_features
from ..domain.value import score_value
from .base import Tool, ToolContext, ToolResult


class SearchCustomers(Tool):
    name = "search_customers"
    description = ("Query the CRM for the RM's own customers that match the filters (city, segment, income, ...), "
                   "then apply contactability policy: channel consent, DND registry, KYC and contact-frequency cap.")
    provides = ("candidates",)
    params = ("filters", "channel")

    def run(self, ctx: ToolContext) -> ToolResult:
        policy = ctx.settings.policy
        filters, channel = ctx.params["filters"], ctx.params["channel"]
        rows = ctx.repo.list_customers(filters)
        as_of = ctx.repo.as_of
        ids, excluded = [], {}
        for r in rows:
            gap = (as_of - date.fromisoformat(r["last_contacted"])).days if r["last_contacted"] else None
            why = check_contactability(
                {"kyc_ok": r["kyc_status"] == "verified", "dnd": bool(r["dnd"]),
                 "whatsapp_opt_in": bool(r["whatsapp_opt_in"]), "days_since_contact": gap}, policy, channel)
            if why:
                excluded[r["customer_id"]] = why
            else:
                ids.append(r["customer_id"])
        book = ctx.repo.book_size()
        reason_counts = Counter(c for v in excluded.values() for c in v)
        cand = {"ids": ids, "excluded": excluded, "book_size": book, "filter_matches": len(rows),
                "filters": filters, "channel": channel,
                "names": {r["customer_id"]: f"{r['first_name']} {r['last_name']}" for r in rows}}
        parts = ", ".join(f"{CONTACT_REASON_TEXT[k].lower()}: {n}" for k, n in reason_counts.most_common())
        return ToolResult({"candidates": cand},
                          f"{len(rows)} of {book} customers match the filters; {len(ids)} are contactable on {channel}"
                          + (f" (excluded - {parts})" if parts else ""),
                          stats={"book": book, "matches": len(rows), "contactable": len(ids),
                                 "excluded": dict(reason_counts)})


class BuildFeatures(Tool):
    name = "build_features"
    description = ("Fetch accounts, loans, card, 6 months of transactions, digital events and campaign history for the "
                   "candidates and turn them into behavioural features (cash-flow, life-event, EMI burden, intent).")
    requires = ("candidates",)
    provides = ("features",)

    def run(self, ctx: ToolContext) -> ToolResult:
        ids = ctx.artifact("candidates")["ids"]
        bundles = ctx.repo.bundles(ids)
        as_of = ctx.repo.as_of
        feats = {cid: build_features(b, as_of) for cid, b in bundles.items()}
        n_txn = sum(len(b["txns"]) for b in bundles.values())
        return ToolResult({"features": feats},
                          f"Built features for {len(feats)} customers from {n_txn:,} transactions",
                          stats={"customers": len(feats), "transactions": n_txn})


class CustomerProfile(Tool):
    name = "customer_profile"
    description = ("Full 360-degree snapshot of named customers from the RM's book: holdings, cash-flow, signals, and "
                   "eligibility/propensity per product family.")
    provides = ("profile",)
    accepts_targets = True

    def run(self, ctx: ToolContext) -> ToolResult:
        from .scoring import PROPENSITY_MODEL
        ids = ctx.args.get("targets") or []
        bundles = ctx.repo.bundles(ids)
        as_of, policy = ctx.repo.as_of, ctx.settings.policy
        out, missing = {}, []
        for cid in ids:
            if cid not in bundles:
                missing.append(cid)
                continue
            b = bundles[cid]
            f = build_features(b, as_of)
            fams = {}
            for fam in ("personal_loan", "credit_card", "fixed_deposit"):
                e = check_eligibility(fam, f, policy)
                p = PROPENSITY_MODEL.score(fam, f)
                fams[fam] = {"eligible": e["eligible"], "fail_reasons": e["fail_reasons"],
                             "offer_amount": e["offer_amount"], "p30": p["p30"], "reasons": p["reasons"][:3],
                             "risks": p["risks"][:2]}
            out[cid] = {"features": f, "value": score_value(f, policy), "families": fams,
                        "loans": [{k: l[k] for k in ("loan_type", "lender", "is_own_bank", "outstanding", "emi",
                                                     "interest_rate", "remaining_months")} for l in b["loans"]],
                        "campaigns": b["campaigns"][-5:], "last_contacted": b["customer"]["last_contacted"]}
        warn = [f"{c} is not in your book" for c in missing]
        return ToolResult({"profile": out}, f"Loaded {len(out)} customer profile(s)", warnings=warn)
