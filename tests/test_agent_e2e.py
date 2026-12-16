from __future__ import annotations

import csv
import json
import re

import pytest
from conftest import HEADLINE

from crm_agent.agent import CRMAgent, SessionState
from crm_agent.agent.trace import Tracer
from crm_agent.config import Policy
from crm_agent.data import Repository
from crm_agent.domain.compliance import check_message

DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def tools_of(result):
    return [s["tool"] for s in result.plan]


@pytest.fixture()
def done(agent, session):
    """Session after the headline request."""
    r = agent.handle(HEADLINE, session)
    return agent, session, r


# ---------------------------------------------------------------------------- headline use case
def test_headline_request_produces_a_compliant_ranked_shortlist(done):
    agent, sess, r = done
    assert tools_of(r) == ["search_customers", "build_features", "score_value", "check_eligibility",
                           "score_propensity", "select_shortlist", "recommend_products", "generate_messages",
                           "compliance_gate"]
    rows = sess.shortlist_rows()
    assert 1 <= len(rows) <= 10
    ps = [x["p"] for x in rows]
    assert ps == sorted(ps, reverse=True)                              # ranked by likelihood
    assert all(x["tier"] in ("Platinum", "Gold") for x in rows)        # high-value only
    msgs = sess.artifacts["messages"]
    assert set(msgs) == {x["customer_id"] for x in rows}
    assert all(m["status"] == "OK" for m in msgs.values())
    assert "Funnel:" in r.text and "T&C apply" in r.text


def test_shortlist_respects_consent_scope_and_eligibility(done):
    agent, sess, _ = done
    book = {c["customer_id"]: c for c in agent.repo.list_customers()}
    elig = sess.artifacts["eligibility"]
    for row in sess.shortlist_rows():
        c = book[row["customer_id"]]                                   # only this RM's customers
        assert c["whatsapp_opt_in"] == 1 and c["dnd"] == 0 and c["kyc_status"] == "verified"
        e = elig[row["customer_id"]]
        assert e["eligible"] or e["fallback"]
        assert row["offer"]["offer_amount"] > 0


def test_every_draft_independently_passes_the_gate_and_is_grounded(done):
    agent, sess, _ = done
    policy = Policy()
    drafts = sess.artifacts["message_drafts"]
    for cid, m in sess.artifacts["messages"].items():
        assert not check_message(m["text"], drafts[cid]["facts"], policy) or \
            all(v.severity == "warn" for v in check_message(m["text"], drafts[cid]["facts"], policy))
        f = sess.artifacts["features"][cid]
        assert f["first_name"] in m["text"]
        assert str(f["credit_score"]) not in m["text"]                  # no sensitive data in copy
        assert "STOP" in m["text"]


def test_messages_are_personalised_not_identical(done):
    _, sess, _ = done
    texts = [m["text"] for m in sess.artifacts["messages"].values()]
    assert len(set(texts)) == len(texts)


def test_messages_follow_each_customers_preferred_language(done):
    _, sess, _ = done
    feats = sess.artifacts["features"]
    for cid, m in sess.artifacts["messages"].items():
        pref = feats[cid]["preferred_language"]
        if pref == "hi":
            assert DEVANAGARI.search(m["text"]) and m["language"] == "hi"
        elif pref == "en":
            assert not DEVANAGARI.search(m["text"])
        else:                                                           # not writable offline -> English, flagged
            assert m["language"] == "en"


# ------------------------------------------------------------------------------- explainability
def test_explain_reuses_state_and_cites_reasons(done):
    agent, sess, _ = done
    r = agent.handle("Why is #1 ranked on top?", sess)
    assert tools_of(r) == ["explain_customer"]
    top = sess.shortlist_rows()[0]
    assert top["name"] in r.text and "logit" in r.text and top["reasons"][0] in r.text


def test_explain_exclusion_reasons(done):
    agent, sess, _ = done
    names = {x["customer_id"]: f"{x['first_name']} {x['last_name']}" for x in agent.repo.roster()}
    dropped = sess.artifacts["shortlist"]["dropped"]
    inel = next(c for c, d in dropped.items() if d["stage"] == "ineligible")
    r = agent.handle(f"Why isn't {names[inel]} on the list?", sess)
    assert "NOT on the list" in r.text and dropped[inel]["detail"] in r.text
    excl = next(iter(sess.artifacts["candidates"]["excluded"]))
    r = agent.handle(f"why is {names[excl]} not there", sess)
    assert "NOT on the list" in r.text


def test_cannot_discuss_customers_outside_the_book(done, db_path):
    agent, sess, _ = done
    other = Repository(db_path, "RM002").list_customers()[0]
    r = agent.handle(f"Tell me about {other['customer_id']}", sess)
    assert "not in your book" in r.text or "could not find" in r.text
    assert other["last_name"] not in r.text or other["customer_id"] not in sess.artifacts.get("profile", {})


# ----------------------------------------------------------------------------------- state
def test_regenerate_for_top_n_replans_only_two_steps_and_is_scoped(done):
    agent, sess, _ = done
    before = {c: m["text"] for c, m in sess.artifacts["messages"].items()}
    top3 = [r["customer_id"] for r in sess.shortlist_rows()[:3]]
    r = agent.handle("Regenerate the messages in Hindi for the top 3, more formal, no emojis.", sess)
    assert tools_of(r) == ["generate_messages", "compliance_gate"]
    after = {c: m for c, m in sess.artifacts["messages"].items()}
    for c in top3:
        assert after[c]["language"] == "hi" and DEVANAGARI.search(after[c]["text"])
        assert "\U0001F44B" not in after[c]["text"]
    for c in set(before) - set(top3):
        assert after[c]["text"] == before[c]                            # untouched
    assert sess.params["language"] == "auto" and sess.params["tone"] == "friendly"   # no leak into globals
    assert set(sess.customer_prefs) == set(top3)


def test_language_change_for_everyone_is_global_and_invalidates_only_messages(done):
    agent, sess, _ = done
    ids = [r["customer_id"] for r in sess.shortlist_rows()]
    r = agent.handle("Rewrite all the messages in English, more concise", sess)
    assert tools_of(r) == ["generate_messages", "compliance_gate"]
    assert sess.params["language"] == "en" and sess.params["tone"] == "concise"
    assert all(sess.artifacts["messages"][c]["language"] == "en" for c in ids)
    assert all(len(sess.artifacts["messages"][c]["text"]) < 500 for c in ids)


def test_refinement_recomputes_from_the_filters_down_and_keeps_style_choices(done):
    agent, sess, _ = done
    agent.handle("Regenerate in Hindi for everyone", sess)
    r = agent.handle("Now only salaried customers in Mumbai, top 5", sess)
    assert tools_of(r)[0] == "search_customers"
    assert len(sess.shortlist_rows()) <= 5
    book = {c["customer_id"]: c for c in agent.repo.list_customers()}
    assert all(book[x["customer_id"]]["city"] == "Mumbai" and book[x["customer_id"]]["employment_type"] == "salaried"
               for x in sess.shortlist_rows())
    assert sess.params["language"] == "hi"                              # style survives a refinement


def test_new_search_resets_filters_and_product(done):
    agent, sess, _ = done
    agent.handle("Only Mumbai", sess)
    agent.handle("Find customers for a credit card this week", sess)
    assert sess.params["product"] == "credit_card" and sess.params["horizon"] == "this_week"
    assert sess.params["filters"] == {}


def test_unchanged_request_is_a_no_op(done):
    agent, sess, _ = done
    r = agent.handle("Generate messages for these customers", sess)
    assert r.plan == [] and "Funnel:" in r.text


def test_ambiguous_name_asks_instead_of_guessing(agent, session):
    agent.handle("Find customers for a personal loan this month", session)
    firsts = {}
    for x in agent.repo.roster():
        firsts.setdefault(x["first_name"], []).append(x)
    name = next(n for n, v in firsts.items() if len(v) > 1 and not any(
        c["customer_id"] in {r["customer_id"] for r in session.shortlist_rows()} for c in v))
    r = agent.handle(f"Tell me about {name}", session)
    assert "which one do you mean" in r.text


# ------------------------------------------------------------------------------- adaptive loop
def test_critic_relaxes_default_floor_but_not_explicit_constraints(agent, session):
    r = agent.handle("Find the top 15 high-value salaried customers in Mumbai likely to convert for a personal "
                     "loan this month", session)
    sl = session.artifacts["shortlist"]
    assert sl["relaxed"] and "relaxing" in sl["relaxed"][0]
    assert sl["applied"]["min_propensity"] < Policy().min_propensity
    assert "replan" in [e["kind"] for e in r.events]
    assert all(row["segment"] is not None for row in sl["rows"])
    book = {c["customer_id"]: c for c in agent.repo.list_customers()}
    assert all(book[x["customer_id"]]["employment_type"] == "salaried" for x in sl["rows"])   # filter never loosened


def test_impossible_request_halts_early_with_a_reason(agent, session):
    r = agent.handle("Find customers with credit score above 899 for a personal loan", session)
    assert [e["tool"] for e in r.report.executed] == ["search_customers"]          # planned 6, stopped after 1
    assert len(r.plan) > 1 and r.report.halted and "No customers" in r.text
    r = agent.handle("Find customers in Mumbai for a personal loan", session)       # recovers on the next turn
    assert "Funnel" in r.text


def test_tool_failure_is_contained(agent, session, monkeypatch):
    def boom(self, ctx):
        raise RuntimeError("feature store unavailable")
    monkeypatch.setattr(type(agent.registry.get("build_features")), "run", boom)
    r = agent.handle(HEADLINE, session)
    assert "went wrong" in r.text and "feature store unavailable" in r.text
    assert tools_of(r)[:2] == ["search_customers", "build_features"]
    assert "messages" not in session.artifacts                          # nothing half-baked leaks out


# ----------------------------------------------------------------------------------- outputs
def test_export_writes_only_approved_drafts_pending_rm_approval(done, settings):
    agent, sess, _ = done
    r = agent.handle("Export the drafts", sess)
    files = sess.artifacts["export"]["files"]
    with open(files["csv"], encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    with open(files["json"], encoding="utf-8") as fh:
        doc = json.load(fh)
    assert len(rows) == len(sess.shortlist_rows()) == len(doc["entries"])
    assert {x["status"] for x in rows} == {"PENDING_RM_APPROVAL"}
    assert all("STOP" in x["message"] for x in rows)
    assert "PENDING_RM_APPROVAL" in r.text


def test_export_without_a_search_is_refused_politely(agent, session):
    r = agent.handle("Export the drafts", session)
    assert "no shortlist" in r.text.lower() and r.plan == []


def test_profile_tool(done):
    agent, sess, _ = done
    top = sess.shortlist_rows()[0]
    r = agent.handle(f"Tell me about {top['name']}", sess)
    assert tools_of(r) == ["customer_profile"] and top["customer_id"] in r.text and "Reachability" in r.text


def test_help_for_out_of_scope_requests(agent, session):
    r = agent.handle("what's the weather", session)
    assert r.plan == [] and "Try:" in r.text


# ------------------------------------------------------------------------------- persistence
def test_session_roundtrips_through_json(done, settings):
    agent, sess, _ = done
    agent.handle("Regenerate in Hindi for the top 2", sess)
    again = SessionState.load(settings.session_dir, sess.session_id)
    assert again.params == sess.params and again.explicit == sess.explicit
    assert again.customer_prefs == sess.customer_prefs and again.turn == sess.turn
    assert set(again.artifacts) == set(sess.artifacts)
    # the restored session keeps working without recomputation
    r = agent.handle("Why is #1 ranked on top?", again)
    assert tools_of(r) == ["explain_customer"]


def test_trace_is_structured_and_complete(done, tmp_path):
    agent, sess, r = done
    kinds = [e["kind"] for e in r.events]
    assert kinds[0] == "turn_start" and kinds[-1] == "turn_end"
    assert {"intent", "invalidate", "plan", "step_start", "step_end"} <= set(kinds)
    assert all("ts" in e and "node" in e for e in r.events)
    ends = [e for e in r.events if e["kind"] == "step_end"]
    assert [e["tool"] for e in ends] == tools_of(r)
    json.dumps(r.events, default=str)                                   # serialisable for shipping


def test_trace_jsonl_sink(settings, tmp_path):
    p = tmp_path / "trace.jsonl"
    a = CRMAgent(settings, tracer=Tracer(p))
    a.handle("Find customers for a personal loan", a.new_session())
    a.close()
    lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert lines and lines[0]["kind"] == "turn_start" and any(x["kind"] == "step_end" for x in lines)


# ------------------------------------------------------------------------------------ CLI errors
def test_cli_reports_configuration_errors_without_a_traceback(db_path, monkeypatch, capsys):
    from crm_agent.cli import main
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CRM_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    assert main(["--db", str(db_path), "--llm", "anthropic", "ask", "hello"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error:") and "--llm offline" in err and "Traceback" not in err
    assert main(["--db", str(db_path), "--llm", "offline", "--rm", "RM999", "ask", "hello"]) == 2
    assert "Unknown RM id" in capsys.readouterr().err


def test_cli_ask_runs_end_to_end(db_path, capsys, tmp_path, monkeypatch):
    from crm_agent import cli
    monkeypatch.setenv("CRM_VAR_DIR", str(tmp_path))
    assert cli.main(["--db", str(db_path), "--llm", "offline", "ask", "Find the top 2 customers for a fixed deposit"]) == 0
    out = capsys.readouterr().out
    assert "Funnel:" in out and "Fixed Deposit" in out
