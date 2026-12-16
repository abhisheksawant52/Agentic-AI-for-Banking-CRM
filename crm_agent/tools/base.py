"""Tool contract and registry.

A tool is a small, single-purpose unit with a *declared contract*:

    requires  artifacts it reads from session state
    provides  artifacts it writes
    params    which conversation parameters it is sensitive to

That contract is what makes the system extensible and the orchestration generic:
  * the plan builder chains tools backwards from the goal using requires/provides,
  * the registry derives which cached artifacts a parameter change makes stale,
  * the executor refuses to run a tool whose inputs are missing.
Adding a capability means adding a Tool subclass and registering it - the planner,
executor and invalidation logic need no changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from ..data.repository import Repository
from ..llm.base import LLMClient


class MissingArtifact(RuntimeError):
    pass


@dataclass
class ToolResult:
    artifacts: dict[str, Any]
    summary: str
    stats: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ToolContext:
    repo: Repository
    settings: Settings
    llm: LLMClient
    session: Any                      # SessionState (typed loosely to avoid an import cycle)
    tracer: Any
    params: dict[str, Any]            # the conversation params this tool declared sensitivity to
    args: dict[str, Any]              # per-step overrides (targets, retry feedback, relaxed thresholds)

    def artifact(self, name: str) -> Any:
        try:
            return self.session.artifacts[name]
        except KeyError as e:
            raise MissingArtifact(f"artifact '{name}' is not available") from e

    def maybe(self, name: str) -> Any:
        return self.session.artifacts.get(name)


class Tool:
    name: str = ""
    description: str = ""
    node: str = ""                    # diagram node id (defaults to the tool name)
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    params: tuple[str, ...] = ()
    accepts_targets: bool = False     # receives the customers named in the RM's message

    def run(self, ctx: ToolContext) -> ToolResult:        # pragma: no cover - interface
        raise NotImplementedError

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "requires": list(self.requires),
                "provides": list(self.provides), "params": list(self.params)}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._producer: dict[str, str] = {}

    def register(self, tool: Tool) -> Tool:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name}")
        for art in tool.provides:
            if art in self._producer:
                raise ValueError(f"artifact '{art}' already produced by {self._producer[art]}")
            self._producer[art] = tool.name
        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> Tool:
        return self._tools[name]

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def producer_of(self, artifact: str) -> Tool:
        try:
            return self._tools[self._producer[artifact]]
        except KeyError as e:
            raise KeyError(f"no tool produces artifact '{artifact}'") from e

    def artifacts(self) -> set[str]:
        return set(self._producer)

    def stale_artifacts(self, changed_params: set[str]) -> set[str]:
        """Artifacts invalidated by a parameter change: those of every tool sensitive to the
        changed params, plus - transitively - everything computed from them."""
        stale: set[str] = set()
        for t in self._tools.values():
            if changed_params & set(t.params):
                stale |= set(t.provides)
        grew = True
        while grew:
            grew = False
            for t in self._tools.values():
                if set(t.requires) & stale and not set(t.provides) <= stale:
                    stale |= set(t.provides)
                    grew = True
        return stale

    def describe(self) -> list[dict[str, Any]]:
        return [t.spec() for t in self._tools.values()]
