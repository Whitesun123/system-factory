"""M3.4: the coder and both reviewers on configured targets. A loopback stand-in answers; no model runs."""
from __future__ import annotations

import json

import pytest

from systemfactory import coders, evidence, review_panel, reviewers
from systemfactory import roles as roles_mod
from systemfactory.context import BlockedError, TransientError
from systemfactory.ledger import Ledger
from systemfactory.sandbox import CommandResult
from systemfactory.statemachine import WF
from systemfactory.v2.providers.ports import Message
from systemfactory.v2.routing.context import input_bound

from ..conftest import needs_docker, run_all, submit_sample
from .fake_ollama import DIGEST, MODEL, FakeOllama
from .m3 import a_target, configured, context, loaded
from .test_m23_accounting import BUNDLE, FIX, _reply

REVIEW = json.dumps({"analysis": "", "checks": [], "verdict": "approve", "summary": "ok", "findings": []})


# ---- reviewers
def panel(orch, monkeypatch, cfg, bundle=BUNDLE):
    wf = submit_sample(orch, "shipping", config=cfg)
    ctx = context(orch, wf)
    ctx.set_phase = lambda phase: {"n": 1}  # type: ignore[method-assign,assignment,return-value]
    monkeypatch.setattr(review_panel, "review_bundle", lambda *a: bundle)
    return wf, lambda: review_panel.review_panel(ctx)


def test_two_reviewer_roles_share_a_target_in_separate_sessions(orch, monkeypatch):
    with FakeOllama([_reply(REVIEW, pin=100, pout=10)] * 2) as fake:
        wf, run = panel(orch, monkeypatch, loaded(fake.url))
        out = run()
    a, b = (r["messages"] for r in fake.chat_requests)
    assert a[0] != b[0] and a[1] == b[1] and len(a) == len(b) == 2  # own instructions, same evidence, no shared history
    assert [r["reviewer"] for r in out["reviews"]] == ["reviewer-a", "reviewer-b"]
    assert Ledger(orch.store).committed(wf).tokens == 220 and len(Ledger(orch.store).entries(wf)) == 2
    assert "one model on one provider" in out["diversity"]["label"]
    docs = evidence.collect(orch, wf)
    assert {r["model_digest"] for r in docs["review-findings.json"]} == {DIGEST}


@pytest.mark.parametrize("problem", ["context", "model", "schema"])
def test_a_reviewer_that_cannot_run_blocks_for_a_human_instead_of_retrying(orch, monkeypatch, problem):
    roles = {"context": {"context_limit": 2048}, "model": {"model_id": "absent"},
             "schema": {"json_schema": "unsupported"}}[problem]
    with FakeOllama([]) as fake:
        wf, run = panel(orch, monkeypatch, loaded(fake.url, roles={"reviewer_a": roles}))
        with pytest.raises(BlockedError, match="reviewer-a"):
            run()
    assert fake.chat_requests == [] and all(e["status"] == "unsent" for e in Ledger(orch.store).entries(wf))
    assert not orch.store.workflow(wf)["usage"].get("unreported_calls")
    (review,) = orch.store.get_reviews(wf)
    assert review["verdict"] == "error" and not review["simulated"]


def test_an_unusable_review_is_one_ledger_entry(orch, monkeypatch):
    with FakeOllama([_reply("not json", pin=40, pout=2), _reply(REVIEW)]) as fake:
        wf, run = panel(orch, monkeypatch, loaded(fake.url))
        with pytest.raises(TransientError):
            run()
    assert [(e["status"], e["malformed"]) for e in Ledger(orch.store).entries(wf)] == [("settled", 1), ("settled", 0)]


def test_a_credential_that_disappeared_blocks_the_reviewer(orch, monkeypatch):
    monkeypatch.setenv("LOCAL_KEY", "k-123")
    provider = {"id": "local", "kind": "ollama", "locality": "local", "origin": "http://127.0.0.1:9",
                "credential_env": "LOCAL_KEY"}
    wf, run = panel(orch, monkeypatch, loaded(providers=[provider]))
    monkeypatch.delenv("LOCAL_KEY")
    with pytest.raises(BlockedError, match="LOCAL_KEY is not set"):
        run()
    assert Ledger(orch.store).entries(wf) == [] and "k-123" not in str(orch.store.workflow(wf))


def test_a_damaged_snapshot_is_never_replaced_by_a_default(orch):
    options = orch.store.workflow(configured(orch))["options"]
    options["v2"]["config"]["assignments"][1]["primary"]["model_id"] = "swapped"
    with pytest.raises(reviewers.ReviewerError, match="does not match"):
        reviewers.make("reviewer-a", options)
    chosen, notes = reviewers.resolve(["reviewer-a", "reviewer-b"], 2, options, allow_simulated=False)
    assert chosen == [] and len(notes) == 2


# ---- coder (its patch is written but not executed here: the test results are scripted)
def coding(orch, monkeypatch, cfg, passes=True, room=None):
    """`cfg` as given or, with `room`, `cfg(context_limit)` where that many input tokens remain after the brief."""
    wf = submit_sample(orch, "shipping")
    run_all(orch)
    s = orch.store
    if room is not None:
        before = context(orch, wf, "coding", "coding")
        roles_mod.reset_worktree(before, s.workflow(wf)["data"]["reproduce"]["commit"])
        brief = [Message("system", coders.SYSTEM), Message("user", coders.build_prompt(
            before, 2, None, {}, "fresh", [], [], True))]
        cfg = cfg(input_bound(brief, coders.ACTION_SCHEMA, a_target()) + room + 1024)
    configured_options = s.workflow(submit_sample(orch, "shipping", config=cfg))["options"]
    s.update_workflow(wf, options=configured_options)
    ctx = context(orch, wf, "coding", "coding")
    checkpoint = s.workflow(wf)["data"]["reproduce"]["commit"]
    roles_mod.reset_worktree(ctx, checkpoint)
    results = iter(passes if isinstance(passes, list) else [passes] * 50)
    monkeypatch.setattr(ctx, "run_pytest", lambda *a, **k: CommandResult([], "", 0 if next(results) else 1, "", 0.0))
    return wf, lambda: coders.run(ctx, n=2, prev=None, fb={}, strategy="fresh", base=checkpoint, probes=[],
                                  rejected=set(), checkpoint=checkpoint)


def test_coder_runs_on_its_configured_target(orch, monkeypatch):
    replies = [_reply(json.dumps({"action": "list_files"}), pin=70, pout=5), _reply(json.dumps(FIX), pin=90, pout=30)]
    with FakeOllama(replies) as fake:
        wf, run = coding(orch, monkeypatch, loaded(fake.url))
        out = run()
    assert out["model"] == MODEL and out["coder"] == "model" and out["agent"].startswith(f"ollama/{MODEL}")
    calls = orch.store.get_llm_calls(wf)
    assert [c["status"] for c in calls] == ["ok", "ok"] and Ledger(orch.store).committed(wf).tokens == 195
    assert [t["tool"] for t in orch.store.get_tool_calls(wf)] == ["list_files", "submit"]


def test_coder_drops_old_reads_but_keeps_the_brief_and_applied_edits(orch, monkeypatch):
    wrong = {**FIX, "edits": [{**FIX["edits"][0], "replace": FIX["edits"][0]["search"].replace(">", "<")}]}
    right = {**FIX, "edits": [{**FIX["edits"][0], "search": wrong["edits"][0]["replace"]}]}
    read = {"action": "read_file", "path": "shopcart/cart.py"}
    script = [wrong, read, read, right]
    with FakeOllama([_reply(json.dumps(a)) for a in script]) as fake:
        brief = 9000  # the brief alone takes about this much, one file read about 2,000 more
        wf, run = coding(orch, monkeypatch, loaded(fake.url, roles={"coder": {
            "context_limit": brief + 1024, "max_output_tokens": 1024}}), passes=[False, False, True, True])
        run()
    last = fake.chat_requests[-1]["messages"]
    dropped = orch.store.get_llm_calls(wf)[-1]["model_details"]["context"]["omitted"]
    assert dropped and any("Edits applied" in m["content"] for m in last)
    assert [m["role"] for m in last[:2]] == ["system", "user"] and "# Issue" in last[1]["content"]
    assert all(x["role"] != y["role"] for x, y in zip(last, last[1:], strict=False))


def test_a_read_that_does_not_fit_is_replaced_without_costing_a_turn(orch, monkeypatch):
    read = {"action": "read_file", "path": "shopcart/cart.py"}
    listing = {"action": "list_files"}
    script = [read, listing, listing, listing, listing, FIX]  # six turns, the limit: the refused prompt is not one
    with FakeOllama([_reply(json.dumps(a)) for a in script]) as fake:
        wf, run = coding(orch, monkeypatch, lambda limit: loaded(fake.url, roles={"coder": {"context_limit": limit}}),
                         room=1200)
        run()
    second, last = fake.chat_requests[1]["messages"], fake.chat_requests[-1]["messages"]
    assert second[-1]["content"] == coders.TOO_LARGE and len(fake.chat_requests) == 6
    assert orch.store.get_llm_calls(wf)[-1]["model_details"]["context"]["omitted"]
    assert [m["role"] for m in last] == ["system", "user", *["assistant", "user"] * ((len(last) - 2) // 2)]


@pytest.mark.parametrize("problem, error", [("context", BlockedError), ("model", BlockedError),
                                            ("down", TransientError)])
def test_coder_failures_stop_without_another_model(orch, monkeypatch, problem, error):
    roles = {"context": {"context_limit": 1200, "max_output_tokens": 100}, "model": {"model_id": "absent"}, "down": {}}
    with FakeOllama([]) as fake:
        url = "http://127.0.0.1:9" if problem == "down" else fake.url
        wf, run = coding(orch, monkeypatch, loaded(url, roles={"coder": roles[problem]}))
        with pytest.raises(error):
            run()
    assert fake.chat_requests == [] and Ledger(orch.store).committed(wf).tokens == 0


@needs_docker
def test_configured_workflow_end_to_end_in_the_container(orch):
    with FakeOllama([_reply(json.dumps(FIX)), _reply(REVIEW), _reply(REVIEW)]) as fake:
        wf = configured(orch, fake.url)
        run_all(orch)
    row = orch.store.workflow(wf)
    # both models approved without checking anything: the evidence rules, not their verdict, stop the workflow
    assert row["state"] == WF.BLOCKED and row["error"] and len(fake.chat_requests) >= 3
    assert {c["role"] for c in orch.store.get_llm_calls(wf)} == {"coding", "reviewer-a", "reviewer-b"}
    assert row["options"]["execution"] == "docker"
