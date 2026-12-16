"""Offline sanity check of the scorecards against the simulator's hidden ground truth.

Honest scope: the labels come from the same generator that produced the behaviour, so this
validates the plumbing (features -> scorecard -> ranking behave monotonically and beat random)
and gives a regression number for CI. It is NOT evidence of real-world predictive power.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .data.repository import Repository
from .domain.features import build_features
from .domain.scorecards import ScorecardModel

FAMILIES = {"personal_loan": "converts_pl_30d", "credit_card": "converts_cc_30d", "fixed_deposit": "converts_fd_30d"}


def auc(scores: list[float], labels: list[int]) -> float:
    """Rank-based AUC (Mann-Whitney U), tie-aware, no external dependencies."""
    pairs = sorted(zip(scores, labels))
    pos = sum(labels)
    neg = len(labels) - pos
    if not pos or not neg:
        return float("nan")
    rank_sum, i = 0.0, 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        rank_sum += avg_rank * sum(l for _, l in pairs[i:j])
        i = j
    return (rank_sum - pos * (pos + 1) / 2.0) / (pos * neg)


def evaluate(db_path: Path) -> dict[str, Any]:
    labels_path = Path(db_path).with_suffix(".labels.csv")
    if not labels_path.exists():
        raise FileNotFoundError(f"{labels_path} not found - re-run `seed` to regenerate the labels")
    with labels_path.open(encoding="utf-8") as fh:
        labels = {r["customer_id"]: r for r in csv.DictReader(fh)}
    repo = Repository(db_path, rm_id=None)
    ids = [r["customer_id"] for r in repo.list_customers()]
    bundles = repo.bundles(ids)
    feats = {c: build_features(b, repo.as_of) for c, b in bundles.items()}
    model = ScorecardModel()
    out: dict[str, Any] = {"customers": len(ids)}
    for fam, col in FAMILIES.items():
        scores = [model.score(fam, feats[c])["p30"] for c in ids]
        y = [int(labels[c][col]) for c in ids]
        order = sorted(range(len(ids)), key=lambda i: -scores[i])
        k = max(1, len(ids) // 10)
        base = sum(y) / len(y)
        top_rate = sum(y[i] for i in order[:k]) / k
        out[fam] = {"auc": round(auc(scores, y), 3), "base_rate": round(base, 3),
                    "top_decile_rate": round(top_rate, 3), "top_decile_lift": round(top_rate / base, 2) if base else None}
    repo.close()
    return out
