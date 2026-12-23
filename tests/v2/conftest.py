"""Synthetic fixtures only. These values never certify a live provider."""
from datetime import datetime, timezone

import pytest

from systemfactory.llm import ChatResult
from systemfactory.v2.contracts import ModelRef
from systemfactory.v2.providers.ports import Capabilities
from systemfactory.v2.resources.ports import Snapshot


@pytest.fixture
def observed_at() -> datetime:
    return datetime(2000, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def fixture_model() -> ModelRef:
    return ModelRef("fixture", "synthetic-model")


@pytest.fixture
def fixture_capabilities(fixture_model: ModelRef, observed_at: datetime) -> Capabilities:
    return Capabilities(fixture_model, observed_at, "fixture", context_tokens=4096, json_schema="supported")


@pytest.fixture
def fixture_reply(fixture_model: ModelRef) -> ChatResult:
    return ChatResult("{}", fixture_model.model_id, None, None, 0.0, None, None, {"done_reason": "stop"})


@pytest.fixture
def unknown_capacity(observed_at: datetime) -> Snapshot:
    return Snapshot(observed_at, "fixture-device", None, None, None, None, "fixture")


@pytest.fixture
def worktree(tmp_path):
    """A folder with the permissions Git gives a worktree. pytest keeps `tmp_path` itself private to its owner, and on
    Linux the sandbox's unprivileged user rightly cannot read that."""
    folder = tmp_path / "worktree"
    folder.mkdir()
    return folder
