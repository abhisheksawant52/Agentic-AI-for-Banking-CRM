"""Explainable propensity scorecards.

A scorecard is a logistic model whose coefficients are *written down* as rules:

    log-odds = intercept + sum(weight of every rule that fires)
    P(convert in 30 days) = sigmoid(log-odds)

Every fired rule carries a human-readable reason, so an RM can see *why* a
customer scores high (and what is holding them back). Adding a product means
adding a `Scorecard`; nothing else in the pipeline changes.

Trade-off: the weights are expert priors, not fitted on real conversion data
(there is none in this exercise). `PropensityModel` below is the seam where a
trained model (e.g. gradient boosting) can replace the scorecard.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Rule:
    code: str
    weight: float
    when: Callable[[dict[str, Any]], bool]
    reason: str


@dataclass(frozen=True)
class Scorecard:
    family: str
    intercept: float
    rules: tuple[Rule, ...]


class PropensityModel(Protocol):
    def score(self, family: str, features: dict[str, Any]) -> dict[str, Any]: ...


def _g(f: dict[str, Any], k: str) -> float:
    v = f.get(k)
    return 0.0 if v is None else v


R = Rule

PERSONAL_LOAN = Scorecard("personal_loan", -3.2, (
    # ---- demand signals (positive)
    R("emi_calc_multi", 1.5, lambda f: f["emi_calc_30d"] >= 2,
      "Used the EMI calculator {emi_calc_30d}x in the last 30 days"),
    R("emi_calc_once", 0.9, lambda f: f["emi_calc_30d"] == 1,
      "Used the EMI calculator in the last 30 days"),
    R("loan_pages_multi", 1.0, lambda f: f["loan_views_30d"] >= 3,
      "Viewed loan pages {loan_views_30d}x in the last 30 days"),
    R("loan_pages_some", 0.5, lambda f: 1 <= f["loan_views_30d"] < 3,
      "Browsed loan pages recently"),
    R("life_event_large", 1.2, lambda f: _g(f, "life_event_ratio") >= 1.0,
      "Large {life_event_category} spend (~{life_event_ratio:.1f}x monthly income) {life_event_days_ago} days ago"),
    R("life_event_medium", 0.7, lambda f: 0.4 <= _g(f, "life_event_ratio") < 1.0,
      "Sizeable {life_event_category} spend {life_event_days_ago} days ago"),
    R("loan_closing", 1.0, lambda f: f["own_loan_closing_days"] is not None,
      "Existing loan with us closes in ~{own_loan_closing_days} days (proven repayer, EMI headroom frees up)"),
    R("card_pressure", 0.7, lambda f: f["cc_util"] >= 0.6,
      "High card utilisation ({cc_util:.0%}) - consolidation opportunity"),
    R("cash_tight", 0.6, lambda f: f["cash_stress"] and f["spend_spike"] >= 1.2,
      "Liquid balance is thin and spending is up vs. recent months"),
    R("salary_growth", 0.4, lambda f: f["salary_growth"] >= 0.10,
      "Salary credits up {salary_growth:.0%} recently"),
    R("primary_bank", 0.5, lambda f: f["salary_months"] >= 5,
      "Salary credited with us in {salary_months} of the last 6 months"),
    R("external_high_rate", 0.5, lambda f: f["ext_loan_max_rate"] >= 13.0,
      "Pays {ext_loan_max_rate:.1f}% on a loan elsewhere - transfer opportunity"),
    R("prior_pl_customer", 0.6, lambda f: f["pl_converted_before"] >= 1,
      "Has taken a personal loan with us before"),
    R("strong_credit", 0.3, lambda f: f["credit_score"] >= 780,
      "Strong credit profile - smooth approval expected"),
    # ---- headwinds (negative)
    R("foir_very_high", -1.3, lambda f: f["foir"] >= 0.50,
      "Existing EMIs already take {foir:.0%} of income"),
    R("foir_high", -0.4, lambda f: 0.35 <= f["foir"] < 0.50,
      "Existing EMIs take {foir:.0%} of income"),
    R("flush_with_cash", -0.9, lambda f: f["liquidity_months"] >= 6,
      "Holds {liquidity_months:.0f}+ months of income in liquid balance - little need for credit"),
    R("declined_recently", -1.0, lambda f: f["pl_declined_90d"] >= 1,
      "Declined a loan offer in the last 90 days"),
    R("ignored_repeatedly", -0.7, lambda f: f["pl_ignored_90d"] >= 2,
      "Ignored {pl_ignored_90d} loan offers in the last 90 days"),
    R("contact_fatigue", -0.5, lambda f: f["campaigns_30d"] >= 1,
      "Was already contacted in the last 30 days"),
    R("live_personal_loan", -0.8, lambda f: f["has_own_pl"] and f["own_pl_outstanding_ratio"] > 0.5,
      "Still repaying most of an existing personal loan with us"),
    R("age_edge", -0.3, lambda f: f["age"] < 25 or f["age"] > 55,
      "Age band converts less often for unsecured loans"),
))

CREDIT_CARD = Scorecard("credit_card", -2.8, (
    R("no_card", 1.0, lambda f: not f["has_card"], "No credit card with us yet"),
    R("travel_dining_heavy", 0.9, lambda f: f["travel_dining_share"] >= 0.25,
      "{travel_dining_share:.0%} of spend is travel and dining"),
    R("high_spend", 0.5, lambda f: f["spend_ratio"] >= 0.5,
      "Spends {spend_ratio:.0%} of income on cards-addressable categories"),
    R("card_pages_multi", 1.6, lambda f: f["cc_views_30d"] >= 3,
      "Viewed credit card pages {cc_views_30d}x in the last 30 days"),
    R("card_pages_some", 1.2, lambda f: 1 <= f["cc_views_30d"] < 3,
      "Viewed credit card pages recently"),
    R("strong_credit", 0.4, lambda f: f["credit_score"] >= 760, "Strong credit profile"),
    R("income_100k", 0.4, lambda f: f["income_uw"] >= 100_000, "Income supports a premium card"),
    R("well_served", -0.6, lambda f: f["has_card"] and f["cc_limit"] >= 3 * f["income_uw"],
      "Already holds a high-limit card with us"),
    R("revolving", -0.8, lambda f: f["cc_revolving"], "Carries revolving card dues"),
    R("foir_high", -0.7, lambda f: f["foir"] >= 0.50, "Existing EMIs take {foir:.0%} of income"),
    R("contact_fatigue", -0.5, lambda f: f["campaigns_30d"] >= 1, "Was contacted in the last 30 days"),
    R("declined_recently", -1.0, lambda f: f["cc_declined_90d"] >= 1, "Declined a card offer recently"),
    R("ignored_repeatedly", -0.6, lambda f: f["cc_ignored_90d"] >= 2, "Ignored repeated card offers"),
))

FIXED_DEPOSIT = Scorecard("fixed_deposit", -3.0, (
    R("idle_cash_high", 1.6, lambda f: f["liquidity_months"] >= 8,
      "Idle liquid balance worth {liquidity_months:.0f} months of income"),
    R("idle_cash_some", 0.9, lambda f: 4 <= f["liquidity_months"] < 8,
      "Liquid balance worth {liquidity_months:.0f} months of income"),
    R("invest_pages", 1.0, lambda f: f["invest_views_30d"] >= 1,
      "Browsed investment pages in the last 30 days"),
    R("no_fd_yet", 0.4, lambda f: f["fd_balance"] == 0, "No fixed deposit with us yet"),
    R("fd_repeat_buyer", 0.3, lambda f: f["fd_balance"] > 0, "Already invests in deposits with us"),
    R("age_45_plus", 0.4, lambda f: f["age"] >= 45, "Age band with a strong preference for fixed income"),
    R("salary_growth", 0.3, lambda f: f["salary_growth"] >= 0.10, "Salary credits up recently"),
    R("cash_stress", -1.5, lambda f: f["cash_stress"], "Liquid balance is thin"),
    R("borrowing_intent", -0.6, lambda f: f["loan_views_30d"] >= 2, "Actively exploring borrowing"),
    R("foir_high", -0.5, lambda f: f["foir"] >= 0.50, "High existing EMI burden"),
    R("contact_fatigue", -0.4, lambda f: f["campaigns_30d"] >= 1, "Was contacted in the last 30 days"),
))

SCORECARDS: dict[str, Scorecard] = {
    sc.family: sc for sc in (PERSONAL_LOAN, CREDIT_CARD, FIXED_DEPOSIT)
}

HORIZON_DAYS = {"this_week": 7, "this_month": 30, "this_quarter": 90}


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def horizon_adjust(p30: float, horizon_days: int) -> float:
    """Convert a 30-day probability into a probability over another window,
    assuming a constant hazard: p_h = 1 - (1 - p30) ** (h / 30)."""
    return 1.0 - (1.0 - p30) ** (horizon_days / 30.0)


def _fmt(reason: str, f: dict[str, Any]) -> str:
    try:
        return reason.format(**f)
    except (KeyError, ValueError, IndexError):
        return reason


class ScorecardModel:
    """Default `PropensityModel`: transparent additive log-odds scorecards."""

    def score(self, family: str, f: dict[str, Any]) -> dict[str, Any]:
        sc = SCORECARDS[family]
        fired = [(r, _fmt(r.reason, f)) for r in sc.rules if r.when(f)]
        logit = sc.intercept + sum(r.weight for r, _ in fired)
        positives = sorted([(r, t) for r, t in fired if r.weight > 0], key=lambda x: -x[0].weight)
        negatives = sorted([(r, t) for r, t in fired if r.weight < 0], key=lambda x: x[0].weight)
        return {
            "family": family,
            "p30": round(sigmoid(logit), 4),
            "logit": round(logit, 3),
            "intercept": sc.intercept,
            "contributions": [{"code": r.code, "weight": r.weight, "reason": t} for r, t in fired],
            "reasons": [t for _, t in positives],
            "risks": [t for _, t in negatives],
        }
