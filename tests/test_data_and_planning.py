from __future__ import annotations

import sqlite3

import pytest
from conftest import AS_OF

from crm_agent.agent.intent import GOAL_ARTIFACT
from crm_agent.agent.plan_builder import PlanBuilder
from crm_agent.agent.planner import RulePlanner
from crm_agent.agent.state import SessionState
from crm_agent.data import Repository, generate
from crm_agent.tools import build_registry


# ------------------------------------------------------------------------------ data layer
def test_generation_is_deterministic(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    generate(a, n_customers=120, seed=3, as_of=AS_OF)
    generate(b, n_customers=120, seed=3, as_of=AS_OF)
    q = "SELECT COUNT(*), ROUND(SUM(amount),2), SUM(LENGTH(category)) FROM transactions"
    ra, rb = (sqlite3.connect(p).execute(q).fetchone() for p in (a, b))
    assert ra == rb and ra[0] > 5000


def test_database_is_opened_read_only(db_path):
    repo = Repository(db_path, "RM001")
    with pytest.raises(sqlite3.OperationalError):
        repo.conn.execute("DELETE FROM customers")


def test_rm_scoping_is_enforced_at_the_repository(db_path):
    r1, r2 = Repository(db_path, "RM001"), Repository(db_path, "RM002")
    mine = {c["customer_id"] for c in r1.list_customers()}
    theirs = {c["customer_id"] for c in r2.list_customers()}
    assert mine and theirs and not (mine & theirs)
    assert r1.customers_by_ids(list(theirs)[:5]) == {}            # cannot fetch another RM's customers by id
    assert r1.bundles(list(theirs)[:5]) == {}
    assert r1.book_size() == len(mine)


def test_filters_are_parameterised(db_path):
    repo = Repository(db_path, "RM001")
    assert repo.list_customers({"cities": ["x' OR '1'='1"]}) == []
    some = repo.list_customers({"cities": ["MUMBAI"], "employment_types": ["salaried"], "min_credit_score": 750})
    assert some and all(c["city"] == "Mumbai" and c["employment_type"] == "salaried" and c["credit_score"] >= 750
                        for c in some)
    assert len(repo.list_customers({"unknown_filter": 1})) == repo.book_size()      # whitelist: ignored


# ------------------------------------------------------------------------------ tool contracts
def test_registry_contracts_are_consistent():
    reg = build_registry()
    produced = reg.artifacts()
    for t in reg.all():
        assert set(t.requires) <= produced, f"{t.name} requires an artifact nobody produces"
        assert t.description and t.provides
    # no dependency cycles: repeated expansion from any artifact terminates at roots
    def depth(a, seen=()):
        assert a not in seen, f"cycle through {a}"
        return 1 + max([depth(r, seen + (a,)) for r in reg.producer_of(a).requires], default=0)
    for a in produced:
        depth(a)


def test_staleness_follows_parameter_sensitivity():
    reg = build_registry()
    lang = reg.stale_artifacts({"language"})
    assert lang == {"message_drafts", "messages", "export"}
    top_n = reg.stale_artifacts({"top_n"})
    assert {"shortlist", "recommendations", "message_drafts", "messages"} <= top_n
    assert not ({"features", "value_scores", "candidates", "propensity", "eligibility"} & top_n)
    product = reg.stale_artifacts({"product"})
    assert {"eligibility", "propensity", "shortlist", "messages"} <= product and "features" not in product
    assert "candidates" in reg.stale_artifacts({"filters"}) and "features" in reg.stale_artifacts({"filters"})


# ------------------------------------------------------------------------------ plan builder
def _session(settings):
    return SessionState.new(settings)


def test_plan_from_scratch_is_ordered_and_complete(settings):
    reg = build_registry()
    steps = PlanBuilder(reg).build([GOAL_ARTIFACT["messages"]], _session(settings), [])
    tools = [s.tool for s in steps]
    assert tools == ["search_customers", "build_features", "score_value", "check_eligibility", "score_propensity",
                     "select_shortlist", "recommend_products", "generate_messages", "compliance_gate"]
    have = set()
    for s in steps:                                   # every step's inputs are produced by an earlier step
        t = reg.get(s.tool)
        assert set(t.requires) <= have
        have |= set(t.provides)


def test_plan_reuses_cached_artifacts(settings):
    reg, sess = build_registry(), _session(settings)
    sess.artifacts.update({k: {} for k in ("candidates", "features", "value_scores", "eligibility", "propensity",
                                           "shortlist", "recommendations", "message_drafts", "messages")})
    pb = PlanBuilder(reg)
    assert pb.build(["messages"], sess, []) == []
    steps = pb.build(["messages"], sess, ["C1"], force={"message_drafts", "messages"})
    assert [s.tool for s in steps] == ["generate_messages", "compliance_gate"]
    assert steps[0].args == {"targets": ["C1"]}
    sess.artifacts.pop("message_drafts")
    sess.artifacts.pop("messages")
    assert [s.tool for s in pb.build(["messages"], sess, [])] == ["generate_messages", "compliance_gate"]


# ------------------------------------------------------------------------------ rule planner
@pytest.fixture()
def rp(db_path):
    return RulePlanner(Repository(db_path, "RM001").cities())


def _with_list(settings):
    s = SessionState.new(settings)
    s.artifacts["shortlist"] = {"rows": [{"customer_id": "C1", "name": "A B", "rank": 1}]}
    return s


def test_headline_request(rp, settings):
    it = rp.parse("Find high-value customers likely to convert for a personal loan this month and generate "
                  "personalized WhatsApp messages.", _session(settings))
    assert it.goals == ["messages"] and it.new_search
    assert it.patch == {"product": "personal_loan", "horizon": "this_month", "high_value_only": True}


def test_filters_counts_and_products(rp, settings):
    it = rp.parse("Which salaried customers in Mumbai should I pitch a credit card this week? Top 5", _session(settings))
    assert it.goals == ["shortlist"]
    assert it.patch["product"] == "credit_card" and it.patch["horizon"] == "this_week" and it.patch["top_n"] == 5
    assert it.filters_patch == {"cities": ["mumbai"], "employment_types": ["salaried"]}
    it = rp.parse("Find the 25 most likely customers for a fixed deposit this quarter, priority and private segments",
                  _session(settings))
    assert it.patch["top_n"] == 25 and it.patch["product"] == "fixed_deposit" and it.patch["horizon"] == "this_quarter"
    assert it.filters_patch["segments"] == ["priority", "private"]
    it = rp.parse("Find customers with income above 2 lakh and credit score above 780 for a loan", _session(settings))
    assert it.filters_patch == {"min_monthly_income": 200000, "min_credit_score": 780}


def test_followup_regenerate_is_scoped_to_targets(rp, settings):
    it = rp.parse("Regenerate the messages in Hindi for the top 3, more formal, no emojis.", _with_list(settings))
    assert it.goals == ["messages"] and it.regenerate and not it.new_search
    assert it.targets == ["top:3"]
    assert it.patch == {"language": "hi", "tone": "formal", "emoji": False}      # note: no top_n


def test_explain_profile_export_and_help(rp, settings):
    s = _with_list(settings)
    assert rp.parse("Why is #2 ranked above the first one?", s).goals == ["explanation"]
    assert rp.parse("why is #2 ranked above the first one?", s).targets == ["2", "1"]
    assert rp.parse("Tell me about C10161", s).goals == ["profile"]
    assert rp.parse("export the drafts to csv", s).goals == ["export"]
    assert rp.parse("hello there", s).goals == ["help"]


def test_explain_does_not_change_parameters(rp, settings):
    it = rp.parse("Why is Fatima ranked first? She has high credit card utilisation", _with_list(settings))
    assert it.goals == ["explanation"] and it.patch == {} and it.filters_patch == {}


def test_unsupported_channel_is_noted_not_obeyed(rp, settings):
    it = rp.parse("Find customers for a personal loan and draft an SMS", _session(settings))
    assert "channel" not in it.patch and any("not supported" in n for n in it.notes)


def test_make_it_top_n_is_a_refinement_not_a_rewrite(rp, settings):
    it = rp.parse("Make it top 5", _with_list(settings))
    assert not it.regenerate and it.patch == {"top_n": 5} and it.targets == []
    it = rp.parse("Make the messages shorter", _with_list(settings))
    assert it.regenerate and it.patch == {"tone": "concise"}


def test_reranking_request_is_understood(rp, settings):
    it = rp.parse("Rank them by expected revenue", _with_list(settings))
    assert it.goals == ["shortlist"] and it.patch == {"rank_by": "expected_value"}
    assert rp.parse("Sort by likelihood instead", _with_list(settings)).patch == {"rank_by": "likelihood"}
