"""Product eligibility and pre-approved offer sizing.

Eligibility is a hard gate (policy), separate from propensity (likelihood):
a customer can be very likely to want a loan and still not be offerable one.
"""
from __future__ import annotations

from typing import Any

from ..config import Policy


def emi_for(principal: float, annual_rate_pct: float, months: int) -> float:
    r = annual_rate_pct / 1200.0
    if r == 0:
        return principal / months
    k = (1 + r) ** months
    return principal * r * k / (k - 1)


def principal_for(emi: float, annual_rate_pct: float, months: int) -> float:
    r = annual_rate_pct / 1200.0
    if r == 0:
        return emi * months
    k = (1 + r) ** months
    return emi * (k - 1) / (r * k)


def _round_down(x: float, step: float) -> float:
    return float(int(x // step) * step)


def pl_rate(f: dict[str, Any]) -> float:
    s = f["credit_score"]
    rate = 10.49 if s >= 800 else 11.49 if s >= 760 else 12.49 if s >= 730 else 13.99
    if f["salary_months"] >= 4:
        rate -= 0.50                      # salary account relationship discount
    if f["segment"] in ("priority", "private"):
        rate -= 0.25
    return round(max(rate, 10.49), 2)


def _check_personal_loan(f: dict[str, Any], p: Policy) -> dict[str, Any]:
    fails: list[str] = []
    if not f["kyc_ok"]:
        fails.append("KYC not verified")
    if f["age"] < p.pl_min_age:
        fails.append(f"Age below {p.pl_min_age}")
    if f["credit_score"] < p.pl_min_credit_score:
        fails.append(f"Credit score below {p.pl_min_credit_score}")
    if f["max_dpd_12m"] >= 30:
        fails.append("Delinquency (30+ DPD) in the last 12 months")
    if f["income_uw"] < p.pl_min_income:
        fails.append("Underwriting income below minimum")

    rate = pl_rate(f)
    tenure = p.pl_default_tenure_months
    # age + tenure must not run past the policy maximum
    while tenure > 12 and f["age"] + tenure / 12.0 > p.pl_max_age_at_maturity:
        tenure -= 12
    if f["age"] + tenure / 12.0 > p.pl_max_age_at_maturity:
        fails.append("Loan would mature beyond maximum age")

    income = f["income_uw"]
    capacity_emi = max(0.0, p.pl_max_foir * income - f["emi_total"])
    by_foir = principal_for(capacity_emi, rate, tenure)
    multiple = 15 if f["credit_score"] >= 760 else 12 if f["credit_score"] >= 730 else 10
    cap = p.pl_max_offer_private if f["segment"] == "private" else p.pl_max_offer
    offer = _round_down(min(multiple * income, by_foir, cap), 10_000)
    if offer < p.pl_min_offer:
        fails.append("Insufficient repayment headroom (FOIR) for the minimum loan")
        offer = 0.0
    emi = emi_for(offer, rate, tenure) if offer else 0.0

    # Not eligible for an *unsecured* loan, but an FD can secure one (Loan Against FD).
    fallback = None
    if fails and f["kyc_ok"] and f["fd_balance"] >= 100_000 and f["max_dpd_12m"] < 30:
        fallback = {"variant": "laf", "offer_amount": _round_down(min(0.8 * f["fd_balance"], 5_000_000), 10_000),
                    "rate": 9.5, "tenure_months": 36, "emi": 0.0,
                    "why": "Secured by the customer's own FD (up to 80% of FD value)"}
    return {
        "family": "personal_loan", "eligible": not fails, "fail_reasons": fails,
        "offer_amount": offer if not fails else 0.0, "rate": rate, "tenure_months": tenure,
        "emi": round(emi, 0) if not fails else 0.0,
        "foir_before": round(f["foir"], 3),
        "foir_after": round((f["emi_total"] + emi) / income, 3) if income and not fails else None,
        "headroom_emi": round(capacity_emi, 0),
        "fallback": fallback,
    }


def _check_credit_card(f: dict[str, Any], p: Policy) -> dict[str, Any]:
    fails = []
    if not f["kyc_ok"]:
        fails.append("KYC not verified")
    if f["credit_score"] < p.cc_min_credit_score:
        fails.append(f"Credit score below {p.cc_min_credit_score}")
    if f["income_uw"] < p.cc_min_income:
        fails.append("Income below card minimum")
    if f["max_dpd_12m"] >= 30:
        fails.append("Delinquency (30+ DPD) in the last 12 months")
    if f["foir"] > 0.6:
        fails.append("Obligations too high")
    limit = _round_down(min(f["income_uw"] * 3, 1_000_000), 10_000)
    return {"family": "credit_card", "eligible": not fails, "fail_reasons": fails,
            "offer_amount": limit if not fails else 0.0, "rate": 0.0, "tenure_months": 0, "emi": 0.0,
            "fallback": None}


def _check_fixed_deposit(f: dict[str, Any], p: Policy) -> dict[str, Any]:
    fails = []
    if not f["kyc_ok"]:
        fails.append("KYC not verified")
    idle = max(0.0, f["liquid_balance"] - 2 * f["income_uw"])   # keep two months of income liquid
    ticket = _round_down(min(idle * 0.6, 2_500_000), 10_000)
    if ticket < 25_000:
        fails.append("No meaningful idle balance to deploy")
    return {"family": "fixed_deposit", "eligible": not fails, "fail_reasons": fails,
            "offer_amount": ticket if not fails else 0.0, "rate": 7.25, "tenure_months": 12, "emi": 0.0,
            "fallback": None}


_CHECKS = {
    "personal_loan": _check_personal_loan,
    "credit_card": _check_credit_card,
    "fixed_deposit": _check_fixed_deposit,
}


def check_eligibility(family: str, f: dict[str, Any], policy: Policy) -> dict[str, Any]:
    return _CHECKS[family](f, policy)
