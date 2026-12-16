"""Output tools: explain a ranking decision, and export approved drafts for the RM."""
from __future__ import annotations

import csv
import json
from datetime import datetime

from ..domain.compliance import CONTACT_REASON_TEXT
from ..domain.value import WEIGHTS
from .base import Tool, ToolContext, ToolResult


class ExplainCustomer(Tool):
    name = "explain_customer"
    description = ("Explain, from the stored scoring artifacts, why a customer is (or is not) on the shortlist: value "
                   "components, propensity rule contributions, eligibility, offer sizing, exclusion reason. "
                   "No recomputation, so the explanation is exactly what drove the ranking.")
    requires = ("shortlist",)
    provides = ("explanation",)
    accepts_targets = True

    def run(self, ctx: ToolContext) -> ToolResult:
        sl = ctx.artifact("shortlist")
        cand = ctx.artifact("candidates")
        vals = ctx.maybe("value_scores") or {}
        elig, prop = ctx.maybe("eligibility") or {}, ctx.maybe("propensity") or {}
        recs = ctx.maybe("recommendations") or {}
        rows = {r["customer_id"]: r for r in sl["rows"]}
        ids = ctx.args.get("targets") or [r["customer_id"] for r in sl["rows"]][:3]
        in_book = ctx.repo.customers_by_ids(list(ids))
        items = []
        for cid in ids:
            if cid not in in_book:
                items.append({"customer_id": cid, "status": "not_in_book",
                              "detail": "This customer is not in your book, so I cannot access their data."})
                continue
            c = in_book[cid]
            name = f"{c['first_name']} {c['last_name']}"
            base = {"customer_id": cid, "name": name}
            if cid in rows:
                r = rows[cid]
                pr = prop.get(cid, {})
                items.append({**base, "status": "shortlisted", "rank": r["rank"], "row": r,
                              "value": vals.get(cid), "weights": WEIGHTS,
                              "propensity": {k: pr.get(k) for k in ("p30", "p", "horizon_days", "intercept", "logit",
                                                                    "contributions")},
                              "eligibility": elig.get(cid), "recommendation": recs.get(cid),
                              "applied": sl["applied"]})
            elif cid in cand["excluded"]:
                items.append({**base, "status": "excluded_contact",
                              "detail": "; ".join(CONTACT_REASON_TEXT[x] for x in cand["excluded"][cid])})
            elif cid in sl["dropped"]:
                d = sl["dropped"][cid]
                items.append({**base, "status": d["stage"], "detail": d["detail"],
                              "value": vals.get(cid), "eligibility": elig.get(cid),
                              "propensity": {k: prop.get(cid, {}).get(k) for k in ("p30", "p", "contributions")}})
            else:
                items.append({**base, "status": "filtered_out",
                              "detail": "Did not match the current search filters."})
        method = {"funnel": sl["funnel"], "applied": sl["applied"], "relaxed": sl["relaxed"]}
        return ToolResult({"explanation": {"items": items, "method": method}},
                          f"Prepared explanations for {len(items)} customer(s)")


class ExportDrafts(Tool):
    name = "export_drafts"
    description = ("Write the compliance-approved drafts to the outbox (CSV for the RM, JSON with full audit data) with "
                   "status PENDING_RM_APPROVAL. Nothing is ever sent automatically: a human sends or approves.")
    requires = ("messages", "shortlist", "recommendations")
    provides = ("export",)
    params = ("export_format",)
    accepts_targets = True

    def run(self, ctx: ToolContext) -> ToolResult:
        sl, msgs, recs = ctx.artifact("shortlist"), ctx.artifact("messages"), ctx.artifact("recommendations")
        only = set(ctx.args.get("targets") or [])
        entries, skipped = [], []
        for r in sl["rows"]:
            cid = r["customer_id"]
            if only and cid not in only:
                continue
            m = msgs.get(cid)
            if not m or m["status"] != "OK":
                skipped.append(cid)
                continue
            rec = recs[cid]
            entries.append({"rank": r["rank"], "customer_id": cid, "name": r["name"], "tier": r["tier"],
                            "p_convert": r["p"], "product": rec["product_name"], "variant": rec["variant"],
                            "offer_amount": rec["offer"]["offer_amount"], "rate": rec["offer"]["rate"],
                            "language": m["language"], "writer": m["source"], "message": m["text"],
                            "compliance_warnings": [w["detail"] for w in m["warnings"]],
                            "status": "PENDING_RM_APPROVAL"})
        out_dir = ctx.settings.outbox_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = out_dir / f"outreach_{ctx.settings.rm_id}_{stamp}"
        paths: dict[str, str] = {}
        fmt = ctx.params["export_format"]
        if "csv" in fmt:
            with base.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=[k for k in entries[0]] if entries else ["rank"])
                w.writeheader()
                w.writerows({**e, "compliance_warnings": "; ".join(e["compliance_warnings"])} for e in entries)
            paths["csv"] = str(base.with_suffix(".csv"))
        if "json" in fmt:
            doc = {"generated_at": datetime.now().isoformat(timespec="seconds"), "rm_id": ctx.settings.rm_id,
                   "session": ctx.session.session_id, "parameters": ctx.session.params,
                   "funnel": sl["funnel"], "entries": entries}
            base.with_suffix(".json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
            paths["json"] = str(base.with_suffix(".json"))
        warn = [f"{len(skipped)} draft(s) were not exported (blocked by compliance)"] if skipped else []
        return ToolResult({"export": {"files": paths, "count": len(entries), "skipped": skipped}},
                          f"Exported {len(entries)} draft(s) pending RM approval", warnings=warn)
