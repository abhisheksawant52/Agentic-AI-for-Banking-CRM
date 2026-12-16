"""Feature engineering: raw CRM rows -> one flat, JSON-serialisable feature dict per customer.

All behavioural signals are computed over 30-day "cycles" counted back from the
data snapshot date (`as_of`), not calendar months, so a partial current month
never distorts a trend.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import mean
from typing import Any

# Categories of debit that are *not* lifestyle spend.
NON_SPEND = {"emi", "cc_bill", "investment", "rent", "insurance", "transfer_out"}
# Debits that can signal a one-off funding need.
EVENT_CATEGORIES = {"wedding", "medical", "education", "home_improvement",
                    "travel", "electronics", "jewellery"}
DISCRETIONARY = {"dining", "shopping", "entertainment", "travel", "electronics", "jewellery"}
CORE_INFLOW = {"salary", "business_receipt"}

FAMILY_CODE = {"personal_loan": "pl", "credit_card": "cc", "fixed_deposit": "fd"}


def _days_ago(iso: str, as_of: date) -> int:
    return (as_of - date.fromisoformat(iso)).days


def _avg(xs: list[float]) -> float:
    return float(mean(xs)) if xs else 0.0


def build_features(bundle: dict[str, Any], as_of: date) -> dict[str, Any]:
    c = bundle["customer"]
    txns, events, campaigns = bundle["txns"], bundle["events"], bundle["campaigns"]
    accounts, loans, card = bundle["accounts"], bundle["loans"], bundle["card"]

    # ---------------------------------------------------------------- cash-flow
    salary = defaultdict(float)
    inflow = defaultdict(float)
    spend = defaultdict(float)
    spend_total = 0.0
    travel_dining = 0.0
    discretionary = 0.0
    for t in txns:
        b = _days_ago(t["txn_date"], as_of) // 30
        if b > 5:
            continue
        if t["direction"] == "CR":
            if t["category"] == "salary":
                salary[b] += t["amount"]
            if t["category"] in CORE_INFLOW:
                inflow[b] += t["amount"]
        elif t["category"] not in NON_SPEND:
            spend[b] += t["amount"]
            spend_total += t["amount"]
            if t["category"] in ("travel", "dining"):
                travel_dining += t["amount"]
            if t["category"] in DISCRETIONARY:
                discretionary += t["amount"]

    salary_months = sum(1 for b in range(6) if salary[b] > 0)
    salary_avg = _avg([salary[b] for b in range(6) if salary[b] > 0])
    recent = [salary[b] for b in (0, 1) if salary[b] > 0]
    prior = [salary[b] for b in (2, 3, 4, 5) if salary[b] > 0]
    salary_growth = (_avg(recent) / _avg(prior) - 1.0) if recent and prior else 0.0
    avg_core_inflow = sum(inflow.values()) / 6.0

    declared = float(c["monthly_income"])
    if salary_months >= 3:
        observed = salary_avg
    elif avg_core_inflow > 0:
        observed = 0.65 * avg_core_inflow        # haircut for lumpy, non-salary inflows
    else:
        observed = 0.0
    income_uw = min(declared, observed) if observed > 0 else declared * 0.7

    avg_monthly_spend = spend_total / 6.0
    prior_spend = [spend[b] for b in range(1, 6) if spend[b] > 0]
    spend_spike = (spend[0] / _avg(prior_spend)) if prior_spend and _avg(prior_spend) > 0 else 1.0

    # -------------------------------------------------------- life-event signal
    event = None
    for t in txns:
        if t["direction"] != "DR" or t["category"] not in EVENT_CATEGORIES:
            continue
        d = _days_ago(t["txn_date"], as_of)
        if d > 45:
            continue
        ratio = t["amount"] / income_uw if income_uw else 0.0
        if ratio >= 0.4 and (event is None or t["amount"] > event["amount"]):
            event = {"category": t["category"], "amount": t["amount"], "days_ago": d, "ratio": ratio}

    # ------------------------------------------------------------------ balances
    liquid = sum(a["balance"] for a in accounts if a["account_type"] in ("savings", "current"))
    fd = sum(a["balance"] for a in accounts if a["account_type"] in ("fd", "rd"))
    mf = sum(a["balance"] for a in accounts if a["account_type"] == "mutual_fund")
    avg_bal_3m = sum(a["avg_balance_3m"] for a in accounts if a["account_type"] in ("savings", "current"))

    # --------------------------------------------------------------------- loans
    emi_total = sum(l["emi"] for l in loans)
    ext = [l for l in loans if not l["is_own_bank"]]
    own = [l for l in loans if l["is_own_bank"]]
    closing = [l["remaining_months"] * 30 for l in own if l["remaining_months"] <= 2]
    seasoned = [l for l in own if (l["tenure_months"] - l["remaining_months"]) >= 12
                and l["remaining_months"] >= 6 and l["dpd_max_12m"] == 0]
    own_pl = [l for l in own if l["loan_type"] == "personal"]
    max_dpd = max([l["dpd_max_12m"] for l in loans], default=0)

    # ---------------------------------------------------------------------- card
    cc_limit = float(card["credit_limit"]) if card else 0.0
    cc_out = float(card["outstanding"]) if card else 0.0
    cc_util = (cc_out / cc_limit) if cc_limit else 0.0

    # ------------------------------------------------------------------- digital
    ev = defaultdict(int)
    for e in events:
        if _days_ago(e["event_date"], as_of) <= 30:
            ev[e["event_type"]] += 1

    # ----------------------------------------------------------------- campaigns
    camp: dict[str, int] = defaultdict(int)
    for k in campaigns:
        age = _days_ago(k["campaign_date"], as_of)
        code = FAMILY_CODE.get(k["product"], "x")
        if age <= 90 and k["outcome"] == "declined":
            camp[f"{code}_declined_90d"] += 1
        if age <= 90 and k["outcome"] == "ignored":
            camp[f"{code}_ignored_90d"] += 1
        if k["outcome"] == "converted":
            camp[f"{code}_converted_before"] += 1
        if age <= 30:
            camp["campaigns_30d"] += 1
    last = c["last_contacted"]
    days_since_contact = _days_ago(last, as_of) if last else None

    f: dict[str, Any] = {
        # identity / profile (non-sensitive subset is what ever reaches an LLM)
        "customer_id": c["customer_id"], "first_name": c["first_name"], "last_name": c["last_name"],
        "gender": c["gender"], "age": c["age"], "city": c["city"], "segment": c["segment"],
        "employment_type": c["employment_type"], "preferred_language": c["preferred_language"],
        "tenure_months": c["tenure_months"], "rm_id": c["rm_id"],
        "credit_score": c["credit_score"], "kyc_ok": c["kyc_status"] == "verified",
        "whatsapp_opt_in": bool(c["whatsapp_opt_in"]), "dnd": bool(c["dnd"]),
        "days_since_contact": days_since_contact,
        # income & cash-flow
        "income_declared": declared, "income_uw": round(income_uw, 2),
        "salary_months": salary_months, "salary_growth": round(salary_growth, 4),
        "avg_monthly_spend": round(avg_monthly_spend, 2), "spend_spike": round(spend_spike, 3),
        "spend_ratio": round(avg_monthly_spend / income_uw, 3) if income_uw else 0.0,
        "travel_dining_share": round(travel_dining / spend_total, 3) if spend_total else 0.0,
        "discretionary_share": round(discretionary / spend_total, 3) if spend_total else 0.0,
        # life event
        "life_event_category": event["category"] if event else None,
        "life_event_amount": round(event["amount"], 2) if event else 0.0,
        "life_event_days_ago": event["days_ago"] if event else None,
        "life_event_ratio": round(event["ratio"], 3) if event else 0.0,
        # balances
        "liquid_balance": round(liquid, 2), "fd_balance": round(fd, 2), "mf_balance": round(mf, 2),
        "total_balance": round(liquid + fd + mf, 2), "avg_balance_3m": round(avg_bal_3m, 2),
        "liquidity_months": round(liquid / income_uw, 2) if income_uw else 0.0,
        "cash_stress": bool(income_uw and liquid < 0.8 * income_uw),
        # loans
        "n_loans": len(loans), "emi_total": round(emi_total, 2),
        "foir": round(emi_total / income_uw, 4) if income_uw else 1.0,
        "ext_loan_max_rate": max([l["interest_rate"] for l in ext], default=0.0),
        "ext_outstanding": round(sum(l["outstanding"] for l in ext), 2),
        "has_own_loan": bool(own),
        "own_loan_closing_days": min(closing) if closing else None,
        "own_seasoned_loan": bool(seasoned),
        "has_own_pl": bool(own_pl),
        "own_pl_outstanding_ratio": round(max((l["outstanding"] / l["principal"] for l in own_pl),
                                              default=0.0), 3),
        "max_dpd_12m": max_dpd,
        # card
        "has_card": card is not None, "cc_limit": cc_limit, "cc_util": round(cc_util, 3),
        "cc_revolving": bool(card and card["revolving"]),
        # digital engagement (30d)
        "app_logins_30d": ev["login"], "loan_views_30d": ev["loan_page_view"],
        "emi_calc_30d": ev["emi_calculator"], "cc_views_30d": ev["credit_card_page_view"],
        "invest_views_30d": ev["invest_page_view"],
        # campaigns
        "campaigns_30d": camp["campaigns_30d"],
    }
    for code in ("pl", "cc", "fd"):
        f[f"{code}_declined_90d"] = camp[f"{code}_declined_90d"]
        f[f"{code}_ignored_90d"] = camp[f"{code}_ignored_90d"]
        f[f"{code}_converted_before"] = camp[f"{code}_converted_before"]
    return f
