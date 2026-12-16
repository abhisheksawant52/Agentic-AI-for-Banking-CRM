"""Customer value scoring: "who is a high-value customer?" made explicit and explainable.

value_score (0-100) = weighted blend of five components, each on a 0-100 scale.
Log scaling is used for money so a 10x richer customer is not 10x "better".
"""
from __future__ import annotations

import math
from typing import Any

from ..config import Policy

WEIGHTS = {"balance": 0.35, "income": 0.30, "depth": 0.15, "tenure": 0.10, "primary_bank": 0.10}

TIERS = ((65.0, "Platinum"), (50.0, "Gold"), (35.0, "Silver"), (0.0, "Standard"))


def _scale(x: float, lo: float, hi: float) -> float:
    if x <= lo:
        return 0.0
    return min(100.0, 100.0 * (math.log(x) - math.log(lo)) / (math.log(hi) - math.log(lo)))


def score_value(f: dict[str, Any], policy: Policy) -> dict[str, Any]:
    depth_items = 1 + int(f["fd_balance"] > 0) + int(f["mf_balance"] > 0) \
        + int(f["has_card"]) + int(f["has_own_loan"])
    comps = {
        "balance": _scale(f["total_balance"], 50_000, 5_000_000),
        "income": _scale(f["income_uw"], 25_000, 400_000),
        "depth": 100.0 * depth_items / 5.0,
        "tenure": min(f["tenure_months"] / 120.0, 1.0) * 100.0,
        "primary_bank": f["salary_months"] / 6.0 * 100.0,
    }
    score = sum(WEIGHTS[k] * v for k, v in comps.items())
    tier = next(name for floor, name in TIERS if score >= floor)
    return {
        "score": round(score, 1),
        "tier": tier,
        "high_value": score >= policy.value_threshold,
        "components": {k: round(v, 1) for k, v in comps.items()},
        "weights": WEIGHTS,
    }
