from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crm_agent.agent import CRMAgent  # noqa: E402
from crm_agent.agent.trace import Tracer  # noqa: E402
from crm_agent.config import Settings  # noqa: E402
from crm_agent.data import generate  # noqa: E402
from crm_agent.domain.messaging import MessageFacts, compose_offline  # noqa: E402

AS_OF = date(2026, 12, 15)
HEADLINE = ("Find high-value customers likely to convert for a personal loan this month "
            "and generate personalized WhatsApp messages.")


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("bank") / "crm.db"
    generate(p, n_customers=1000, seed=7, as_of=AS_OF)
    return p


@pytest.fixture()
def settings(db_path, tmp_path) -> Settings:
    return Settings(db_path=db_path, rm_id="RM001", llm_mode="offline",
                    outbox_dir=tmp_path / "outbox", session_dir=tmp_path / "sessions")


@pytest.fixture()
def agent(settings) -> CRMAgent:
    a = CRMAgent(settings, tracer=Tracer())
    yield a
    a.close()


@pytest.fixture()
def session(agent):
    return agent.new_session()


class ScriptedLLM:
    """Stand-in LLM used only in tests: returns whatever the handler decides."""
    name = "scripted"
    available = True
    reason = ""

    def __init__(self, handler: Callable[[str, str, dict], dict[str, Any]]):
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

    def complete_json(self, *, system: str, user: str, schema: dict, **kw: Any) -> dict[str, Any]:
        self.calls.append({"system": system, "user": user, "schema": schema})
        self.usage["calls"] += 1
        return self.handler(system, user, schema)


def facts_from_payload(payload: dict[str, Any]) -> MessageFacts:
    keys = MessageFacts.__dataclass_fields__.keys()
    d = {k: payload[k] for k in keys if k in payload and k != "customer_id"}
    d["customer_id"] = "T"
    d["hooks"] = []
    return MessageFacts(**d)


def good_writer(system: str, user: str, schema: dict) -> dict[str, Any]:
    """A well-behaved 'LLM' writer: renders the offline template from the facts it is given."""
    facts = facts_from_payload(json.loads(user)["facts"])
    return {"message": compose_offline(facts)}
