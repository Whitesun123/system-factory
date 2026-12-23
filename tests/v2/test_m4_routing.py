"""M4.2: complexity, profiles, context bounds and recorded ordered fallback. A loopback stand-in answers; no model runs."""
from __future__ import annotations

import hashlib
import json

import pytest

from systemfactory import evidence, llm
from systemfactory.context import BlockedError, TransientError
from systemfactory.inference import switch_reason, target_session
from systemfactory.ledger import BudgetRefused, Ledger
from systemfactory.v2.activation import activate
from systemfactory.v2.config.load import ConfigError, from_snapshot, parse, snapshot, summary
from systemfactory.v2.config.schema import Assignment
from systemfactory.v2.routing.context import ContextOverflow
from systemfactory.v2.routing.router import TaskFacts, assess, fallback, select

from .fake_ollama import MODEL, FakeOllama
from .m3 import config, context, loaded, target
from .test_m23_accounting import FIX, _reply
from .test_m3_roles import REVIEW, coding, panel

LOW = assess(TaskFacts(1, revision=False, has_example=True))
ASK = [{"role": "user", "content": "x"}]


def measured(suite="s1", complexity="low", cases=20, correct=10, false=0, seconds=10.0) -> dict:
    return {"suite": suite, "complexity": complexity, "cases": cases, "correct": correct, "false_approvals": false,
            "median_seconds": seconds}


def role(primary: dict | None = None, shortlist=(), alternatives=(), name="coder") -> dict:
    return {"role": name, "primary": target(**(primary or {})), "shortlist": [target(**t) for t in shortlist],
            "alternatives": [{"target": target(**t), "reasons": list(reasons)} for t, reasons in alternatives]}


def assignment(*args, **kw) -> Assignment:
    return Assignment.model_validate_json(json.dumps(role(*args, **kw)))


def with_coder(url="http://127.0.0.1:9", *args, profile="balanced", **kw):
    return loaded(url, profile=profile, assignments=[role(*args, **kw), *config()["assignments"][1:]])


def fits(_):
    return None


def chosen(a: Assignment, profile="balanced", assessment=LOW, problem=fits) -> tuple[str, str]:
    route = select(a, profile, assessment, problem)
    return route.target.model_id, "; ".join(route.reasons)


# ---- complexity
@pytest.mark.parametrize("facts, expected", [
    ((1, False, True), "low"), ((1, True, True), "medium"), ((1, False, False), "medium"), ((2, False, True), "medium"),
    ((3, True, False), "medium"), ((4, False, True), "high")])
def test_complexity_follows_known_facts(facts, expected):
    got = assess(TaskFacts(*facts))
    assert got.complexity == expected and got.factors[0].startswith(str(facts[0]))


def test_a_task_without_scope_is_not_assessed():
    with pytest.raises(ValueError, match="no scope"):
        assess(TaskFacts(0, False, True))


# ---- profiles
A = {"model_id": "a", "measurements": [measured(correct=18, false=2, seconds=30)]}
B = {"model_id": "b", "measurements": [measured(correct=18, false=1, seconds=40)]}
C = {"model_id": "c", "measurements": [measured(correct=12, false=0, seconds=5)]}


def test_each_profile_ranks_by_its_own_measure():
    a = assignment(A, [B, C])
    assert chosen(a, "quality")[0] == "b"  # as correct as a, fewer false approvals
    assert chosen(a, "economy")[0] == "c"
    assert chosen(a, "balanced")[0] == "c"
    suited = assignment(A, [B, {**C, "suits": ["high"]}])
    assert chosen(suited, "balanced")[0] == "a" and chosen(suited, "economy")[0] == "c"
    only = chosen(assignment({**A, "suits": ["high"]}, [B, {**C, "suits": ["high"]}]), "balanced")
    assert only[0] == "b" and "suited to low" in only[1]


@pytest.mark.parametrize("other", [
    {}, {"measurements": [measured(suite="s2", seconds=1)]}, {"measurements": [measured(cases=9, correct=9, seconds=1)]},
    {"measurements": [measured(complexity="high", seconds=1)]}])
@pytest.mark.parametrize("profile", ["economy", "balanced", "quality"])
def test_without_comparable_figures_the_configured_order_decides_and_says_so(other, profile):
    name, why = chosen(assignment(A, [{"model_id": "b", **other}]), profile)
    assert name == "a" and "configured order" in why and "s1" not in why


def test_unknown_complexity_and_ties_keep_the_configured_order():
    assert chosen(assignment(A, [C]), "economy", assessment=None)[0] == "a"
    assert chosen(assignment({**A, "model_id": "z"}, [A]), "quality")[0] == "z"


def test_equal_inputs_give_equal_routes_and_the_best_covered_suite_is_used():
    x = {"model_id": "x", "measurements": [measured("few", cases=10, seconds=1), measured("many", cases=50, seconds=9)]}
    y = {"model_id": "y", "measurements": [measured("many", cases=40, seconds=2), measured("few", cases=10, seconds=5)]}
    a = assignment(x, [y])
    routes = [select(a, "economy", LOW, fits) for _ in range(3)]
    assert routes[0] == routes[1] == routes[2] and routes[0].target.model_id == "y"
    assert "many" in routes[0].reasons[0]


def test_a_load_counts_as_time_when_it_is_measured_for_every_candidate():
    slow = {"model_id": "slow", "load_seconds": 14, "measurements": [measured(correct=18, seconds=20)]}
    fast = {"model_id": "fast", "load_seconds": 8, "measurements": [measured(correct=18, seconds=15)]}
    a = assignment(slow, [fast])

    def pick(profile: str, loaded, a=a) -> tuple[str, str]:
        route = select(a, profile, LOW, fits, loaded)
        return route.target.model_id, route.reasons[0]

    provider = a.primary.provider_id
    for profile in ("economy", "quality"):  # equally correct, so time decides in both
        assert pick(profile, {(provider, "slow")})[0] == "slow"  # 20 beats 15 + 8
        assert pick(profile, set())[0] == "fast"
        assert pick(profile, None)[0] == "fast" and "loading" not in pick(profile, None)[1]
    assert "time includes loading" in pick("economy", set())[1]
    better = assignment(slow, [{**fast, "measurements": [measured(correct=19, seconds=15)]}])
    assert pick("quality", {(provider, "slow")}, better)[0] == "fast"  # time never outweighs correct results
    unknown = assignment(slow, [{k: v for k, v in fast.items() if k != "load_seconds"}])
    name, why = pick("economy", {(provider, "slow")}, unknown)
    assert name == "fast" and "loading is not counted" in why


def test_a_candidate_that_cannot_take_the_request_is_named_and_an_empty_choice_is_none():
    a = assignment(A, [C])
    route = select(a, "economy", LOW, lambda t: "too small" if t.model_id == "c" else None)
    assert route.target.model_id == "a" and [(e.target.model_id, e.why) for e in route.excluded] == [("c", "too small")]
    assert select(a, "economy", LOW, lambda t: "too small") is None


# ---- fallback decisions
def test_alternatives_are_used_in_order_and_only_for_their_reason():
    a = assignment({"model_id": "p"}, [], [({"model_id": "x"}, ["rate_limited"]), ({"model_id": "y"}, ["unavailable"]),
                                           ({"model_id": "z"}, ["unavailable", "model_missing"])])
    start = select(a, "balanced", LOW, fits)
    keys = {t.model_id: t.key for t in a.targets}

    def following(failure, tried, problem=fits):
        got = fallback(a, start, failure, {keys[t] for t in tried}, problem)
        return got and got.target.model_id

    assert following("unavailable", "p") == "y" and following("unavailable", "py") == "z"
    assert following("model_missing", "p") == "z" and following("rate_limited", "px") is None
    assert following("unavailable", "p", lambda t: "small" if t.model_id == "y" else None) == "z"
    assert fallback(assignment(A, [C]), start, "unavailable", set(), fits) is None  # a shortlist is not a fallback


@pytest.mark.parametrize("error, reason", [
    (llm.ModelNotFound("x", sent=False), "model_missing"), (llm.RateLimited("x", sent=False), "rate_limited"),
    (llm.ProviderUnavailable("x", sent=False), "unavailable"), (llm.ProviderUnavailable("x"), None),
    (llm.InferenceTimeout("x"), None), (llm.InferenceTimeout("x", sent=False), None),
    (llm.IdentityMismatch("x", sent=False), None), (llm.AccessRefused("x", sent=False), None),
    (llm.CapacityUncertain("x", sent=False), None), (llm.InvalidModelOutput("x"), None),
    (llm.UnsupportedRequest("x", sent=False), None)])
def test_only_failures_that_provably_never_ran_may_move_a_request(error, reason):
    assert switch_reason(error) == reason


# ---- configuration
def test_shortlist_and_measurements_are_validated():
    with pytest.raises(ConfigError, match="duplicate shortlist"):
        with_coder("http://127.0.0.1:9", {}, [{}])
    with pytest.raises(ConfigError, match="not both"):
        with_coder("http://127.0.0.1:9", {"measurements": [measured(cases=10, correct=9, false=2)]})
    with pytest.raises(ConfigError, match="once per complexity"):
        with_coder("http://127.0.0.1:9", {"measurements": [measured(), measured()]})
    with pytest.raises(ConfigError, match="unknown fallback provider"):
        with_coder("http://127.0.0.1:9", {}, [{"provider_id": "elsewhere"}])
    with pytest.raises(ConfigError, match="ollama.com"):
        activate(with_coder("http://127.0.0.1:9", {}, [{"model_id": "big:cloud"}]), {})


def test_the_summary_shows_every_target_a_role_may_use():
    cfg = with_coder("http://127.0.0.1:9", {}, [{"model_id": "b"}], [({"model_id": "c"}, ["unavailable"])])
    shown = summary(cfg)["roles"]["coder"]
    assert shown["shortlist"] == ["local/b"]
    assert shown["fallback"] == [{"target": "local/c", "reasons": ["unavailable"]}]
    assert activate(cfg, {}).inactive == ()


def test_a_snapshot_stored_before_a_schema_field_existed_still_loads():
    old = snapshot(loaded())["config"]
    for a in old["assignments"]:
        del a["shortlist"], a["primary"]["suits"], a["primary"]["measurements"]
    sha = hashlib.sha256(json.dumps(old, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert from_snapshot({"sha256": sha, "config": old}) == loaded()
    old["limits"]["max_iterations"] = 9
    with pytest.raises(ConfigError, match="does not match"):
        from_snapshot({"sha256": sha, "config": old})
    assert parse(json.dumps(old)).limits.max_iterations == 9


# ---- the recorded path
def router_events(orch, wf):
    return [e for e in orch.store.get_events(wf) if e["actor"] == "router"]


def test_a_missing_model_moves_to_its_alternative_and_the_conversation_stays_there(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([_reply("{}"), _reply("{}")]) as fake:
        cfg = with_coder(fake.url, {"model_id": "absent"}, [], [({}, ["model_missing"])])
        session = target_session(cfg, "coder", context(orch, wf).recorder(1, "coding"),
                                 TaskFacts(1, False, True))
        for _ in range(2):
            session.ask(ASK, schema={}, purpose="p")
    assert session.model == MODEL and len(fake.chat_requests) == 2
    rows = orch.store.get_llm_calls(wf, with_text=True)
    assert [(r["model"], r["status"]) for r in rows] == [("absent", "model_missing"), (MODEL, "ok"), (MODEL, "ok")]
    route = rows[1]["model_details"]["route"]
    assert (route["replaces"], route["failure"], route["complexity"]) == ("local/absent", "model_missing", "low")
    assert [e["status"] for e in Ledger(orch.store).entries(wf)] == ["unsent", "settled", "settled"]
    (event,) = router_events(orch, wf)
    assert event["level"] == "warning" and "switched from local/absent (model_missing) to" in event["message"]


@pytest.mark.parametrize("alternatives", [[], [({}, ["unavailable"])]])
def test_without_a_permitted_alternative_the_failure_stands(orch, alternatives):
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([]) as fake, pytest.raises(llm.ModelNotFound):
        target_session(with_coder(fake.url, {"model_id": "absent"}, [], alternatives), "coder",
                       context(orch, wf).recorder(1, "coding")).ask(ASK, schema={}, purpose="p")
    assert fake.chat_requests == [] and router_events(orch, wf) == []


def test_every_alternative_is_asked_once_and_then_the_last_failure_stands(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([]) as fake, pytest.raises(llm.ModelNotFound, match="gone-2"):
        target_session(with_coder(fake.url, {"model_id": "gone"}, [], [
            ({"model_id": "gone-1"}, ["model_missing"]), ({"model_id": "gone-2"}, ["model_missing"])]),
            "coder", context(orch, wf).recorder(1, "coding")).ask(ASK, schema={}, purpose="p")
    assert [r["model"] for r in orch.store.get_llm_calls(wf)] == ["gone", "gone-1", "gone-2"]


def test_a_request_that_may_have_run_is_not_repeated_on_another_model(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    every = ["unavailable", "model_missing", "rate_limited"]
    with FakeOllama([{"status": 500, "content": "boom"}]) as fake, pytest.raises(llm.ProviderError):
        target_session(with_coder(fake.url, {}, [], [({"variant": "other"}, every)]), "coder",
                       context(orch, wf).recorder(1, "coding")).ask(ASK, schema={}, purpose="p")
    assert len(fake.chat_requests) == 1 and Ledger(orch.store).entries(wf)[0]["status"] == "uncertain"


def test_the_budget_is_checked_again_for_the_alternative(orch):
    wf = orch.store.create_workflow("t", "b", "/r", budget={"max_llm_tokens": 3000})
    with FakeOllama([]) as fake, pytest.raises(BudgetRefused):
        target_session(with_coder(fake.url, {"model_id": "absent"}, [], [
            ({"max_output_tokens": 8192}, ["model_missing"])]), "coder",
            context(orch, wf).recorder(1, "coding")).ask(ASK, schema={}, purpose="p")
    assert fake.chat_requests == [] and Ledger(orch.store).committed(wf).tokens == 0


def test_a_shortlisted_target_takes_what_the_primary_cannot_hold(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    small = {"model_id": "small", "context_limit": 2048}
    long = [{"role": "user", "content": "x" * 4000}]
    with FakeOllama([_reply("{}")]) as fake:
        rec = context(orch, wf).recorder(1, "coding")
        target_session(with_coder(fake.url, small, [{}]), "coder", rec).ask(long, schema={}, purpose="p")
        with pytest.raises(ContextOverflow, match="local/small"):
            target_session(with_coder(fake.url, small), "coder", rec).ask(long, schema={}, purpose="p")
    (row,) = orch.store.get_llm_calls(wf, with_text=True)
    assert row["model_details"]["route"]["excluded"][0]["target"] == "local/small"
    (event,) = router_events(orch, wf)
    assert event["level"] == "info" and "starts with" in event["message"]


# ---- roles
def test_the_patch_names_the_model_that_wrote_it(orch, monkeypatch):
    with FakeOllama([_reply(json.dumps(FIX))]) as fake:
        wf, run = coding(orch, monkeypatch, with_coder(fake.url, {"model_id": "absent"}, [],
                                                       [({}, ["model_missing"])]))
        out = run()
    assert out["model"] == MODEL and out["agent"].startswith(f"ollama/{MODEL}")
    details = orch.store.get_llm_calls(wf, with_text=True)[-1]["model_details"]
    assert details["route"]["complexity"] == "medium" and "a prior revision" in details["route"]["factors"]


def test_a_review_names_the_model_that_answered(orch, monkeypatch):
    with FakeOllama([_reply(REVIEW)] * 2) as fake:
        cfg = loaded(fake.url, assignments=[
            role(), role({"model_id": "absent"}, [], [({}, ["model_missing"])], name="reviewer_a"),
            role(name="reviewer_b")])
        wf, run = panel(orch, monkeypatch, cfg)
        out = run()
    assert {r["model"] for r in out["reviews"]} == {MODEL} and "one model on one provider" in out["diversity"]["label"]
    assert len(router_events(orch, wf)) == 1
    assert "absent" in json.dumps(evidence.collect(orch, wf), default=str)  # the failed attempt stays in the evidence


def test_a_reviewer_whose_alternatives_fail_too_does_not_count(orch, monkeypatch):
    with FakeOllama([_reply(REVIEW)]) as fake:
        cfg = loaded(fake.url, assignments=[
            role(), role({"model_id": "absent"}, [], [({"model_id": "gone"}, ["model_missing"])], name="reviewer_a"),
            role(name="reviewer_b")])
        wf, run = panel(orch, monkeypatch, cfg)
        with pytest.raises((BlockedError, TransientError)):
            run()
    (review,) = orch.store.get_reviews(wf)
    assert (review["verdict"], review["model"]) == ("error", "gone") and fake.chat_requests == []
