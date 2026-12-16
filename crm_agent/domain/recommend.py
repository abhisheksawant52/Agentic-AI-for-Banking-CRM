"""Product recommendation: which *variant* of the target product fits this customer,
what to attach, and what else they are likely to want.

An "offer" is the sized proposal {variant?, offer_amount, rate, tenure_months, emi}. It comes
either from the primary eligibility result or, for customers who fail unsecured-loan
underwriting but hold an FD, from the secured (Loan Against FD) fallback.
Variant rules are ordered and the first match wins, so every choice is auditable.
"""
from __future__ import annotations

from typing import Any

from .catalog import ANNUAL_REVENUE_FLAT, ANNUAL_REVENUE_RATE, ANNUAL_REVENUE_RATE_FD, ANNUAL_REVENUE_RATE_LAF, FAMILY_LABEL


def pick_offer(elig: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """-> (offer, source) where source is 'primary' | 'fallback'; offer None if nothing can be offered."""
    if elig["eligible"]:
        return elig, "primary"
    if elig.get("fallback"):
        return elig["fallback"], "fallback"
    return None, "none"


def expected_annual_revenue(family: str, offer: dict[str, Any], source: str = "primary") -> float:
    """Rough annual revenue if the offer converts. Used for ranking only."""
    if source == "fallback":
        return offer["offer_amount"] * ANNUAL_REVENUE_RATE_LAF
    if family in ANNUAL_REVENUE_RATE:
        return offer["offer_amount"] * ANNUAL_REVENUE_RATE[family]
    if family in ANNUAL_REVENUE_FLAT:
        return ANNUAL_REVENUE_FLAT[family]
    return offer["offer_amount"] * ANNUAL_REVENUE_RATE_FD


def _pl_variant(f: dict[str, Any], source: str) -> tuple[str, str]:
    if source == "fallback":
        return "laf", "Not eligible for an unsecured loan, but holds an FD that can secure one"
    if f["ext_loan_max_rate"] >= 12.5 and f["ext_outstanding"] > 0:
        return "pl_bt", (f"Pays {f['ext_loan_max_rate']:.1f}% on a loan elsewhere: "
                         "transfer + top-up saves interest and funds the need")
    if f["own_seasoned_loan"]:
        return "pl_topup", "Has a well-conducted loan with us: a top-up needs no fresh documentation"
    if f["credit_score"] >= 750 and f["salary_months"] >= 4:
        return "pl_instant", "Strong credit and salary routed to us: instant pre-approved flow"
    return "pl_std", "Eligible for a standard personal loan"


def _cc_variant(f: dict[str, Any], source: str) -> tuple[str, str]:
    if f["travel_dining_share"] >= 0.2:
        return "cc_travel", f"{f['travel_dining_share']:.0%} of spend is travel and dining"
    return "cc_cashback", "Broad everyday spend profile"


def _fd_variant(f: dict[str, Any], source: str) -> tuple[str, str]:
    return "fd_smart", "Idle liquid balance can earn a fixed return"


_VARIANT = {"personal_loan": _pl_variant, "credit_card": _cc_variant, "fixed_deposit": _fd_variant}


def recommend(family: str, f: dict[str, Any], offer: dict[str, Any], source: str,
              cross_sell: dict[str, dict[str, Any]], catalog_by_variant: dict[str, dict[str, Any]],
              p_threshold: float = 0.15) -> dict[str, Any]:
    """`cross_sell` maps the *other* families to {"p30": .., "eligible": ..}."""
    variant, why = _VARIANT[family](f, source)
    primary = catalog_by_variant.get(variant)

    attach = []
    if family == "personal_loan" and source == "primary" and offer["offer_amount"] >= 300_000:
        shield = catalog_by_variant.get("credit_shield")
        if shield:
            attach.append({"product_id": shield["product_id"], "name": shield["name"],
                           "why": "Loan of this size: protect the family from the liability"})

    alternates = [
        {"family": fam, "label": FAMILY_LABEL[fam], "p30": c["p30"]}
        for fam, c in sorted(cross_sell.items(), key=lambda kv: -kv[1]["p30"])
        if c.get("eligible") and c["p30"] >= p_threshold
    ][:2]

    return {
        "family": family,
        "variant": variant,
        "product_id": primary["product_id"] if primary else None,
        "product_name": primary["name"] if primary else None,
        "rationale": why,
        "offerable": primary is not None,
        "offer": {"offer_amount": offer["offer_amount"], "rate": offer["rate"],
                  "tenure_months": offer["tenure_months"], "emi": offer["emi"], "source": source},
        "attach_ons": attach,
        "cross_sell": alternates,
    }
