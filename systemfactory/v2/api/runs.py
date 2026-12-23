"""One workflow as a `Run`: agents, spans, messages, checks and the decision, built only from durable records.

The dashboard draws every view from this one shape, whether it is live, replayed or the labelled demonstration.
Nothing here is estimated: a duration, token count or model that was not recorded is None. Prompts, replies and
reviewer reasoning are never included, and every text passes the evidence sanitizer."""
from __future__ import annotations

from typing import Any

from ...evidence import Sanitizer, review_view
from ...orchestrator import Orchestrator
from ...statemachine import STEP, TRANSITIONS, WF

RUN_FORMAT = 1
TEXT_LIMIT = 4_000
DIFF_LIMIT = 200_000
STEP_AGENT = {  # step -> (agent id, name, kind)
    "triage": ("triage", "Triage", "planner"), "requirements": ("requirements", "Requirements", "planner"),
    "plan": ("planner", "Planner", "planner"), "workspace": ("workspace", "Workspace", "tool"),
    "reproduce": ("reproduce", "Reproduction", "test"), "coding": ("coder", "Coder", "coder"),
    "testing": ("tests", "Test runner", "test"), "review": ("panel", "Review panel", "control"),
    "feedback": ("aggregator", "Aggregator", "control"), "quality_gate": ("gate", "Quality gate", "control"),
    "approval": ("human", "Human approval", "human"), "support": ("support", "Support", "coder"),
    "answer_review": ("answer-review", "Answer review", "reviewer")}
ACTIVE_CALL = {"reserved": "waiting", "dispatched": "inference"}


def list_runs(orch: Orchestrator) -> list[dict[str, Any]]:
    clean = Sanitizer(orch.settings.data_dir)
    return [clean(_head(wf)) for wf in orch.store.list_workflows()]


def _head(wf: dict) -> dict[str, Any]:
    policy = wf["options"].get("policy") or {}
    return {"id": wf["id"], "origin": "live", "title": wf["issue_title"], "source": wf["issue_source"],
            "project": wf["repo"].replace("\\", "/").rstrip("/").rsplit("/", 1)[-1], "kind": wf["kind"],
            "state": wf["state"], "step": wf["current_step"],
            "mode": policy.get("mode"), "execution": wf["options"].get("execution"),
            "profile": ((wf["options"].get("v2") or {}).get("config") or {}).get("profile"),
            "labels": list(policy.get("labels") or []), "actions": actions(wf),
            "created_at": wf["created_at"], "started_at": wf["started_at"], "finished_at": wf["finished_at"],
            "updated_at": wf["updated_at"], "error": wf["error"], "budget": wf["budget"], "usage": wf["usage"]}


def actions(wf: dict) -> list[str]:
    """What the server would accept now. The dashboard offers nothing else, and the server checks again."""
    legal = TRANSITIONS.get(wf["state"], set())
    found = []
    if wf["state"] == WF.AWAITING_APPROVAL:
        found += ["approve", "reject"]
    if WF.QUEUED in legal and wf["state"] in (WF.BLOCKED, WF.FAILED):
        found.append("retry")
    if WF.CANCELLED in legal and not wf["cancel_requested"]:
        found.append("cancel")
    return found


def run_view(orch: Orchestrator, wf_id: int) -> dict[str, Any]:
    """Raises KeyError for an unknown workflow. All reads come from one database snapshot."""
    s = orch.store
    with s.snapshot():
        wf = s.workflow(wf_id)
        records = {"steps": s.get_steps(wf_id), "attempts": s.get_attempts(wf_id), "events": s.get_events(wf_id),
                   "iterations": s.get_iterations(wf_id), "reviews": s.get_reviews(wf_id),
                   "calls": s.get_llm_calls(wf_id), "tools": s.get_tool_calls(wf_id), "tests": s.get_test_runs(wf_id),
                   "approvals": s.get_approvals(wf_id), "ledger": _open_calls(orch, wf_id)}
        evidence = s.get_evidence(wf_id)
    clean = Sanitizer(orch.settings.data_dir)
    spans = _spans(wf, records)
    run = {**_head(wf), "format": RUN_FORMAT, "body": wf["issue_body"], "agents": _agents(wf, records),
           "spans": spans, "messages": _messages(records), "events": _events(records["events"]),
           "iterations": [_iteration(i) for i in records["iterations"]],
           "reviews": [_review(r) for r in records["reviews"]],
           "approvals": [{k: a.get(k) for k in ("decision", "actor", "comment", "ts")} for a in records["approvals"]],
           "cursor": records["events"][-1]["id"] if records["events"] else 0}
    out = clean(run)
    out["diffs"] = [{"iteration": (e["data"] or {}).get("iteration"), "title": clean.text(e["title"]),
                     "content": clean.text(e["content"], code=True)[:DIFF_LIMIT],
                     "truncated": len(e["content"]) > DIFF_LIMIT, "at": e["created_at"]}
                    for e in evidence if e["kind"] in ("patch", "diff")]
    out["decision"] = _decision(orch, wf, evidence)
    return out


def _open_calls(orch: Orchestrator, wf_id: int) -> list[dict]:
    with orch.store._conn() as c:
        rows = c.execute("SELECT call_id, step, role, note, status, created_at, dispatched_at, reserved_input_tokens,"
                         " reserved_output_tokens FROM ledger WHERE workflow_id = ? AND status IN"
                         " ('reserved', 'dispatched') ORDER BY created_at", (wf_id,)).fetchall()
    return [{**dict(r), "model": (r["note"] or "").removeprefix("model ") or None} for r in rows]


def _decision(orch: Orchestrator, wf: dict, evidence: list[dict]) -> dict[str, Any] | None:
    view = review_view(wf, evidence, orch.settings.data_dir)
    if view is None:
        return None
    record = wf["data"]["artifact"]
    return {"artifact_sha256": record["sha256"], "commit": record.get("candidate_commit"),
            "gate_status": record.get("gate_status"), "kind": record.get("kind"), **view}


def _agent_of(step: str | None, role: str | None) -> str:
    if step == "review" and role and role not in ("review", "review-panel"):
        return f"reviewer:{role}"
    return STEP_AGENT.get(step or "", ("controller", "", ""))[0]


def _agents(wf: dict, r: dict[str, list[dict]]) -> list[dict[str, Any]]:
    policy = wf["options"].get("policy") or {}
    coder = policy.get("coder") or {}
    agents = [_agent("controller", "Controller", "control", None, "deterministic")]
    for step in r["steps"]:
        ident, name, kind = STEP_AGENT.get(step["name"], (step["name"], step["name"], "tool"))
        execution = coder.get("execution") if step["name"] == "coding" else (
            "person" if kind == "human" else "deterministic")
        agents.append(_agent(ident, name, kind, "controller", execution, status=step["status"],
                             model=_last_model(r["calls"], ident) or (coder.get("model") if ident == "coder" else None)))
    if any(a["id"] == "panel" for a in agents):
        agents += [_reviewer(p, r) for p in policy.get("reviewers") or []]
    sessions = {(_agent_of(s["step"], None), s["iteration"]): s for s in r["attempts"] if s.get("iteration")}
    for (parent, n), attempt in sorted(sessions.items(), key=lambda i: i[1]["started_at"]):
        if parent in ("coder", "tests"):  # one session per iteration, created when the iteration reaches the agent
            kind = "session" if parent == "coder" else "test"
            agents.append(_agent(f"{parent}#{n}", f"{'Session' if parent == 'coder' else 'Checks'} {n}", kind, parent,
                                 next(a["execution"] for a in agents if a["id"] == parent), status=attempt["status"],
                                 iteration=n, since=attempt["started_at"]))
    return agents


def _agent(ident: str, name: str, kind: str, parent: str | None, execution: str | None, *, status: str | None = None,
           model: str | None = None, iteration: int | None = None, since: float | None = None) -> dict[str, Any]:
    return {"id": ident, "name": name, "kind": kind, "parent": parent, "execution": execution, "status": status,
            "model": model, "iteration": iteration, "since": since}


def _reviewer(policy: dict, r: dict[str, list[dict]]) -> dict[str, Any]:
    name = str(policy.get("adapter"))
    done = [v for v in r["reviews"] if v["reviewer"] == name]
    label = {"reviewer-a": "Reviewer A", "reviewer-b": "Reviewer B", "ollama-a": "Reviewer A", "ollama-b": "Reviewer B"
             }.get(name, name.replace("-", " ").capitalize())
    return _agent(f"reviewer:{name}", label, "reviewer", "panel", policy.get("execution"),
                  status=done[-1]["verdict"] if done else None,
                  model=done[-1]["model"] if done else policy.get("model"))


def _last_model(calls: list[dict], agent: str) -> str | None:
    used = [c for c in calls if _agent_of(c["step"], c["role"]) == agent]
    return (used[-1]["served_model"] or used[-1]["model"]) if used else None


def _span(ident: str, agent: str, kind: str, label: str, start: float, end: float | None, status: str,
          iteration: int | None = None, **detail: Any) -> dict[str, Any]:
    return {"id": ident, "agent": agent, "kind": kind, "label": label, "start": start, "end": end, "status": status,
            "iteration": iteration, "detail": detail}


def _spans(wf: dict, r: dict[str, list[dict]]) -> list[dict[str, Any]]:
    running = {a["step"]: a.get("iteration") for a in r["attempts"] if a["finished_at"] is None}
    out = [_span(f"attempt-{a['id']}", _agent_of(a["step"], None), "step", a["step"], a["started_at"],
                 a["finished_at"], a["status"], a.get("iteration"), attempt=a["n"], error=_short(a["error"]))
           for a in r["attempts"]]
    out += [_call_span(c) for c in r["calls"]]
    out += [_span(f"open-{c['call_id']}", _agent_of(c["step"], c["role"]), "call", c["model"] or "model call",
                  c["dispatched_at"] or c["created_at"], None, ACTIVE_CALL[c["status"]], running.get(c["step"]), model=c["model"],
                  reserved_input_tokens=c["reserved_input_tokens"], reserved_output_tokens=c["reserved_output_tokens"])
            for c in r["ledger"]]
    out += [_span(f"tool-{t['id']}", _agent_of(t["step"], t["role"]), "tool", t["tool"],
                  t["created_at"] - (t["seconds"] or 0), t["created_at"], "ok" if t["ok"] else "failed",
                  t["iteration"], result=_short(t["result"]), path=_short((t["args"] or {}).get("path")))
            for t in r["tools"]]
    out += [_span(f"test-{t['id']}", _agent_of(t["step"], None), "test", t["purpose"],
                  t["created_at"] - t["seconds"], t["created_at"],
                  "timed out" if t["timed_out"] else "passed" if t["exit_code"] == 0 else "failed", t["iteration"],
                  command=_short(t["command"]), exit_code=t["exit_code"], passed=t["passed"], failed=t["failed"],
                  errors=t["errors"], summary=_short(t["summary"]), output=_short(t["output_tail"], tail=True),
                  backend=t.get("backend")) for t in r["tests"]]
    out += [_span(f"review-{v['id']}", f"reviewer:{v['reviewer']}", "review", v["reviewer"],
                  v["created_at"] - (v["seconds"] or 0), v["created_at"], v["verdict"], v["iteration"],
                  model=v["model"], findings=len(v["findings"]), error=_short(v["error"])) for v in r["reviews"]]
    approval = next((s for s in r["steps"] if s["name"] == "approval"), None)
    decided = r["approvals"][-1]["ts"] if r["approvals"] else None
    if approval and approval["started_at"] and decided and approval["started_at"] <= decided:
        out.append(_span("approval", "human", "wait", "waiting for a person", approval["started_at"], decided, "decided"))
    waiting = next((s for s in r["steps"] if s["name"] == "approval" and s["status"] == STEP.WAITING), None)
    if waiting is not None and wf["state"] == WF.AWAITING_APPROVAL:
        out.append(_span("approval", "human", "wait", "waiting for a person", waiting["started_at"]
                         or wf["updated_at"], None, "waiting"))
    return sorted(out, key=lambda s: (s["start"], s["id"]))


def _sent_seconds(c: dict, details: dict) -> float | None:
    """From the start of the call until its request left. Records from before `sent_at` existed say it only through
    the duration of an answered request, and only a managed call spends notable time on something else."""
    if details.get("sent_at") is not None:
        return max(details["sent_at"] - c["started_at"], 0.0)
    if "lifecycle" in details and "sent_at" not in details and c["finished_at"] and c["runtime_seconds"] is not None:
        return max(c["finished_at"] - c["runtime_seconds"] - c["started_at"], 0.0)
    return None


def _call_span(c: dict) -> dict[str, Any]:
    details = c["model_details"] if isinstance(c["model_details"], dict) else {}
    context, device, route = (details.get(k) or {} for k in ("context", "device", "route"))
    speed = c["output_tokens"] / c["eval_seconds"] if c["output_tokens"] and c["eval_seconds"] else None
    return _span(f"call-{c['id']}", _agent_of(c["step"], c["role"]), "call", c["purpose"] or c["model"],
                 c["started_at"], c["finished_at"], c["status"], c["iteration"], model=c["model"],
                 served_model=c["served_model"], provider=c["provider"], execution=c["execution"],
                 input_tokens=c["input_tokens"], output_tokens=c["output_tokens"], tokens_per_second=speed,
                 context_limit=context.get("limit"), queue_seconds=device.get("waited_seconds"),
                 sent_seconds=_sent_seconds(c, details), managed="lifecycle" in details,
                 unsent="sent_at" in details and details["sent_at"] is None,
                 load_seconds=c["load_seconds"], generation_seconds=c["eval_seconds"],
                 first_token_seconds=None,  # workflow calls are not streamed, so nobody observed it
                 error=_short(c["error"]), route={k: route.get(k) for k in (
                     "target", "profile", "complexity", "reasons", "replaces", "failure")} if route else None)


def _messages(r: dict[str, list[dict]]) -> list[dict[str, Any]]:
    """Hand-overs the controller really made, at the recorded time each receiver started."""
    out: list[dict[str, Any]] = []

    def add(ident: str, source: str, to: str, at: float, kind: str, label: str) -> None:
        out.append({"id": ident, "from": source, "to": to, "at": at, "kind": kind, "label": label})

    reviewers = sorted({v["reviewer"] for v in r["reviews"]})
    for a in r["attempts"]:
        ident, agent, n = f"m{a['id']}", _agent_of(a["step"], None), a.get("iteration")
        if a["step"] == "testing":
            add(ident, "coder", agent, a["started_at"], "patch", f"candidate {n}")
        elif a["step"] == "review":
            for name in reviewers or []:
                add(f"{ident}:{name}", "tests", f"reviewer:{name}", a["started_at"], "review", f"evidence for {n}")
        elif a["step"] == "feedback":
            for v in r["reviews"]:
                if v["iteration"] == n:
                    add(f"{ident}:{v['id']}", f"reviewer:{v['reviewer']}", agent, max(v["created_at"], a["started_at"]),
                        "verdict", v["verdict"])
        elif a["step"] == "coding" and (n or 0) > 1:
            add(ident, "aggregator", agent, a["started_at"], "feedback", f"feedback from iteration {(n or 0) - 1}")
        elif a["step"] == "quality_gate":
            add(ident, "aggregator", agent, a["started_at"], "result", "no blocking findings")
        else:
            add(ident, "controller", agent, a["started_at"], "task", a["step"])
    approval = next((s for s in r["steps"] if s["name"] == "approval" and s["started_at"]), None)
    if approval:
        add("m-approval", _agent_of(r["attempts"][-1]["step"], None) if r["attempts"] else "controller", "human", approval["started_at"], "result", "frozen artifact")
    return sorted(out, key=lambda m: (m["at"], m["id"]))


def _events(events: list[dict]) -> list[dict[str, Any]]:
    return [event_view(e) for e in events]


def event_view(e: dict) -> dict[str, Any]:
    route = e["data"] if e["actor"] == "router" and isinstance(e.get("data"), dict) else None
    return {"id": e["id"], "workflow_id": e["workflow_id"], "at": e["ts"], "level": e["level"], "step": e["step"],
            "actor": e["actor"], "message": _short(e["message"]), "route": route}


def _iteration(i: dict) -> dict[str, Any]:
    tests, feedback = i["tests"] or {}, i["feedback"] or {}
    return {"n": i["n"], "status": i["status"], "commit": i["commit"], "decision": i["decision"],
            "reason": _short(i["decision_reason"]), "blocking": i["blocking_count"],
            "started_at": i["started_at"], "finished_at": i["finished_at"],
            "summary": _short((i["patch"] or {}).get("mutation")),
            "checks": [{"name": name, "ok": tests.get(key), "note": _short(tests.get(note))} for name, key, note in (
                ("Reproduction test", "repro_passed", "repro_summary"), ("Full suite", "suite_passed", "suite_summary"),
                ("Checks from feedback", "probes_passed", ""), ) if tests],
            "feedback": [{"title": _short(f.get("title")), "severity": f.get("severity"),
                          "file": (f.get("location") or {}).get("file"), "sources": f.get("sources"),
                          "probe": _short((f.get("probes") or [None])[0])} for f in feedback.get("items") or []]}


def _review(v: dict) -> dict[str, Any]:
    return {"id": v["id"], "at": v["created_at"], "iteration": v["iteration"], "agent": f"reviewer:{v['reviewer']}", "verdict": v["verdict"],
            "summary": _short(v["summary"]), "model": v["model"], "simulated": v["simulated"],
            "findings": [{k: _short(f.get(k)) if isinstance(f.get(k), str) else f.get(k)
                          for k in ("severity", "title", "detail", "file", "line")} for f in v["findings"]]}


def _short(value: Any, *, tail: bool = False) -> Any:
    if not isinstance(value, str) or len(value) <= TEXT_LIMIT:
        return value
    return "…" + value[-TEXT_LIMIT:] if tail else value[:TEXT_LIMIT] + "…"
