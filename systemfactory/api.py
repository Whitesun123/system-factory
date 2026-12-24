"""FastAPI service: JSON API over the real workflow store, the dashboard, and a background worker.

Binds to localhost only by default and has no authentication: it is a single-user local tool.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

import time

from . import __version__
from . import evidence as evidence_mod
from . import projects
from . import reviewers as reviewers_mod
from .config import Settings, runtime_info
from .llm import redact_obj
from .orchestrator import Orchestrator, Worker
from .roles import ROLE_POLICIES
from .statemachine import IllegalTransition
from .v2.api.routes import install as install_dashboard
from .v2.config.edit import ConfigStore
from .v2.config.schema import WorkflowConfig
from .v2.resources.idle import IdleUnloader

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class IssueIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=20000)
    project: str | None = Field(default=None, max_length=64)  # a registered project (default: shopcart)
    runtime: Literal["simulated", "ollama"] | None = None
    faults: dict[str, int] = Field(default_factory=dict)
    throttle_ms: int = Field(default=0, ge=0, le=2000)


class SampleIn(BaseModel):
    faults: dict[str, int] = Field(default_factory=dict)
    throttle_ms: int = Field(default=0, ge=0, le=2000)
    coder: Literal["default", "simulated-stubborn"] = "default"
    coder_feedback: bool = True
    runtime: Literal["simulated", "ollama"] | None = None
    max_iterations: int | None = Field(default=None, ge=1, le=10)


class DecisionIn(BaseModel):
    actor: str = Field(min_length=1, max_length=80)
    comment: str = Field(default="", max_length=2000)
    # the artifact the human reviewed (workflow data.artifact.sha256); a mismatch refuses the decision
    artifact_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


def close_streams(app: FastAPI) -> None:
    """End event streams and chat answers, which would otherwise keep a stopping server waiting."""
    app.state.stream_closing.set()
    app.state.chat.stop_all()


def create_app(settings: Settings | None = None, *, start_worker: bool = True,
               config: WorkflowConfig | None = None, config_path: Path | None = None, demo: bool = False) -> FastAPI:
    settings = settings or Settings.from_env()
    orch = Orchestrator(settings)
    managed = config is not None and any(p.manage_models for p in config.providers)
    worker = Worker(orch, concurrency=1 if managed else None)  # two workflows would swap models at every turn

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        projects.create_all(settings)  # only what does not exist yet
        if start_worker:
            worker.start()
        idle.start()
        yield
        close_streams(app)
        idle.stop()
        if start_worker:
            worker.stop()

    app = FastAPI(title="System Factory", version=__version__, lifespan=lifespan)
    app.state.orch, app.state.worker = orch, worker
    app.state.models = orch.models  # workflow calls, chat and the idle unloader report into it
    idle = IdleUnloader(config, orch.models)
    status_cache: dict = {}
    allowed_hosts = LOCAL_HOSTS | {h.strip().lower() for h in os.environ.get("SF_ALLOWED_HOSTS", "").split(",") if h.strip()}

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        """What is wrong and where, without the refused input: it may hold an API key."""
        return JSONResponse({"detail": [{k: v for k, v in x.items() if k in ("loc", "msg", "type")} for x in e.errors()]},
                            status_code=422)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        """The API has no authentication, so it only answers local clients:
        - the Host header must name a local host (blocks DNS-rebinding attacks), and
        - state-changing requests carrying an Origin must come from a local origin (blocks cross-site
          requests from any web page the user happens to visit, e.g. a no-cors POST to /cancel)."""
        host = urlsplit("//" + (request.headers.get("host") or "")).hostname or ""
        if host.lower() not in allowed_hosts:
            return JSONResponse({"detail": f"host {host!r} not allowed"}, status_code=403)
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None:
            if (urlsplit(origin).hostname or "").lower() not in allowed_hosts:
                return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        return await call_next(request)

    def guard(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except KeyError as e:
            raise HTTPException(404, str(e)) from e
        except IllegalTransition as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        now = time.time()
        if now - status_cache.get("at", 0) > 10:  # do not hammer Ollama from a 1.5 s polling dashboard
            status_cache.update(at=now, info=runtime_info(settings))
        return {"ok": True, "runtime": status_cache["info"], "counts": orch.store.counts_by_state(),
                "worker": {**worker.health(), "requested": start_worker},  # observed state, not the flag (M5)
                "repo": str(settings.demo_repo)}

    @app.get("/api/samples")
    def samples():
        return [{"key": k, "label": v["label"], "title": v["title"], "project": p.id}
                for p in projects.PROJECTS.values() for k, v in p.samples.items()]

    @app.post("/api/issues", status_code=201)
    def submit_issue(issue: IssueIn):
        wf_id = guard(orch.submit, issue.title, issue.body, project=issue.project, source="dashboard", runtime=issue.runtime,
                      options={"faults": issue.faults, "throttle_ms": issue.throttle_ms})
        return {"workflow_id": wf_id}

    @app.post("/api/samples/{key}", status_code=201)
    def submit_sample(key: str, opts: SampleIn | None = None):
        project, s = guard(projects.sample, key)
        opts = opts or SampleIn()
        options = {"faults": opts.faults, "throttle_ms": opts.throttle_ms}
        if opts.coder != "default":
            options["coder"] = opts.coder
        if not opts.coder_feedback:
            options["coder_feedback"] = False
        wf_id = guard(orch.submit, s["title"], s["body"], project=project.id, source=f"sample:{key}", runtime=opts.runtime,
                      options=options, budget={"max_iterations": opts.max_iterations} if opts.max_iterations else None)
        return {"workflow_id": wf_id}

    @app.get("/api/reviewers")
    def reviewer_adapters():
        out = []
        for name in [*reviewers_mod.FACTORIES, "ollama-a", "ollama-b",
                     *[n for n in settings.reviewers if n.startswith("command:")]]:
            r = reviewers_mod.make(name, settings.runtime_options("ollama"), settings)
            ok, why = r.available()
            out.append({"name": name, "provider": r.provider, "model": r.model, "simulated": r.simulated,
                        "technique": r.technique, "available": ok, "reason": why,
                        "configured": name in settings.reviewers})
        return {"configured": settings.reviewers, "min_reviewers": settings.min_reviewers, "adapters": out}

    @app.get("/api/workflows")
    def list_workflows():
        return redact_obj([{k: w[k] for k in ("id", "issue_title", "issue_source", "kind", "state", "current_step",
                                              "total_attempts", "created_at", "started_at", "finished_at",
                                              "updated_at", "error", "usage")} for w in orch.store.list_workflows()])

    @app.get("/api/workflows/{wf_id}")
    def get_workflow(wf_id: int):
        wf = orch.store.get_workflow(wf_id)
        if wf is None:
            raise HTTPException(404, f"workflow {wf_id} not found")
        steps = orch.store.get_steps(wf_id)
        # secrets are redacted in every API response (M2.5); stored evidence stays byte-exact for verification
        evidence = orch.store.get_evidence(wf_id)
        view = evidence_mod.review_view(wf, evidence, settings.data_dir)
        return {"review_view": view, **redact_obj({"workflow": wf, "steps": steps, "attempts": orch.store.get_attempts(wf_id),
                "events": orch.store.get_events(wf_id), "evidence": evidence,
                "approvals": orch.store.get_approvals(wf_id),
                "iterations": orch.store.get_iterations(wf_id), "reviews": orch.store.get_reviews(wf_id),
                "llm_calls": orch.store.get_llm_calls(wf_id), "tool_calls": orch.store.get_tool_calls(wf_id),
                "test_runs": orch.store.get_test_runs(wf_id),
                "policies": {s["role"]: ROLE_POLICIES.get(s["role"], {}) for s in steps}})}

    @app.get("/api/llm_calls/{call_id}")
    def llm_call(call_id: int):
        c = orch.store.get_llm_call(call_id)
        if c is None:
            raise HTTPException(404, f"llm call {call_id} not found")
        return evidence_mod.Sanitizer(settings.data_dir)(c)

    @app.get("/api/workflows/{wf_id}/export")
    def export_evidence(wf_id: int):
        data = guard(evidence_mod.export_zip, orch, wf_id)
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="system-factory-wf-{wf_id}-evidence.zip"'})

    @app.post("/api/workflows/{wf_id}/approve")
    def approve(wf_id: int, d: DecisionIn):
        guard(orch.approve, wf_id, d.actor, d.comment, d.artifact_sha256, require_binding=True)
        return {"state": orch.store.workflow(wf_id)["state"]}

    @app.post("/api/workflows/{wf_id}/reject")
    def reject(wf_id: int, d: DecisionIn):
        guard(orch.reject, wf_id, d.actor, d.comment, d.artifact_sha256)
        return {"state": orch.store.workflow(wf_id)["state"]}

    @app.post("/api/workflows/{wf_id}/cancel")
    def cancel(wf_id: int):
        guard(orch.cancel, wf_id, "dashboard")
        return {"state": orch.store.workflow(wf_id)["state"]}

    @app.post("/api/workflows/{wf_id}/retry")
    def retry(wf_id: int):
        record = guard(orch.retry, wf_id, "dashboard")
        return {"state": orch.store.workflow(wf_id)["state"], "retry": record}

    install_dashboard(app, orch, app.state.models, config=ConfigStore(config, config_path, settings.data_dir / "configurations"),
                      demo=demo)
    return app
