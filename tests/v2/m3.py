"""Synthetic v2 configurations, endpoints and replies for the M3 suites. No model, no provider, no inference."""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from systemfactory.context import StepContext
from systemfactory.v2.config.load import parse
from systemfactory.v2.config.schema import Provider, Target, WorkflowConfig
from systemfactory.v2.providers.transport import Response

from ..conftest import submit_sample
from .fake_ollama import MODEL


def target(**extra: Any) -> dict:
    return {"provider_id": "local", "model_id": MODEL, "context_limit": 65536, "max_output_tokens": 1024, **extra}


def config(origin: str = "http://127.0.0.1:9", **overrides: Any) -> dict:
    roles = overrides.pop("roles", {})
    return {"schema_version": 2, "mode": "real", "data": {"source_to": ["local"]},
            "providers": [{"id": "local", "kind": "ollama", "locality": "local", "origin": origin}],
            "assignments": [{"role": r, "primary": target(**roles.get(r, {}))}
                            for r in ("coder", "reviewer_a", "reviewer_b")], **overrides}


def loaded(origin: str = "http://127.0.0.1:9", **overrides: Any) -> WorkflowConfig:
    return parse(json.dumps(config(origin, **overrides)))


def a_target(**extra: Any) -> Target:
    return Target.model_validate_json(json.dumps(target(**extra)))


def endpoint(kind: str, prefix: str = "", **extra: Any) -> Provider:
    return Provider.model_validate_json(json.dumps(
        {"id": "local", "kind": kind, "locality": "local", "origin": "http://127.0.0.1:9", "api_prefix": prefix, **extra}))


def configured(orch, url: str = "http://127.0.0.1:9", **overrides) -> int:
    return submit_sample(orch, "shipping", config=loaded(url, **overrides))


def context(orch, wf: int, step: str = "review", role: str = "review") -> StepContext:
    return StepContext(orch.settings, orch.store, orch.git, wf, step, role, 1, time.time() + 60)


class Scripted:
    """An injected transport. Every route it may be asked for is scripted; any other request fails the test."""

    def __init__(self, gets: dict[str, Any], reply: Any = None, status: int = 200):
        self.gets, self.reply, self.status = gets, reply, status
        self.seen: list[tuple[str, str]] = []
        self.posts: list[dict] = []
        self.headers: list[dict] = []

    def get(self, url: str, *, headers: Any, timeout: float) -> Response:
        path = url.removeprefix("http://127.0.0.1:9")
        self.seen.append(("GET", path))
        self.headers.append(dict(headers))
        answer = self.gets[path]
        if isinstance(answer, Exception):
            raise answer
        status, body = answer if isinstance(answer, tuple) else (200, answer)
        return Response(status, body if isinstance(body, str) else json.dumps(body))

    def post(self, url: str, body: dict, *, headers: Any, timeout: float,
             should_stop: Callable[[], None] | None) -> Response:
        self.seen.append(("POST", url.removeprefix("http://127.0.0.1:9")))
        self.headers.append(dict(headers))
        self.posts.append(body)
        if isinstance(self.reply, Exception):
            raise self.reply
        return Response(self.status, self.reply if isinstance(self.reply, str) else json.dumps(self.reply))
