"""Provider-neutral LLM interface.

The rest of the system only knows this tiny surface: `complete_json(...)`, i.e. "give me
an object that validates against this JSON schema". Planner and message writer both use
it. Swapping provider, or running with no LLM at all, never touches the agent code.
"""
from __future__ import annotations

from typing import Any, Protocol


class LLMError(Exception):
    """Any failure to obtain a usable completion (network, quota, truncation, bad JSON)."""


class LLMUnavailable(LLMError):
    """No LLM is configured; callers must use their deterministic fallback."""


class LLMRefusal(LLMError):
    """The model declined to answer. Treated like any other failure: fall back."""


class LLMClient(Protocol):
    name: str
    available: bool
    reason: str
    usage: dict[str, int]

    def complete_json(self, *, system: str, user: str, schema: dict[str, Any],
                      effort: str = "low", max_tokens: int = 8000) -> dict[str, Any]: ...


class NullLLM:
    """Used in offline mode. `reason` explains why, so the CLI banner can say so."""
    name = "offline"
    available = False

    def __init__(self, reason: str = "offline mode"):
        self.reason = reason
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def complete_json(self, **_: Any) -> dict[str, Any]:
        raise LLMUnavailable(self.reason)
