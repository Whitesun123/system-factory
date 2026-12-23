"""M3.2 and M3.4: one recorded path for the coder and both reviewers. A loopback stand-in answers; no model runs."""
from __future__ import annotations

import json
import threading
import time

import pytest

from systemfactory import llm
from systemfactory.context import executes_untrusted, role_snapshot
from systemfactory.inference import parse_reply, stored_config, target_session
from systemfactory.ledger import Ledger
from systemfactory.sandbox import Cancelled
from systemfactory.statemachine import WF
from systemfactory.v2.providers.ports import Message
from systemfactory.v2.providers.service import connect, prepare
from systemfactory.v2.routing.context import ContextOverflow, input_bound, plan

from ..conftest import run_all, submit_sample
from .fake_ollama import DIGEST, MODEL, FakeOllama
from .m3 import Scripted, a_target, context, endpoint, loaded, target
from .test_m23_accounting import _reply
from .test_m3_providers import BASALT, completion


# ---- submission
def test_a_configured_workflow_stores_its_snapshot_and_requires_isolation(orch):
    cfg = loaded(assignments=[*loaded().model_dump(mode="json")["assignments"],
                              {"role": "router", "primary": target(model_id="tiny")}])
    wf = orch.store.workflow(submit_sample(orch, "shipping", config=cfg))
    policy = wf["options"]["policy"]
    assert stored_config(wf["options"]) == cfg and policy["config_sha256"] == wf["options"]["v2"]["sha256"]
    assert (policy["mode"], policy["trust"], policy["execution"]) == (
        "real", "untrusted", {"backend": "docker", "require_isolation": True})
    assert "inactive:router-model" in policy["labels"] and executes_untrusted(wf["options"])
    assert wf["budget"]["max_cost_usd"] == 0 and wf["budget"]["max_llm_tokens"] == 600_000
    snap = role_snapshot(wf)
    assert (snap.coder, snap.coder_model, snap.reviewers) == ("model", MODEL, ("reviewer-a", "reviewer-b"))


@pytest.mark.parametrize("extra", [
    {"runtime": "ollama"}, {"budget": {"max_llm_tokens": 1}}, {"options": {"models": {"coder": "x"}}},
    {"options": {"reviewers": ["claude"]}}, {"options": {"execution": "local"}}])
def test_nothing_overrides_a_configuration(orch, extra):
    with pytest.raises(ValueError, match="configuration decides"):
        submit_sample(orch, "shipping", config=loaded(), **extra)
    assert orch.store.list_workflows() == []


@pytest.mark.parametrize("extra, match", [
    ({"runtime": "v2"}, "needs a configuration"), ({"options": {"v2": {}}}, "cannot be supplied"),
    ({"runtime": "ollama", "options": {"reviewers": ["reviewer-a", "reviewer-b"]}}, "cannot be used with runtime"),
    ({"runtime": "ollama", "options": {"coder": "model"}}, "cannot be used with runtime")])
def test_configured_adapters_do_not_exist_without_a_configuration(orch, extra, match):
    with pytest.raises(ValueError, match=match):
        submit_sample(orch, "shipping", **extra)


def test_simulated_configuration_runs_the_simulated_pipeline_with_its_own_limits(orch):
    from systemfactory.v2.config.load import parse
    cfg = parse('{"schema_version": 2, "mode": "simulated", "limits": {"max_iterations": 2}}')
    wf = submit_sample(orch, "shipping", config=cfg)
    run_all(orch)
    row = orch.store.workflow(wf)
    assert row["state"] == WF.AWAITING_APPROVAL and row["budget"]["max_iterations"] == 2
    assert row["options"]["policy"]["mode"] == "simulated" and orch.store.get_llm_calls(wf) == []


# ---- context: exact accounting of what is rendered
def test_the_bound_counts_text_schema_and_framing():
    msgs = [Message("system", "é" * 10), Message("user", "abc")]
    schema = {"type": "object"}
    size = 20 + 3 + len(json.dumps(schema))
    assert input_bound(msgs, schema, a_target()) == size + 2 * 16 + 256
    assert input_bound(msgs, schema, a_target(min_bytes_per_token=2.0)) == -(-size // 2) + 2 * 16 + 256


def test_old_exchanges_are_dropped_in_pairs_and_named_but_required_ones_never():
    msgs = [Message("user", c * 100) for c in "abcdefgh"]
    small = a_target(context_limit=1200, max_output_tokens=200)
    got = plan(msgs, None, small, required=frozenset({0, 1, 6, 7}))
    assert [m.content[0] for m in got.messages] == list("abefgh") and got.omitted_refs == ("message 2", "message 3")
    assert got.input_bound + got.output_bound <= small.context_limit
    with pytest.raises(ContextOverflow, match="nothing was sent"):
        plan(msgs, None, small)


# ---- dispatch
def test_the_reservation_is_the_rendered_request_and_the_reply_settles_it(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([_reply("{}", pin=50, pout=5)]) as fake:
        session = target_session(loaded(fake.url), "coder", context(orch, wf).recorder(1, "coding"))
        messages = [{"role": "user", "content": "hi"}]
        _, call = session.ask(messages, schema={"type": "object"}, purpose="p", seed=9)
    (entry,) = Ledger(orch.store).entries(wf)
    bound = input_bound([Message("user", "hi")], {"type": "object"}, a_target())
    assert (entry["status"], entry["reserved_input_tokens"], entry["reserved_output_tokens"]) == ("settled", bound, 1024)
    assert (entry["input_tokens"], entry["output_tokens"]) == (50, 5)
    (row,) = orch.store.get_llm_calls(wf, with_text=True)
    details = row["model_details"]
    assert row["model_digest"] == DIGEST and row["served_model"] == MODEL and row["id"] == call["id"]
    assert details["target"]["model_id"] == MODEL and details["observed"]["quantization"] == "Q4_K_M"
    assert details["context"] == {"limit": 65536, "input_bound": bound, "output_bound": 1024, "omitted": []}
    assert fake.chat_requests[0]["options"]["num_ctx"] == 65536


@pytest.mark.parametrize("served", [None, "another-model"])
def test_a_reply_from_an_unnamed_or_other_model_is_charged_and_never_used(orch, served):
    wf = orch.store.create_workflow("t", "b", "/r")
    provider = connect(endpoint("basalt", "/v1"), transport=Scripted(BASALT, completion(model=served)))
    t = a_target()
    call = prepare(provider, t, plan([Message("user", "x")], None, t), schema=None, seed=1)
    with pytest.raises(llm.IdentityMismatch):
        context(orch, wf).recorder(1, "coding").dispatch(call)
    (entry,), (row,) = Ledger(orch.store).entries(wf), orch.store.get_llm_calls(wf, with_text=True)
    assert (entry["status"], entry["input_tokens"], entry["output_tokens"], entry["malformed"]) == ("settled", 11, 7, 1)
    assert (row["status"], row["model"], row["served_model"]) == ("identity_mismatch", MODEL, served)


@pytest.mark.parametrize("gets, reply, status, outcome", [
    ({**BASALT, "/v1/models": {"data": []}}, None, 200, "unsent"),
    ({**BASALT, "/v1/models": (500, "")}, None, 200, "unsent"),
    (BASALT, "slow down", 429, "unsent"), (BASALT, "bad schema", 400, "uncertain"), (BASALT, "boom", 500, "uncertain"),
    (BASALT, llm.InferenceTimeout("late"), 200, "uncertain")])
def test_failures_release_only_what_provably_never_ran(orch, gets, reply, status, outcome):
    wf = orch.store.create_workflow("t", "b", "/r")
    transport = Scripted(gets, reply, status)
    t = a_target()
    call = prepare(connect(endpoint("basalt", "/v1"), transport=transport), t,
                   plan([Message("user", "x")], None, t), schema=None, seed=1)
    with pytest.raises(llm.ProviderError):
        context(orch, wf).recorder(1, "coding").dispatch(call)
    (entry,) = Ledger(orch.store).entries(wf)
    assert entry["status"] == outcome and len(transport.posts) <= 1


def test_hostile_text_is_handled_in_linear_time():
    started = time.monotonic()
    assert llm.redact("-----BEGIN PRIVATE KEY-----" * 20_000) == "<redacted:private-key>"
    for text in ("{" * 500_000, "[" * 500_000, '{"a": ' + "9" * 5000 + "}"):
        with pytest.raises(llm.InvalidModelOutput):
            llm.parse_json(text)
    assert time.monotonic() - started < 10  # quadratic matching takes minutes on this input


def test_an_answer_beyond_any_output_limit_is_charged_and_not_used(orch, monkeypatch):
    monkeypatch.setattr(llm, "MAX_CONTENT_CHARS", 100)
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([_reply("x" * 101, pin=5, pout=6)]) as fake, pytest.raises(llm.InvalidModelOutput, match="101"):
        target_session(loaded(fake.url), "coder", context(orch, wf).recorder(1, "coding")).ask(
            [{"role": "user", "content": "x"}], schema={}, purpose="p")
    (entry,), (row,) = Ledger(orch.store).entries(wf), orch.store.get_llm_calls(wf, with_text=True)
    assert (entry["status"], entry["output_tokens"], row["status"], len(row["response"])) == (
        "settled", 6, "invalid_output", 100)


@pytest.mark.parametrize("row", [{"name": "x:cloud"}, {"name": "copy", "remote_model": "x:cloud"}])
def test_v1_also_refuses_a_model_that_ollama_would_forward(orch, monkeypatch, row):
    wf = orch.store.create_workflow("t", "b", "/r")
    client = llm.OllamaClient("http://127.0.0.1:9")
    monkeypatch.setattr(client, "models", lambda timeout=5.0: [row])
    with pytest.raises(llm.AccessRefused, match="ollama.com"):
        context(orch, wf).recorder(1, "coding").chat(client, row["name"], [{"role": "user", "content": "x"}])
    assert Ledger(orch.store).entries(wf)[0]["status"] == "unsent"


def test_one_local_generation_at_a_time_and_a_cancelled_wait_sends_nothing(orch):
    first, second = (orch.store.create_workflow(n, "b", "/r") for n in "ab")
    with FakeOllama([_reply("{}", delay=1.5), _reply("{}")]) as fake:
        cfg = loaded(fake.url)

        def ask(wf: int, recorder=None):
            rec = recorder or context(orch, wf).recorder(1, "coding")
            return target_session(cfg, "coder", rec).ask([{"role": "user", "content": "x"}], schema={}, purpose="p")

        runner = threading.Thread(target=ask, args=(first,))
        runner.start()
        end = time.time() + 10
        while not fake.chat_requests and time.time() < end:
            time.sleep(0.02)
        waiting = context(orch, second).recorder(1, "coding")
        stop_at = time.time() + 0.3

        def stop() -> None:
            if time.time() > stop_at:
                raise Cancelled("stop")

        waiting.should_stop = stop
        with pytest.raises(Cancelled):
            ask(second, waiting)
        assert len(fake.chat_requests) == 1 and Ledger(orch.store).entries(second)[0]["status"] == "unsent"
        runner.join(10)
        ask(second)  # the slot was given back
        assert len(fake.chat_requests) == 2


def test_a_reply_cut_off_at_the_output_limit_is_unusable_even_if_it_parses():
    with pytest.raises(llm.InvalidModelOutput, match="cut off"):
        parse_reply(llm.ChatResult('{"a": 1}', MODEL, 1, 1, 0, 0, 0, {"done_reason": "length"}))
