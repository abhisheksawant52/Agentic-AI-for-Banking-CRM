"""CRMAgent: the per-turn reasoning loop.

    utterance
      1. UNDERSTAND   planner -> Intent (goals, parameter patch, customer references)
      2. RECONCILE    apply the patch to session params, drop artifacts it makes stale
      3. DECOMPOSE    plan builder chains tools backwards from the goals over the cached state
      4. ACT          executor runs the plan; critic can extend / stop it (relax, repair, halt)
      5. RESPOND      responder renders the artifacts; state + trace are persisted

Nothing in this file knows about loans, WhatsApp or scoring: it only moves intents,
parameters, artifacts and tool contracts around.
"""
from __future__ import annotations

import contextlib
import copy
from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from ..data.repository import Repository
from ..llm import LLMClient, make_llm
from ..tools import ToolRegistry, build_registry
from .critic import Critic
from .executor import ExecutionReport, Executor
from .intent import GOAL_ARTIFACT, MESSAGE_KEYS, Intent
from .plan_builder import PlanBuilder
from .planner import LLMPlanner, RulePlanner
from .responder import HELP, render
from .state import DEFAULT_PARAMS, SessionState
from .targets import Resolution, TargetResolver
from .trace import Tracer

SEARCH_KEYS = ("filters", "top_n", "high_value_only", "rank_by", "product", "horizon")


@dataclass
class TurnResult:
    text: str
    intent: Intent
    plan: list[dict[str, Any]] = field(default_factory=list)
    report: ExecutionReport = field(default_factory=ExecutionReport)
    events: list[dict[str, Any]] = field(default_factory=list)


class CRMAgent:
    def __init__(self, settings: Settings, *, repo: Repository | None = None, llm: LLMClient | None = None,
                 registry: ToolRegistry | None = None, tracer: Tracer | None = None):
        self.settings = settings
        self.repo = repo or Repository(settings.db_path, settings.rm_id)
        self.llm = llm or make_llm(settings)
        self.registry = registry or build_registry()
        self.tracer = tracer or Tracer()
        self.critic = Critic(settings)
        self.builder = PlanBuilder(self.registry)
        self.executor = Executor(self.registry, self.repo, settings, self.llm, self.tracer)
        rules = RulePlanner(self.repo.cities())
        self.planner = LLMPlanner(self.llm, rules) if self.llm.available else rules
        self.resolver = TargetResolver(self.repo.roster())

    # ------------------------------------------------------------------ sessions
    def new_session(self) -> SessionState:
        return SessionState.new(self.settings)

    def banner(self) -> str:
        rm = self.repo.rm()
        mode = (f"LLM planner + writer ({self.llm.name})" if self.llm.available
                else f"offline - rule planner + template writer ({self.llm.reason})")
        return (f"{self.repo.meta('bank_name')} CRM assistant | RM: {rm['name']} ({rm['rm_id']}), {rm['branch']} | "
                f"book: {self.repo.book_size()} customers | data as of {self.repo.as_of} | mode: {mode}")

    # --------------------------------------------------------------------- turn
    def handle(self, utterance: str, session: SessionState) -> TurnResult:
        tr = self.tracer
        session.turn += 1
        tr.turn = session.turn
        session.clear_ephemeral()
        self.critic.begin_turn(session)
        tr.emit("turn_start", node="cli", utterance=utterance)

        # 1. UNDERSTAND --------------------------------------------------------------
        intent = self.planner.parse(utterance, session)
        tr.emit("intent", node="planner", source=intent.source, goals=intent.goals, patch=intent.patch,
                filters=intent.filters_patch, targets=intent.targets)
        if intent.clarification and intent.goals in ([], ["help"]):
            return self._finish(session, intent, intent.clarification, [], ExecutionReport())
        if not intent.goals or intent.goals == ["help"]:
            return self._finish(session, intent, HELP, [], ExecutionReport())

        res = self.resolver.resolve(utterance, intent.targets, session.shortlist_rows()) \
            if any(g in intent.goals for g in ("explanation", "profile", "messages", "export")) or intent.targets \
            else Resolution()
        if res.ambiguous or (intent.targets and res.unresolved and not res.ids):
            return self._finish(session, intent, render(intent, session, ExecutionReport(), res, self.llm.name), [],
                                ExecutionReport())

        needs_list = intent.goals[0] in ("explanation", "export") and not session.artifacts.get("shortlist") \
            and not intent.new_search
        if needs_list:
            txt = "There is no shortlist in this session yet - ask me to find customers first."
            return self._finish(session, intent, txt, [], ExecutionReport())
        if intent.goals[0] == "profile" and not res.ids:
            return self._finish(session, intent, "Tell me which customer (name, id or list position).", [], ExecutionReport())

        # 2. RECONCILE ---------------------------------------------------------------
        changed = self._apply_patch(session, intent, res)
        stale = self.registry.stale_artifacts(changed) if changed else set()
        dropped = session.invalidate(stale)
        if intent.regenerate:
            session.memo.pop("messages", None)                  # genuinely rewrite, don't reuse memoised text
        tr.emit("invalidate", node="reconcile", changed=sorted(changed), dropped=dropped)

        # 3. DECOMPOSE ---------------------------------------------------------------
        goals = [GOAL_ARTIFACT[g] for g in intent.goals if g in GOAL_ARTIFACT]
        force = {"message_drafts", "messages"} if (intent.regenerate and "messages" in goals) else set()
        steps = self.builder.build(goals, session, res.ids if intent.goals[0] != "shortlist" else [], force)
        plan = [s.to_dict() for s in steps]
        tr.emit("plan", node="plan_builder", tools=[s.tool for s in steps], steps=plan)

        # 4. ACT ----------------------------------------------------------------------
        report = self.executor.run(steps, session, self.critic)

        # 5. RESPOND ------------------------------------------------------------------
        text = render(intent, session, report, res, self.llm.name)
        return self._finish(session, intent, text, plan, report)

    # ------------------------------------------------------------------ internals
    def _apply_patch(self, session: SessionState, intent: Intent, res: Resolution) -> set[str]:
        p = session.params
        before = copy.deepcopy(p)
        if intent.new_search:
            for k in SEARCH_KEYS:
                p[k] = copy.deepcopy(DEFAULT_PARAMS[k])
            p["top_n"] = self.settings.default_top_n
            session.explicit -= set(SEARCH_KEYS) | {"min_propensity", "value_threshold"}
        if intent.clear_filters:
            p["filters"] = {}
            session.explicit.discard("filters")

        patch = dict(intent.patch)
        # a style change aimed at specific customers is stored per customer, never globally
        scoped = res.ids and intent.goals and intent.goals[0] in ("messages", "export") and not intent.new_search \
            and (set(patch) & set(MESSAGE_KEYS)) and intent.regenerate
        if scoped:
            style = {k: patch.pop(k) for k in MESSAGE_KEYS if k in patch}
            for cid in res.ids:
                session.customer_prefs.setdefault(cid, {}).update(style)
        for k, v in patch.items():
            p[k] = v
            session.explicit.add(k)
        if intent.filters_patch:
            p["filters"] = {**p["filters"], **intent.filters_patch}
            session.explicit.add("filters")
        return {k for k in p if p[k] != before.get(k)}

    def _finish(self, session: SessionState, intent: Intent, text: str, plan: list[dict[str, Any]],
                report: ExecutionReport) -> TurnResult:
        self.tracer.emit("turn_end", node="responder", ok=report.error is None, halted=report.halted)
        session.history.append({"turn": session.turn, "utterance": intent.utterance, "goals": intent.goals,
                                "tools": [s["tool"] for s in plan], "halted": report.halted})
        with contextlib.suppress(OSError):                  # persistence must never break a turn
            session.save(self.settings.session_dir)
        return TurnResult(text=text, intent=intent, plan=plan, report=report,
                          events=self.tracer.turn_events(session.turn))

    def close(self) -> None:
        self.repo.close()
        self.tracer.close()
