"""M2.1 remediation: a resumed workflow runs the roles it was admitted with (review H8). No model is contacted."""
from __future__ import annotations

import time

import pytest

from systemfactory.context import BlockedError, StepContext, executes_untrusted, role_snapshot

from ..conftest import submit_sample


def _legacy(orch, wf_id: int, options: dict) -> dict:
    orch.store.update_workflow(wf_id, options=options)  # the record as a pre-M1 writer left it: no policy
    return orch.store.workflow(wf_id)


@pytest.mark.parametrize("reviewers", [None, []])
def test_a_legacy_simulated_row_keeps_its_own_panel_under_changed_host_settings(orch, settings, reviewers):
    """Review H8: a policy-less `runtime=simulated` row inherited the host's two real reviewers at panel selection."""
    settings.reviewers = ["ollama-a", "ollama-b"]  # the host changed since the row was stored
    wf_id = submit_sample(orch, "shipping")
    opts = {"runtime": "simulated"} | ({"reviewers": reviewers} if reviewers is not None else {})
    wf = _legacy(orch, wf_id, opts)
    assert role_snapshot(wf).reviewers == ("simulated-spec", "simulated-diff")


def test_a_legacy_real_row_without_its_assignment_is_blocked(orch, settings):
    settings.reviewers = ["ollama-a", "ollama-b"]
    wf_id = submit_sample(orch, "shipping")
    wf = _legacy(orch, wf_id, {"runtime": "ollama", "coder": "ollama"})
    with pytest.raises(BlockedError, match="without its"):
        role_snapshot(wf)


def test_a_policy_less_row_is_never_treated_as_a_trusted_fixture(orch, settings):
    wf_id = submit_sample(orch, "shipping")
    _legacy(orch, wf_id, {"runtime": "simulated", "execution": "local"})
    ctx = StepContext(settings, orch.store, orch.git, wf_id, "reproduce", "reproduce", 1, time.time() + 60)
    assert executes_untrusted(ctx.wf["options"])
    with pytest.raises(BlockedError, match="Nothing was executed"):
        _ = ctx.backend
