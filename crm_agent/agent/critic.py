"""Critic: inspects each tool result and may extend or stop the plan.

This is the reflection step of the loop. It never calls tools itself; it returns
`Review(extra_steps, notes, halt)` and the executor acts on it. Policies:

  * zero reachable customers   -> stop early with a precise reason (no pointless downstream work)
  * shortlist shorter than N   -> loosen *default* likelihood floor, at most `max_relaxations` times.
                                  Anything the RM stated explicitly is never loosened.
  * drafts blocked by the gate -> send them back to the writer with the violations (up to 2 repairs),
                                  then fall back to the deterministic composer.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Settings
from ..domain.compliance import CONTACT_REASON_TEXT
from ..tools.base import ToolResult
from .state import SessionState, Step


@dataclass
class Review:
    extra_steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    halt: str | None = None


class Critic:
    MAX_REPAIRS = 2

    def __init__(self, settings: Settings):
        self.settings = settings
        self._relaxations = 0
        self._seq = 0

    def begin_turn(self, session: SessionState) -> None:
        self._relaxations = 0
        session.memo["repair"] = {}

    def _sid(self) -> str:
        self._seq += 1
        return f"r{self._seq}"

    def review(self, step: Step, result: ToolResult, session: SessionState) -> Review:
        fn = getattr(self, f"_after_{step.tool}", None)
        return fn(step, result, session) if fn else Review()

    # ------------------------------------------------------------------ rules
    def _after_search_customers(self, step: Step, result: ToolResult, session: SessionState) -> Review:
        cand = session.artifacts["candidates"]
        if cand["ids"]:
            return Review()
        why = ", ".join(f"{n} {CONTACT_REASON_TEXT[k].lower()}" for k, n in result.stats.get("excluded", {}).items())
        if cand["filter_matches"] == 0:
            msg = "No customers in your book match those filters."
        else:
            msg = (f"{cand['filter_matches']} customers match your filters, but none can be contacted on "
                   f"{cand['channel']} right now ({why}).")
        return Review(halt=msg)

    def _after_select_shortlist(self, step: Step, result: ToolResult, session: SessionState) -> Review:
        sl = session.artifacts["shortlist"]
        short = sl["diagnostics"]["shortfall"]
        if not sl["rows"]:
            return Review(halt="No customer clears the eligibility and likelihood bars for this request.")
        if short <= 0:
            return Review()
        applied = sl["applied"]
        explicit = "min_propensity" in session.explicit
        if (not explicit and self._relaxations < self.settings.policy.max_relaxations
                and sl["diagnostics"]["near_miss_propensity"] > 0):
            self._relaxations += 1
            new = max(0.04, round(applied["min_propensity"] * 0.7, 3))
            if new < applied["min_propensity"]:
                note = (f"Only {len(sl['rows'])} of the requested {applied['top_n']} cleared the "
                        f"{applied['min_propensity']:.0%} likelihood floor - relaxing it to {new:.1%} "
                        f"(relaxation {self._relaxations} of {self.settings.policy.max_relaxations}).")
                return Review(extra_steps=[Step(self._sid(), "select_shortlist",
                                                {"min_propensity": new, "relaxed_notes": [*sl["relaxed"], note]},
                                                why="critic: shortlist shorter than requested")],
                              notes=[note])
        return Review(notes=[f"Only {len(sl['rows'])} customers meet all criteria (requested {applied['top_n']}); "
                             "I have not loosened anything you specified explicitly."])

    def _after_generate_messages(self, step: Step, result: ToolResult, session: SessionState) -> Review:
        return Review(notes=list(result.warnings))

    def _after_compliance_gate(self, step: Step, result: ToolResult, session: SessionState) -> Review:
        blocked = result.stats.get("blocked_ids", [])
        if not blocked:
            return Review()
        repairs = session.memo.setdefault("repair", {})
        todo = [c for c in blocked if repairs.get(c, 0) < self.MAX_REPAIRS]
        if not todo:
            return Review(notes=[f"{len(blocked)} draft(s) still fail compliance after {self.MAX_REPAIRS} repair attempts "
                                 "and are withheld for manual review."])
        feedback = {}
        for c in todo:
            repairs[c] = repairs.get(c, 0) + 1
            feedback[c] = [v["detail"] for v in session.artifacts["messages"][c]["blocking"]]
        attempt = max(repairs[c] for c in todo)
        found = list(dict.fromkeys(d for fb in feedback.values() for d in fb))[:3]
        note = (f"{len(todo)} draft(s) failed compliance ({'; '.join(found)}) - sending violations back to the writer "
                f"(repair attempt {attempt} of {self.MAX_REPAIRS}"
                + ("; final attempt uses the deterministic template composer" if attempt >= self.MAX_REPAIRS else "") + ").")
        return Review(extra_steps=[
            Step(self._sid(), "generate_messages", {"only_ids": todo, "feedback": feedback, "attempt": attempt,
                                                    "force_template": attempt >= self.MAX_REPAIRS},
                 why="critic: repair blocked drafts"),
            Step(self._sid(), "compliance_gate", {}, why="critic: re-check repaired drafts"),
        ], notes=[note])
