"""Conversation state.

State is split on purpose:

  params          what the RM is asking for (product, filters, top_n, language, ...).
                  `explicit` remembers which ones the RM actually said, as opposed to
                  system defaults - only defaults may ever be relaxed by the critic.
  artifacts       the *outputs* of tools (candidates, features, scores, shortlist, messages).
                  They are the working memory that makes follow-ups cheap: "regenerate in
                  Hindi" reuses the shortlist instead of recomputing the pipeline.
  customer_prefs  per-customer overrides ("Hindi for Priya only") that must not leak
                  into the global params.
  memo            memoised expensive results (generated message text), keyed by their inputs.
  history         one compact record per turn.

Everything is plain JSON so a session can be saved and resumed.
"""
from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings

EPHEMERAL = {"export", "explanation", "profile"}          # recomputed every turn, never cached

DEFAULT_PARAMS: dict[str, Any] = {
    "product": "personal_loan",
    "horizon": "this_month",
    "top_n": 10,
    "high_value_only": False,
    "filters": {},
    "channel": "whatsapp",
    "language": "auto",
    "tone": "friendly",
    "emoji": True,
    "rank_by": "likelihood",
    "export_format": "csv+json",
}


@dataclass
class Step:
    id: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    why: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "tool": self.tool, "args": self.args, "why": self.why}


@dataclass
class SessionState:
    session_id: str
    rm_id: str
    params: dict[str, Any]
    explicit: set[str] = field(default_factory=set)
    artifacts: dict[str, Any] = field(default_factory=dict)
    memo: dict[str, Any] = field(default_factory=dict)
    customer_prefs: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    turn: int = 0

    # ------------------------------------------------------------------ factory
    @classmethod
    def new(cls, settings: Settings) -> SessionState:
        params = copy.deepcopy(DEFAULT_PARAMS)
        params["top_n"] = settings.default_top_n
        params["value_threshold"] = settings.policy.value_threshold
        params["min_propensity"] = settings.policy.min_propensity
        return cls(session_id=uuid.uuid4().hex[:8], rm_id=settings.rm_id, params=params)

    # -------------------------------------------------------------- artifacts
    def invalidate(self, names: Iterable[str]) -> list[str]:
        dropped = []
        for n in names:
            if n in self.artifacts:
                del self.artifacts[n]
                dropped.append(n)
        return dropped

    def clear_ephemeral(self) -> None:
        self.invalidate(EPHEMERAL)

    def shortlist_rows(self) -> list[dict[str, Any]]:
        sl = self.artifacts.get("shortlist")
        return sl["rows"] if sl else []

    # --------------------------------------------------------- persistence
    def to_json(self) -> str:
        d = {"session_id": self.session_id, "rm_id": self.rm_id, "params": self.params,
             "explicit": sorted(self.explicit), "artifacts": self.artifacts, "memo": self.memo,
             "customer_prefs": self.customer_prefs, "history": self.history, "turn": self.turn}
        return json.dumps(d, ensure_ascii=False, default=str)

    @classmethod
    def from_json(cls, text: str) -> SessionState:
        d = json.loads(text)
        d["explicit"] = set(d.get("explicit", []))
        return cls(**d)

    def save(self, directory: Path) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        p = directory / f"{self.session_id}.json"
        p.write_text(self.to_json(), encoding="utf-8")
        return p

    @classmethod
    def load(cls, directory: Path, session_id: str) -> SessionState:
        return cls.from_json((directory / f"{session_id}.json").read_text(encoding="utf-8"))
