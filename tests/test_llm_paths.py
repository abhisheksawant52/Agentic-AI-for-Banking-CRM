"""LLM-backed behaviour, exercised with a scripted stand-in model (no network)."""
from __future__ import annotations

import json
import types

import pytest
from conftest import HEADLINE, ScriptedLLM, good_writer

from crm_agent import llm as llm_pkg
from crm_agent.agent import CRMAgent
from crm_agent.agent.planner import RulePlanner
from crm_agent.agent.trace import Tracer
from crm_agent.demo import MisbehavingWriter
from crm_agent.llm.anthropic_client import AnthropicLLM
from crm_agent.llm.base import LLMError, LLMRefusal, LLMUnavailable, NullLLM


def intent_json(**over):
    base = {"goals": ["messages"], "new_search": True, "regenerate": False, "product": "personal_loan",
            "horizon": "this_month", "top_n": 0, "high_value_only": "yes", "rank_by": "unspecified", "language": "",
            "tone": "unspecified", "emoji": "unspecified", "channel": "unspecified", "cities": [], "segments": [],
            "employment_types": [], "min_monthly_income": 0, "min_credit_score": 0, "min_age": 0, "max_age": 0,
            "clear_filters": False, "targets": [], "clarification": ""}
    base.update(over)
    return base


def make_agent(settings, handler):
    llm = ScriptedLLM(handler)
    a = CRMAgent(settings, llm=llm, tracer=Tracer())
    return a, llm


def dispatch(planner_out, writer=good_writer):
    def h(system, user, schema):
        return planner_out(user) if "message" not in schema["properties"] else writer(system, user, schema)
    return h


# ------------------------------------------------------------------------------ LLM planner
def test_llm_planner_drives_the_same_pipeline(settings):
    agent, llm = make_agent(settings, dispatch(lambda u: intent_json(top_n=4)))
    sess = agent.new_session()
    r = agent.handle(HEADLINE, sess)
    assert r.intent.source == "llm" and sess.params["top_n"] == 4 and len(sess.shortlist_rows()) <= 4
    assert {m["source"] for m in sess.artifacts["messages"].values()} == {"llm"}
    assert all(m["status"] == "OK" for m in sess.artifacts["messages"].values())


def test_llm_planner_output_is_sanitised(settings):
    bad = intent_json(product="crypto", top_n=9999, tone="aggressive", language="klingon", channel="telegram",
                      cities=["Mumbai"], min_credit_score=5)
    agent, _ = make_agent(settings, dispatch(lambda u: bad))
    r = agent.handle("whatever", agent.new_session())
    assert r.intent.patch == {"high_value_only": True} or "product" not in r.intent.patch
    assert "tone" not in r.intent.patch and "language" not in r.intent.patch and "top_n" not in r.intent.patch
    assert r.intent.filters_patch == {"cities": ["mumbai"]}
    assert any("telegram" in n for n in r.intent.notes)


def test_llm_planner_sends_session_context_but_no_customer_pii(settings):
    seen = []
    agent, llm = make_agent(settings, dispatch(lambda u: seen.append(u) or intent_json()))
    sess = agent.new_session()
    agent.handle(HEADLINE, sess)
    agent.handle("Why is #1 ranked on top?", sess)
    second = json.loads(seen[-1])
    assert second["context"]["shortlist"][0]["rank"] == 1 and second["rm_message"].startswith("Why")
    assert "phone" not in seen[-1].lower() and "+91" not in seen[-1]


def test_llm_planner_failure_falls_back_to_rules(settings):
    def fail(system, user, schema):
        raise LLMError("quota exceeded")
    agent, _ = make_agent(settings, fail)
    r = agent.handle(HEADLINE, agent.new_session())
    assert r.intent.source == "rules" and any("quota exceeded" in n for n in r.intent.notes)
    assert "Funnel:" in r.text                                           # the user still gets an answer
    assert "quota exceeded" in r.text


def test_llm_clarification_is_relayed(settings):
    out = intent_json(goals=["help"], clarification="Which product do you want to pitch?")
    agent, _ = make_agent(settings, dispatch(lambda u: out))
    r = agent.handle("do the thing", agent.new_session())
    assert r.text == "Which product do you want to pitch?" and r.plan == []


# ------------------------------------------------------------------------------ LLM writer
def test_writer_receives_minimal_facts_and_a_strict_prompt(settings):
    agent, llm = make_agent(settings, dispatch(lambda u: intent_json(top_n=2)))
    agent.handle(HEADLINE, agent.new_session())
    writer_calls = [c for c in llm.calls if "message" in c["schema"]["properties"]]
    assert writer_calls
    for c in writer_calls:
        payload = json.loads(c["user"])["facts"]
        assert "customer_id" not in payload and "phone" not in json.dumps(payload).lower()
        assert payload["first_name"] and payload["rate_display"]
        assert "ONLY the facts" in c["system"] and "never mention" in c["system"].lower()


def test_hallucinating_writer_is_repaired_then_replaced_by_template(settings):
    writer = MisbehavingWriter()
    agent = CRMAgent(settings, llm=writer, tracer=Tracer())
    agent.planner = RulePlanner(agent.repo.cities())
    sess = agent.new_session()
    r = agent.handle("Find the top 3 high-value customers for a personal loan this month and write WhatsApp messages.", sess)
    msgs = sess.artifacts["messages"]
    assert msgs and all(m["status"] == "OK" and m["source"] == "template" for m in msgs.values())
    assert not any("uaranteed" in m["text"] or "6.99" in m["text"] for m in msgs.values())
    assert [s["tool"] for s in r.plan].count("compliance_gate") == 1                 # initial plan only; repairs are dynamic
    kinds = [e["kind"] for e in r.events]
    assert kinds.count("replan") == 2
    assert sum(e["kind"] == "step_end" and e["tool"] == "compliance_gate" for e in r.events) == 3
    assert "failed compliance" in r.text and "Guaranteed" not in r.text.split("WhatsApp draft")[1]


def test_writer_failure_degrades_to_templates(settings):
    def h(system, user, schema):
        if "message" in schema["properties"]:
            raise LLMRefusal("declined")
        return intent_json()
    agent, _ = make_agent(settings, h)
    sess = agent.new_session()
    r = agent.handle(HEADLINE, sess)
    assert {m["source"] for m in sess.artifacts["messages"].values()} == {"template"}
    assert "LLM writer failed" in r.text


def test_non_offline_language_is_routed_to_the_llm_writer(settings):
    agent, llm = make_agent(settings, dispatch(lambda u: intent_json(language="ta")))
    sess = agent.new_session()
    agent.handle(HEADLINE, sess)
    langs = {json.loads(c["user"])["facts"]["language"] for c in llm.calls if "message" in c["schema"]["properties"]}
    assert langs == {"ta"}


def test_offline_mode_flags_languages_it_cannot_write(agent, session):
    agent.handle("Find customers for a personal loan this month, write messages in Tamil", session)
    assert all(m["language"] == "en" for m in session.artifacts["messages"].values())
    r = agent.handle("Regenerate in Tamil", session)
    assert "needs the LLM writer" in r.text


# ------------------------------------------------------------------------------ factory / adapter
def test_factory_modes(settings, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert isinstance(llm_pkg.make_llm(settings), NullLLM)
    settings.llm_mode = "auto"
    n = llm_pkg.make_llm(settings)
    assert not n.available and "credentials" in n.reason
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert "CRM_LLM_MODEL" in llm_pkg.make_llm(settings).reason                  # key but no model -> offline
    settings.llm_mode = "anthropic"
    with pytest.raises(LLMError):
        llm_pkg.make_llm(settings)                                               # explicit mode must fail loudly
    settings.model = "some-model"
    assert llm_pkg.make_llm(settings).available


class FakeMessages:
    def __init__(self, resp):
        self.resp, self.kwargs = resp, None

    def create(self, **kw):
        self.kwargs = kw
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp


def reply(text="{}", stop="end_turn"):
    return types.SimpleNamespace(
        stop_reason=stop, usage=types.SimpleNamespace(input_tokens=10, output_tokens=5),
        content=[types.SimpleNamespace(type="thinking", thinking=""), types.SimpleNamespace(type="text", text=text)])


@pytest.fixture()
def adapter(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    a = AnthropicLLM("some-model")
    a.client = types.SimpleNamespace(messages=FakeMessages(reply('{"message": "hi"}')))
    return a


def test_adapter_request_shape_and_parsing(adapter):
    out = adapter.complete_json(system="S", user="U", schema={"type": "object"}, effort="low")
    kw = adapter.client.messages.kwargs
    assert out == {"message": "hi"}
    assert kw["model"] == "some-model" and kw["system"] == "S" and kw["messages"] == [{"role": "user", "content": "U"}]
    assert kw["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert "tool_choice" not in kw and "temperature" not in kw
    assert adapter.usage == {"calls": 1, "input_tokens": 10, "output_tokens": 5}


@pytest.mark.parametrize("resp,exc", [
    (reply(stop="refusal"), LLMRefusal), (reply(stop="max_tokens"), LLMError),
    (reply("not json"), LLMError), (types.SimpleNamespace(stop_reason="end_turn", content=[],
                                                          usage=types.SimpleNamespace(input_tokens=1, output_tokens=1)), LLMError),
])
def test_adapter_failure_modes(adapter, resp, exc):
    adapter.client.messages.resp = resp
    with pytest.raises(exc):
        adapter.complete_json(system="S", user="U", schema={})


def test_adapter_maps_sdk_errors(adapter):
    import anthropic
    import httpx2
    req = httpx2.Request("POST", "https://example.invalid")
    adapter.client.messages.resp = anthropic.APIConnectionError(request=req)
    with pytest.raises(LLMError, match="Network"):
        adapter.complete_json(system="S", user="U", schema={})
    adapter.client.messages.resp = anthropic.APIStatusError(
        "boom", response=httpx2.Response(529, request=req), body=None)
    with pytest.raises(LLMError, match="529"):
        adapter.complete_json(system="S", user="U", schema={})


def test_null_llm_raises_unavailable():
    with pytest.raises(LLMUnavailable):
        NullLLM("x").complete_json(system="", user="", schema={})
