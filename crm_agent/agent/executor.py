"""Executor: runs a plan against session state, step by step, under the critic's supervision.

Responsibilities: contract enforcement (inputs present?), timing, structured tracing, failure
isolation, and dynamic plan extension when the critic asks for more steps.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from ..data.repository import Repository
from ..llm.base import LLMClient
from ..tools.base import ToolContext, ToolRegistry
from .critic import Critic
from .state import SessionState, Step
from .trace import Tracer


@dataclass
class ExecutionReport:
    executed: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # critic remarks the RM should see
    warnings: list[str] = field(default_factory=list)
    halted: str | None = None
    error: str | None = None


class Executor:
    def __init__(self, registry: ToolRegistry, repo: Repository, settings: Settings, llm: LLMClient, tracer: Tracer):
        self.registry, self.repo, self.settings, self.llm, self.tracer = registry, repo, settings, llm, tracer

    def run(self, steps: list[Step], session: SessionState, critic: Critic) -> ExecutionReport:
        rep = ExecutionReport()
        queue = deque(steps)
        while queue:
            step = queue.popleft()
            tool = self.registry.get(step.tool)
            node = tool.node or tool.name
            missing = [a for a in tool.requires if a not in session.artifacts]
            if missing:
                rep.error = f"{tool.name} cannot run: missing {', '.join(missing)}"
                self.tracer.emit("step_error", node=node, tool=tool.name, step=step.id, error=rep.error)
                break
            ctx = ToolContext(repo=self.repo, settings=self.settings, llm=self.llm, session=session,
                              tracer=self.tracer, params={k: session.params[k] for k in tool.params}, args=step.args)
            self.tracer.emit("step_start", node=node, tool=tool.name, step=step.id, why=step.why)
            t0 = time.perf_counter()
            try:
                result = tool.run(ctx)
            except Exception as e:                      # a tool bug must not take the session down
                rep.error = f"{tool.name} failed: {type(e).__name__}: {e}"
                self.tracer.emit("step_error", node=node, tool=tool.name, step=step.id, error=rep.error)
                break
            ms = round((time.perf_counter() - t0) * 1000, 1)
            session.artifacts.update(result.artifacts)
            self.tracer.emit("step_end", node=node, tool=tool.name, step=step.id, ms=ms, summary=result.summary,
                             provides=sorted(result.artifacts), warnings=result.warnings)
            rep.executed.append({"step": step.id, "tool": tool.name, "summary": result.summary, "ms": ms,
                                 "stats": result.stats, "warnings": result.warnings})
            rep.warnings.extend(w for w in result.warnings if w not in rep.warnings)

            review = critic.review(step, result, session)
            for n in review.notes:
                if n not in rep.notes:
                    rep.notes.append(n)
                self.tracer.emit("critic", node="critic", note=n)
            if review.extra_steps:
                self.tracer.emit("replan", node="executor", added=[s.tool for s in review.extra_steps])
                queue.extendleft(reversed(review.extra_steps))
            if review.halt:
                rep.halted = review.halt
                self.tracer.emit("halt", node="critic", reason=review.halt)
                break
        return rep
