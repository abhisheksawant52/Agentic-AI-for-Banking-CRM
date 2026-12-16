"""Goal-directed task decomposition by backward chaining over tool contracts.

Given the artifacts the RM wants ("messages") and what session state already holds, work
backwards through `requires`/`provides` to the *minimal* ordered list of tool calls:

    goal: messages
      <- compliance_gate      needs message_drafts
      <- generate_messages    needs shortlist, recommendations, features
      <- recommend_products   needs shortlist, features, eligibility
      <- select_shortlist     needs candidates, features, value_scores, eligibility, propensity
      ...

Cached artifacts cut the chain, which is why a follow-up such as "regenerate in Hindi"
plans just two steps instead of re-running the whole pipeline.
"""
from __future__ import annotations

from ..tools.base import ToolRegistry
from .state import SessionState, Step


class PlanBuilder:
    def __init__(self, registry: ToolRegistry):
        self.registry = registry

    def build(self, artifacts: list[str], session: SessionState, target_ids: list[str],
              force: set[str] | None = None) -> list[Step]:
        force = force or set()
        steps: list[Step] = []
        planned: set[str] = set()

        def need(art: str, parent: str | None) -> None:
            if art in planned or (art in session.artifacts and art not in force):
                return
            tool = self.registry.producer_of(art)
            for req in tool.requires:
                need(req, art)
            args = {"targets": list(target_ids)} if (tool.accepts_targets and target_ids) else {}
            why = f"produces '{art}'" + (f" (needed by '{parent}')" if parent else " (requested)")
            steps.append(Step(id=f"s{len(steps) + 1}", tool=tool.name, args=args, why=why))
            planned.update(tool.provides)

        for art in artifacts:
            need(art, None)
        return steps
