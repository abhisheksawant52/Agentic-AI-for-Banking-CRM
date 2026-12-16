from __future__ import annotations

import copy

import pytest

from crm_agent.config import Policy
from crm_agent.data import Repository
from crm_agent.domain.compliance import check_contactability, check_message, extract_numbers
from crm_agent.domain.eligibility import check_eligibility, emi_for, principal_for
from crm_agent.domain.features import build_features
from crm_agent.domain.formatting import group_indian, inr, inr_compact, pct
from crm_agent.domain.scorecards import ScorecardModel, horizon_adjust
from crm_agent.domain.value import score_value

POLICY = Policy()
MODEL = ScorecardModel()


@pytest.fixture(scope="module")
def base(db_path):
    """A real, fully-populated feature dict to mutate in tests."""
    repo = Repository(db_path, "RM001")
    ids = [r["customer_id"] for r in repo.list_customers()][:60]
    feats = {c: build_features(b, repo.as_of) for c, b in repo.bundles(ids).items()}
    # a clean mid-profile customer: no signals, healthy, contactable
    f = next(iter(feats.values()))
    f = copy.deepcopy(f)
    f.update(emi_calc_30d=0, loan_views_30d=0, cc_views_30d=0, invest_views_30d=0, life_event_category=None,
             life_event_ratio=0.0, life_event_days_ago=None, own_loan_closing_days=None, cc_util=0.1,
             cc_revolving=False, cash_stress=False, spend_spike=1.0, salary_growth=0.0, ext_loan_max_rate=0.0,
             pl_converted_before=0, pl_declined_90d=0, pl_ignored_90d=0, campaigns_30d=0, has_own_pl=False,
             own_pl_outstanding_ratio=0.0, liquidity_months=1.5, foir=0.1, emi_total=0.0, age=35,
             credit_score=760, kyc_ok=True, max_dpd_12m=0, income_uw=100_000.0, fd_balance=0.0, salary_months=6,
             segment="affluent", whatsapp_opt_in=True, dnd=False, days_since_contact=60)
    repo.close()
    return f


def test_formatting():
    assert group_indian(12345678) == "1,23,45,678"
    assert inr(125000) == "₹1,25,000"
    assert inr_compact(850000) == "₹8.5 lakh"
    assert inr_compact(10_000_000) == "₹1 crore"
    assert inr_compact(75_000) == "₹75,000"
    assert pct(10.5) == "10.5%" and pct(12.0) == "12%"


def test_emi_roundtrip():
    e = emi_for(1_000_000, 12.0, 48)
    assert principal_for(e, 12.0, 48) == pytest.approx(1_000_000, rel=1e-9)
    assert e == pytest.approx(26334.2, rel=1e-3)


# --------------------------------------------------------------------------- eligibility
def test_pl_eligible_offer_respects_foir_and_caps(base):
    r = check_eligibility("personal_loan", base, POLICY)
    assert r["eligible"] and r["offer_amount"] >= POLICY.pl_min_offer
    assert r["foir_after"] <= POLICY.pl_max_foir + 1e-6
    assert r["offer_amount"] % 10_000 == 0


@pytest.mark.parametrize("override,needle", [
    ({"credit_score": 650}, "Credit score"), ({"kyc_ok": False}, "KYC"), ({"max_dpd_12m": 60}, "Delinquency"),
    ({"income_uw": 15_000.0}, "income"), ({"age": 19}, "Age"),
])
def test_pl_hard_gates(base, override, needle):
    f = {**base, **override}
    r = check_eligibility("personal_loan", f, POLICY)
    assert not r["eligible"] and r["offer_amount"] == 0
    assert any(needle.lower() in x.lower() for x in r["fail_reasons"])


def test_pl_foir_headroom_shrinks_offer(base):
    free = check_eligibility("personal_loan", base, POLICY)["offer_amount"]
    loaded = check_eligibility("personal_loan", {**base, "emi_total": 35_000.0, "foir": 0.35}, POLICY)
    assert loaded["offer_amount"] < free
    assert loaded["foir_after"] <= POLICY.pl_max_foir + 1e-6


def test_secured_fallback_for_fd_holders(base):
    f = {**base, "credit_score": 650, "fd_balance": 500_000.0}
    r = check_eligibility("personal_loan", f, POLICY)
    assert not r["eligible"] and r["fallback"]["variant"] == "laf"
    assert r["fallback"]["offer_amount"] == 400_000
    assert check_eligibility("personal_loan", {**f, "fd_balance": 0.0}, POLICY)["fallback"] is None


# ---------------------------------------------------------------------------- propensity
def test_scorecard_signals_move_probability_in_the_right_direction(base):
    p0 = MODEL.score("personal_loan", base)["p30"]
    assert MODEL.score("personal_loan", {**base, "emi_calc_30d": 3})["p30"] > p0
    assert MODEL.score("personal_loan", {**base, "own_loan_closing_days": 30})["p30"] > p0
    assert MODEL.score("personal_loan", {**base, "pl_declined_90d": 1})["p30"] < p0
    assert MODEL.score("personal_loan", {**base, "liquidity_months": 9.0})["p30"] < p0
    assert MODEL.score("personal_loan", {**base, "foir": 0.55})["p30"] < p0


def test_scorecard_is_explainable(base):
    s = MODEL.score("personal_loan", {**base, "emi_calc_30d": 3, "foir": 0.55})
    assert s["reasons"] and "EMI calculator" in s["reasons"][0]
    assert s["risks"] and "55%" in s["risks"][0]
    total = s["intercept"] + sum(c["weight"] for c in s["contributions"])
    assert total == pytest.approx(s["logit"], abs=1e-3)


def test_horizon_adjustment():
    assert horizon_adjust(0.3, 30) == pytest.approx(0.3)
    assert horizon_adjust(0.3, 7) < 0.3 < horizon_adjust(0.3, 90)
    assert horizon_adjust(0.0, 90) == 0.0


def test_value_score_bounds_and_monotonicity(base):
    v = score_value(base, POLICY)
    assert 0 <= v["score"] <= 100
    richer = score_value({**base, "total_balance": base["total_balance"] * 20 + 2e6,
                          "income_uw": base["income_uw"] * 3}, POLICY)
    assert richer["score"] > v["score"]


# ---------------------------------------------------------------------------- compliance
FACTS = {"first_name": "Rohan", "bank_name": "Aurora Bank", "language": "en", "tenure_months": 48,
         "allowed_text": ["Aurora Personal Loan", "₹8.5 lakh", "11.49%", "48 months", "₹22,000",
                          "Processing fee 50% off till month-end", "Flexible tenure of 12 to 60 months"]}
GOOD = ("Hi Rohan, this is Neha from Aurora Bank. You may be eligible for the *Aurora Personal Loan*: up to ₹8.5 lakh at "
        "11.49% p.a., EMI about ₹22,000/month for 48 months. Processing fee 50% off till month-end.\n\n"
        "Reply YES and I'll call you.\n\nT&C apply. Reply STOP to opt out.")


def codes(text, facts=FACTS):
    return {v.code for v in check_message(text, facts, POLICY) if v.severity == "block"}


def test_clean_message_passes():
    assert codes(GOOD) == set()


@pytest.mark.parametrize("bad,code", [
    (GOOD.replace("11.49%", "7.5%"), "UNVERIFIED_NUMBER"),
    (GOOD.replace("₹8.5 lakh", "₹50 lakh"), "UNVERIFIED_NUMBER"),
    (GOOD.replace("48 months", "72 months"), "UNVERIFIED_NUMBER"),
    (GOOD + " Guaranteed approval.", "BANNED_CLAIM"),
    (GOOD.replace("Reply STOP to opt out.", ""), "NO_OPT_OUT"),
    (GOOD.replace("T&C apply. ", ""), "NO_TNC"),
    (GOOD.replace("Aurora Bank", "the bank"), "NO_SENDER"),
    (GOOD + " Your credit score of 780 helps.", "SENSITIVE_REFERENCE"),
    (GOOD + " Call 9876543210.", "PII_IN_MESSAGE"),
    (GOOD + " " + "x" * 800, "TOO_LONG"),
    (GOOD.replace("Hi Rohan", "नमस्ते रोहन जी"), "NOT_PERSONALISED"),
])
def test_violations_detected(bad, code):
    vs = check_message(bad, FACTS, POLICY)
    assert code in {v.code for v in vs}


def test_language_must_match_request():
    assert "LANGUAGE_MISMATCH" in codes(GOOD, {**FACTS, "language": "hi"})        # English text, Hindi requested
    hindi = "नमस्ते Rohan जी, Aurora Bank की ओर से। नियम एवं शर्तें लागू। रोकने के लिए STOP लिखें।"
    assert "LANGUAGE_MISMATCH" not in codes(hindi, {**FACTS, "language": "hi"})
    assert "LANGUAGE_MISMATCH" in codes(hindi, FACTS)                              # Hindi text, English requested


def test_equivalent_amount_spellings_are_accepted():
    assert codes(GOOD.replace("₹8.5 lakh", "₹8,50,000")) == set()
    assert codes(GOOD.replace("48 months", "4 years")) == set()


def test_number_extraction():
    n = extract_numbers("₹8.5 lakh at 11.49% for 48 months, EMI ₹1,02,394, ₹2 crore, ₹40 लाख")
    assert n["amounts"] == [850000.0, 102394.0, 20000000.0, 4000000.0]
    assert n["percents"] == [11.49] and n["months"] == [48.0]


def test_contactability_rules():
    ok = {"kyc_ok": True, "dnd": False, "whatsapp_opt_in": True, "days_since_contact": 40}
    assert check_contactability(ok, POLICY) == []
    assert check_contactability({**ok, "dnd": True}, POLICY) == ["DND"]
    assert check_contactability({**ok, "whatsapp_opt_in": False}, POLICY) == ["NO_WHATSAPP_CONSENT"]
    assert check_contactability({**ok, "days_since_contact": 3}, POLICY) == ["RECENTLY_CONTACTED"]
    assert check_contactability({**ok, "kyc_ok": False}, POLICY) == ["KYC_PENDING"]
    assert check_contactability({**ok, "days_since_contact": None}, POLICY) == []
