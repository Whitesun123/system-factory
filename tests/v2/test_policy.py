"""M1.2 effective policy: pure decisions, no store, no provider, no Docker."""
from __future__ import annotations

from typing import Any

import pytest

from systemfactory.config import Settings
from systemfactory.v2.control.policy import PolicyError, Request, resolve

KINDS = {"simulated-spec": "simulated", "simulated-diff": "simulated", "ollama-a": "real-local",
         "ollama-b": "real-local", "claude": "real-cloud", "command:ext": "real-external"}


def _request(runtime: str = "simulated", requested: dict[str, Any] | None = None, *, fixture: bool = True,
             trust: str | None = None, host_execution: str = "local") -> Request:
    defaults = Settings(data_dir="unused-test-dir").runtime_options(runtime) if runtime in ("simulated", "ollama") else {}
    return Request(runtime=runtime, requested=requested or {}, defaults=defaults,
                   host_reviewers=("simulated-spec", "simulated-diff"), host_execution=host_execution,
                   min_reviewers=2, builtin_fixture=fixture, declared_trust=trust)


def _resolve(*args: Any, **kwargs: Any):
    return resolve(_request(*args, **kwargs), KINDS.get)


def test_builtin_simulated_sample_is_a_trusted_fixture_on_the_host_backend():
    p = _resolve()
    assert (p.mode, p.trust, p.backend, p.require_isolation, p.reviewer_top_up) == (
        "simulated", "trusted-fixture", "local", False, True)
    assert p.coder.adapter == "simulated-repair" and [r.adapter for r in p.reviewers] == ["simulated-spec", "simulated-diff"]


def test_non_fixture_issue_requires_isolated_docker_even_in_simulation():
    p = _resolve(fixture=False)
    assert (p.trust, p.backend, p.require_isolation) == ("untrusted", "docker", True)
    assert "not a built-in fixture" in p.trust_basis


def test_real_runtime_is_untrusted_docker_without_top_up_and_records_models():
    p = _resolve("ollama", {"models": {"coder": "c-model", "reviewer_a": "shared", "reviewer_b": "shared"}})
    assert (p.mode, p.trust, p.backend, p.require_isolation, p.reviewer_top_up) == ("real", "untrusted", "docker", True, False)
    assert p.coder.model == "c-model" and [r.model for r in p.reviewers] == ["shared", "shared"]  # disclosed shared model


def test_explicit_mixture_is_labelled_per_role_and_isolated():
    p = _resolve(requested={"reviewers": ["simulated-spec", "claude"]})
    assert p.mode == "mixed" and [r.execution for r in p.reviewers] == ["simulated", "real-cloud"]
    assert (p.trust, p.backend, p.reviewer_top_up) == ("untrusted", "docker", False)


@pytest.mark.parametrize("runtime, requested, message", [
    ("gpt", {}, "unknown runtime"),
    ("simulated", {"coder": "gpt-9"}, "unknown coder"),
    ("simulated", {"coder": "ollama"}, "runtime is simulated"),
    ("ollama", {"coder": "simulated-repair"}, "runtime is real"),
    ("simulated", {"reviewers": ["simulated-spec", "simulated-spec"]}, "named more than once"),
    ("simulated", {"reviewers": ["simulated-spec", "nope"]}, "unknown reviewer adapter 'nope'"),
    ("ollama", {"reviewers": ["ollama-a"]}, "2 independent reviews are required"),
    ("ollama", {"allow_simulated_reviewers": True}, "top-up is only permitted"),
    ("simulated", {"reviewers": ["simulated-spec", "claude"], "allow_simulated_reviewers": True}, "top-up"),
    ("ollama", {"execution": "local"}, "requires the docker backend"),
    ("ollama", {"require_isolation": False}, "requires the docker backend"),
    ("simulated", {"execution": "podman"}, "unknown execution backend"),
    ("simulated", {"execution": "local", "require_isolation": True}, "needs the docker backend"),
    ("simulated", {"policy": {"trust": "trusted-fixture"}}, "computed by System Factory"),
    ("simulated", {"sandbox": "off"}, "unknown workflow option"),
    ("simulated", {"require_isolation": "no"}, "must be true or false"),
    ("simulated", {"faults": {"coding": -1}}, "non-negative"),
    ("simulated", {"throttle_ms": True}, "non-negative integer"),
    ("ollama", {"models": {"planner": "x"}}, "may only name"),
    ("ollama", {"models": {"coder": "two words"}}, "without spaces"),
    ("ollama", {"ollama_url": "http://user:pw@127.0.0.1:11434"}, "credentials"),
    ("ollama", {"ollama_url": "file:///etc/passwd"}, r"http\(s\) URL"),
])
def test_invalid_or_contradictory_requests_are_rejected(runtime, requested, message):
    with pytest.raises(PolicyError, match=message):
        _resolve(runtime, requested)


def test_empty_reviewer_list_means_host_default_as_in_v1_and_empty_host_list_is_rejected():
    assert [r.adapter for r in _resolve(requested={"reviewers": []}).reviewers] == ["simulated-spec", "simulated-diff"]
    req = _request()
    with pytest.raises(PolicyError, match="no reviewer adapters"):
        resolve(Request(**{**{f: getattr(req, f) for f in req.__slots__}, "host_reviewers": ()}), KINDS.get)


def test_simulated_top_up_kept_for_an_all_simulated_panel_and_can_be_disabled():
    assert _resolve(requested={"reviewers": ["simulated-spec"]}).reviewer_top_up is True
    with pytest.raises(PolicyError, match="1 reviewer"):
        _resolve(requested={"reviewers": ["simulated-spec"], "allow_simulated_reviewers": False})


def test_no_declaration_lets_a_real_runtime_run_locally():
    # M1.6: the Python-only trusted-fixture declaration no longer covers model roles (it did in M1).
    with pytest.raises(PolicyError, match="cannot cover model-generated output"):
        _resolve("ollama", {"execution": "local", "require_isolation": False}, trust="trusted-fixture")
    with pytest.raises(PolicyError, match="cannot cover model-generated output"):
        _resolve("ollama", trust="trusted-fixture")
    p = _resolve(trust="trusted-fixture", fixture=False)  # a simulated workflow may still declare its fixtures
    assert (p.trust, p.backend, p.require_isolation) == ("trusted-fixture", "local", False)
    assert "trusted-fixture:declared" in p.labels
    with pytest.raises(PolicyError, match="unknown trust"):
        _resolve(trust="trusted")


def test_declared_untrusted_overrides_fixture_recognition():
    p = _resolve(trust="untrusted")
    assert (p.trust, p.backend) == ("untrusted", "docker")


def test_host_docker_setting_is_respected_for_trusted_fixtures():
    assert _resolve(host_execution="docker").backend == "docker"


def test_labels_name_ablations_and_demo_faults():
    p = _resolve(requested={"coder": "simulated-stubborn", "coder_feedback": False, "faults": {"reproduce": 1},
                            "throttle_ms": 5})
    assert p.labels == ("test-double:stubborn-coder", "ablation:coder-feedback-withheld", "demo:fault-injection",
                        "demo:throttle")


def test_apply_overwrites_policy_keys_and_keeps_others():
    p = _resolve(fixture=False)
    merged = {"runtime": "simulated", "faults": {}, "execution": "local"}
    out = p.apply(merged)
    assert out["execution"] == "docker" and out["require_isolation"] is True and out["faults"] == {}
    assert out["policy"]["version"] == 1 and out["policy"]["trust"] == "untrusted"
    assert merged["execution"] == "local"  # input not mutated


def test_identical_requests_yield_identical_records():
    assert _resolve("ollama").to_record() == _resolve("ollama").to_record()
