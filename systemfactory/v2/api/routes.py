"""The dashboard's HTTP routes, beside the unchanged v1 routes. Decisions still go through the v1 commands."""
from __future__ import annotations

import asyncio
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ... import projects
from ...config import PROJECT_ROOT
from ...evidence import Sanitizer
from ...ledger import Ledger
from ...orchestrator import Orchestrator
from ...statemachine import IllegalTransition
from ..activation import activate
from ..config.edit import ConfigStore
from ..config.load import ConfigError, credential_source, digest
from ..config.schema import WorkflowConfig
from ..contracts import Profile
from ..providers.service import connect
from ..resources import model_facts
from ..resources.model_activity import ModelActivity, State
from ..resources.telemetry import Telemetry
from . import configuration, evaluations
from .chat import Chat
from .conversations import Conversations
from .demo import demo_run
from .runs import list_runs, run_view
from .stream import Feed, sse

DIST = PROJECT_ROOT / "dashboard" / "dist"
REPORT = PROJECT_ROOT / "evaluation" / "results" / "REPORT.md"
DISCOVERY_SECONDS = 5.0
# the page may only talk to this server; model output can therefore not load or send anything elsewhere
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
NOT_BUILT = ("<!doctype html><title>System Factory</title><p>The dashboard is not built. Run <code>npm ci</code> and "
             "<code>npm run build</code> in <code>dashboard/</code>, or use the <a href='/'>classic dashboard</a>.</p>")


class Assets(StaticFiles):
    async def get_response(self, path: str, scope: Any) -> Any:
        response = await super().get_response(path, scope)
        response.headers.update(HEADERS)
        return response


class ConversationIn(BaseModel):
    title: str = Field(default="New conversation", min_length=1, max_length=120)


class AttachmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"^[^\\/\x00-\x1f]+$")
    content: str = Field(max_length=200_000)


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=40_000)
    role: Literal["coder", "reviewer_a", "reviewer_b"] = "coder"
    attachments: list[str] = Field(default_factory=list, max_length=10)


class RunIn(BaseModel):
    """A workflow a person asked for. `configured` uses the operator's configuration; a client cannot supply one."""
    mode: Literal["simulated", "configured"]
    sample: str | None = None
    project: str | None = Field(default=None, max_length=64)  # a registered project; a sample decides its own
    title: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=20_000)
    profile: Profile | None = None
    conversation: str | None = None
    throttle_ms: int = Field(default=0, ge=0, le=2000)
    held_back: str | None = Field(default=None, max_length=10_000)  # makes it a feature; no agent is shown them


def install(app: FastAPI, orch: Orchestrator, models: ModelActivity, *, config: ConfigStore, demo: bool = False) -> None:
    api = APIRouter(prefix="/api/v2")
    talks = Conversations(orch.settings.data_dir / "conversations.db")
    chat = Chat(talks, config, models)
    telemetry = Telemetry()
    feed = Feed(orch, telemetry, models)
    providers = _Providers(config, models, orch.settings.data_dir)
    app.state.chat, app.state.telemetry, app.state.stream_closing = chat, telemetry, asyncio.Event()

    @api.get("/session")
    def session() -> dict[str, Any]:
        return {"version": app.version, "demo": demo, "configured": config.current is not None, "at": time.time(),
                "project": orch.settings.demo_repo.name, "config": providers.summary(),
                "projects": [{"id": p.id, "summary": p.summary, "own": p.template is None} for p in projects.known(orch.settings).values()],
                "samples": [{"key": k, "project": p.id, "label": v["label"], "title": v["title"], "body": v["body"]}
                            for p in projects.PROJECTS.values() for k, v in p.samples.items()]}

    @api.get("/stream")
    async def stream(request: Request, after: int | None = None,
                     last_event_id: Annotated[str | None, Header()] = None) -> StreamingResponse:
        if last_event_id and last_event_id.isascii() and last_event_id.isdigit():
            after = int(last_event_id)
        return StreamingResponse(feed.follow(after, request.is_disconnected, app.state.stream_closing),
                                 media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @api.get("/telemetry")
    def history() -> dict[str, Any]:
        telemetry.current()
        return {"readings": [r.as_dict() for r in telemetry.history()]}

    @api.get("/runs")
    def runs() -> list[dict[str, Any]]:
        return list_runs(orch)

    @api.get("/runs/{wf_id}")
    def run(wf_id: int) -> dict[str, Any]:
        return _guard(run_view, orch, wf_id)

    @api.post("/runs", status_code=201)
    def start(r: RunIn) -> dict[str, Any]:
        return _guard(_start, orch, talks, config.current, r)

    @api.get("/demo")
    def demonstration() -> dict[str, Any]:
        return demo_run()

    @api.get("/providers")
    def provider_state() -> dict[str, Any]:
        """What is known. Contacts nothing."""
        return providers.view()

    @api.post("/providers/check")
    def check_providers() -> dict[str, Any]:
        """Contacts the configured endpoints because a person asked, and reads metadata only. A POST, so that no other
        web page can cause it."""
        providers.check()
        return providers.view()

    @api.get("/models/facts")
    def facts() -> dict[str, Any]:
        """What is known of each model's architecture, with the source of every field. Contacts nothing."""
        return providers.facts()

    @api.get("/benchmarks")
    def benchmarks() -> dict[str, Any]:
        try:
            return {"report": REPORT.read_text(encoding="utf-8")}
        except OSError:
            return {"report": None}

    configuration.install(api, config, _guard, Ledger(orch.store))
    orch.store.paid_terms = config.paid_terms
    evaluations.install(api, orch.settings.data_dir)
    _conversation_routes(api, talks, chat, orch.settings.demo_repo.name)
    app.include_router(api)
    _pages(app)


def _conversation_routes(api: APIRouter, talks: Conversations, chat: Chat, project: str) -> None:
    @api.get("/conversations")
    def conversations() -> list[dict[str, Any]]:
        return talks.all()

    @api.post("/conversations", status_code=201)
    def create(c: ConversationIn) -> dict[str, Any]:
        return talks.create(c.title, project)

    @api.get("/conversations/{ident}")
    def conversation(ident: str) -> dict[str, Any]:
        return _guard(talks.get, ident)

    @api.patch("/conversations/{ident}")
    def rename(ident: str, c: ConversationIn) -> dict[str, Any]:
        _guard(talks.rename, ident, c.title)
        return talks.get(ident)

    @api.delete("/conversations/{ident}", status_code=204)
    def delete(ident: str) -> None:
        chat.stop(ident)
        _guard(talks.delete, ident)

    @api.post("/conversations/{ident}/attachments", status_code=201)
    def attach(ident: str, a: AttachmentIn) -> dict[str, Any]:
        return _guard(talks.attach, ident, a.name, a.content)

    @api.delete("/conversations/{ident}/attachments/{file}", status_code=204)
    def detach(ident: str, file: str) -> None:
        _guard(talks.detach, ident, file)

    @api.post("/conversations/{ident}/messages")
    def send(ident: str, m: MessageIn) -> StreamingResponse:
        items = _guard(chat.send, ident, m.text, m.role, tuple(m.attachments))

        def body() -> Iterator[str]:
            for item in items:
                yield sse(item["type"], item)

        return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @api.post("/conversations/{ident}/stop")
    def stop(ident: str) -> dict[str, bool]:
        return {"stopping": chat.stop(ident)}


def _start(orch: Orchestrator, talks: Conversations, config: WorkflowConfig | None, r: RunIn) -> dict[str, Any]:
    if r.sample is not None:
        project, chosen_sample = projects.sample(r.sample)
        title, body, source = chosen_sample["title"], chosen_sample["body"], f"sample:{r.sample}"
        ident: str | None = project.id
    else:
        title, body, source, ident = r.title, r.body, "dashboard", r.project
    if r.conversation is not None:
        talks.get(r.conversation)
    options = {"throttle_ms": r.throttle_ms} if r.throttle_ms else {}
    if r.mode == "configured":
        if config is None:
            raise ConfigError("no model configuration is loaded: start the server with --config FILE")
        chosen = config.model_copy(update={"profile": r.profile}) if r.profile else config
        wf_id = orch.submit(title, body, project=ident, source=source, config=chosen, options=options,
                            held_back=r.held_back)
    else:
        wf_id = orch.submit(title, body, project=ident, source=source, runtime="simulated", options=options,
                            held_back=r.held_back)
    if r.conversation is not None:
        talks.add_message(r.conversation, "run", title.strip(), workflow_id=wf_id)
    return {"id": wf_id}


def _guard(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return fn(*args)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]) if e.args else "not found") from e
    except IllegalTransition as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:  # ConfigError, PolicyError and ChatBusy included; their texts are written for people
        raise HTTPException(400, _clean(str(e))) from e


def _clean(text: str) -> str:
    return Sanitizer(PROJECT_ROOT).text(text)


class _Providers:
    """The operator's configuration as the dashboard may see it, with the last observation of each endpoint."""

    def __init__(self, store: ConfigStore, models: ModelActivity, data_dir: Path):
        self.store, self.models, self.data_dir = store, models, data_dir
        self.seen: dict[str, dict[str, Any]] = {}

    @property
    def config(self) -> WorkflowConfig | None:
        return self.store.current

    def summary(self) -> dict[str, Any] | None:
        if self.config is None:
            return None
        try:
            problem, inactive = None, list(activate(self.config, os.environ).inactive)
        except ConfigError as e:
            problem, inactive = _clean(str(e)), []
        return {"sha256": digest(self.config), "mode": self.config.mode, "profile": self.config.profile,
                "problem": problem, "inactive": inactive}

    def check(self) -> None:
        for p in self.config.providers if self.config else ():
            at = time.time()
            try:
                found = connect(p).discover(timeout=DISCOVERY_SECONDS)
            except (ConfigError, LookupError) as e:
                self.seen = {**self.seen, p.id: {"at": at, "status": "unavailable", "detail": _clean(str(e)), "models": {}}}
                self._report(p.id, "not contacted", {})
                continue
            self.seen = {**self.seen, p.id: {
                "at": at, "status": found.status, "detail": _clean(found.safe_detail or "") or None,
                "models": {m.model.model_id: {"residency": m.residency, "digest": m.model.digest,
                                              "quantization": m.model.quantization, "context_tokens": m.context_tokens,
                                              "architecture": m.architecture, "parameters": m.parameters}
                           for m in found.models}}}
            self._report(p.id, found.status, {m.model.model_id: m.residency for m in found.models})

    def _report(self, provider: str, status: str, residency: dict[str, State]) -> None:
        """Pass on what a check found for each configured model, in the provider's own words."""
        for model in dict.fromkeys(t.model_id for t in self._configured() if t.provider_id == provider):
            state: State = "unavailable" if status == "unavailable" else residency.get(model, "unknown")
            self.models.observe(provider, model, state, source=f"provider check ({provider})")

    def _configured(self) -> Iterator[Any]:
        for a in self.config.assignments if self.config else ():
            yield from (a.primary, *a.shortlist, *(x.target for x in a.alternatives),
                        *(a.escalation.targets if a.escalation else ()))

    def facts(self) -> dict[str, Any]:
        """One entry for each model of each provider. Facts stored without a provider belong to a name only while a single
        provider serves it; for a shared name nobody has said which one the file describes."""
        stored, refused = model_facts.load(self.data_dir)
        targets = {(t.provider_id, t.model_id): t for t in self._configured()}
        serving = Counter(model for _, model in targets)
        out = [{"provider": provider or "", "model": model, "facts": f.sourced()}
               for (provider, model), f in stored.items() if not serving[model]]
        for (provider, model), t in targets.items():
            file = stored.get((provider, model)) or (stored.get((None, model)) if serving[model] == 1 else None)
            seen = (self.seen.get(provider) or {}).get("models", {}).get(model) or {}
            known: dict[str, Any] = file.sourced() if file else {}
            said = [(f"provider {provider}", {"identity": seen.get("digest"), **{k: seen.get(k) for k in (
                        "architecture", "parameters", "quantization")}}),
                    ("configuration", {"identity": t.digest, "quantization": t.quantization})]
            for source, fields in said:  # the first source that has a field keeps it
                known = {**{k: {"value": v, "source": source} for k, v in fields.items() if v is not None}, **known}
            out.append({"provider": provider, "model": model, "facts": known})
        return {"models": out, "refused": refused}

    def view(self) -> dict[str, Any]:
        if self.config is None:
            return {"config": None, "providers": [], "targets": [], "management": "unavailable"}
        c = self.config
        return {"config": self.summary(),
                "management": "automatic" if any(p.manage_models for p in c.providers) else "unavailable",
                "providers": [{"id": p.id, "kind": p.kind, "locality": p.locality, "endpoint": p.origin + p.api_prefix,
                               "credential": credential_source(p), "receives_source": p.id in c.data.source_to,
                               "observed": {k: v for k, v in self.seen[p.id].items() if k != "models"}
                               if p.id in self.seen else None} for p in c.providers],
                "targets": [self._target(a.role, use, t, reasons) for a in c.assignments for use, t, reasons in (
                    ("primary", a.primary, ()), *(("shortlist", t, ()) for t in a.shortlist),
                    *(("fallback", x.target, x.reasons) for x in a.alternatives),
                    *(("escalation", t, e.triggers) for e in (a.escalation,) if e for t in e.targets))]}

    def _target(self, role: str, use: str, t: Any, reasons: tuple[str, ...]) -> dict[str, Any]:
        seen = (self.seen.get(t.provider_id) or {}).get("models", {}).get(t.model_id)
        size = t.footprint
        return {"role": role, "use": use, "reasons": list(reasons), "provider": t.provider_id, "model": t.model_id,
                "context_limit": t.context_limit, "max_output_tokens": t.max_output_tokens,
                "quantization": t.quantization, "observed": seen,
                "memory_mib": size.weights_mib + size.kv_cache_mib + size.runtime_overhead_mib if size else None,
                "memory_source": size.source if size else None}


def _pages(app: FastAPI) -> None:
    index = DIST / "index.html"

    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    def page() -> Any:
        if not index.is_file():
            return HTMLResponse(NOT_BUILT, status_code=503, headers=HEADERS)
        return FileResponse(index, headers={**HEADERS, "Cache-Control": "no-cache"})

    if (DIST / "assets").is_dir():
        app.mount("/app/assets", Assets(directory=DIST / "assets"), name="dashboard-assets")


