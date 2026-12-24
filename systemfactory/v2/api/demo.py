"""The demonstration: one fixed, invented workflow in the `Run` shape. No model, container or repository is involved.

Every value here is synthetic, including the hardware readings. The origin is `demo` and the mode `demonstration`,
and the dashboard labels every view that shows it. It is only ever returned by the demo endpoint: no live view falls
back to it."""
from __future__ import annotations

import math
from typing import Any

from .runs import RUN_FORMAT, _agent, _span

LENGTH = 74.0
TITLE = "Bulk discount is wrong at the 50-unit boundary"
BODY = ("Orders of 10 or more units get 5% off and orders of 50 or more get 10% off, but an order of exactly 10 units "
        "gets no discount.\n\n```python\n>>> bulk_discount_percent(10)\n5.0\n```")
CODER, REVIEW_A, REVIEW_B = "demo-coder", "demo-reviewer-a", "demo-reviewer-b"
A, B = "reviewer:reviewer-a", "reviewer:reviewer-b"
PATCH_1 = """--- a/shopcart/cart.py
+++ b/shopcart/cart.py
@@ -54,9 +54,9 @@ def bulk_discount_percent(quantity: int) -> float:
     if quantity < 1:
         raise ValueError("quantity must be positive")
     if quantity > 50:
         return 10.0
-    if quantity > 10:
+    if quantity >= 10:
         return 5.0
     return 0.0
"""
PATCH_2 = PATCH_1.replace("-    if quantity > 10:", "-    if quantity > 10:").replace(
    "     if quantity > 50:\n", "-    if quantity > 50:\n+    if quantity >= 50:\n")
PROBE = ">>> bulk_discount_percent(50)\n10.0"

STEPS = (  # agent, step, start, end, iteration
    ("triage", "triage", 1.0, 2.0, None), ("requirements", "requirements", 2.0, 3.4, None),
    ("planner", "plan", 3.4, 5.0, None), ("workspace", "workspace", 5.0, 6.4, None),
    ("reproduce", "reproduce", 6.4, 10.0, None), ("coder", "coding", 10.0, 24.0, 1), ("tests", "testing", 24.0, 29.0, 1),
    ("panel", "review", 29.0, 41.0, 1), ("aggregator", "feedback", 41.0, 44.0, 1), ("coder", "coding", 44.0, 54.0, 2),
    ("tests", "testing", 54.0, 58.5, 2), ("panel", "review", 58.5, 66.5, 2), ("aggregator", "feedback", 66.5, 68.0, 2),
    ("gate", "quality_gate", 68.0, 71.0, None))
CALLS = (  # agent, model, label, start, end, iteration, input, output, tokens/s, waited, load seconds
    ("coder", CODER, "coder turn 1", 10.4, 16.0, 1, 3120, 96, 58.0, 0.0, 3.2),
    ("coder", CODER, "coder turn 2", 16.6, 23.0, 1, 4480, 312, 61.0, 0.0, 0.0),
    (A, REVIEW_A, "Reviewer A review", 29.2, 35.0, 1, 6210, 280, 72.0, 0.0, 1.4),
    (B, REVIEW_B, "Reviewer B review", 29.2, 40.4, 1, 6210, 230, 66.0, 5.8, 1.6),  # waits: one generation at a time
    ("coder", CODER, "coder turn 1", 44.4, 53.0, 2, 5230, 330, 60.0, 0.0, 2.4),
    (A, REVIEW_A, "Reviewer A review", 58.8, 62.2, 2, 6390, 130, 71.0, 0.0, 1.2),
    (B, REVIEW_B, "Reviewer B review", 58.8, 66.2, 2, 6390, 160, 67.0, 3.4, 1.2))
TESTS = (  # agent, purpose, start, end, iteration, passed, failed
    ("reproduce", "baseline suite", 6.8, 8.2, None, 17, 0), ("reproduce", "reproduction test", 8.4, 9.6, None, 0, 1),
    ("tests", "reproduction test", 24.4, 25.8, 1, 1, 0), ("tests", "full suite", 26.0, 28.6, 1, 18, 0),
    ("aggregator", "check proposed by Reviewer A", 41.4, 42.8, 1, 0, 1),
    ("tests", "reproduction test", 54.3, 55.3, 2, 1, 0), ("tests", "full suite", 55.5, 57.2, 2, 18, 0),
    ("tests", "check from feedback", 57.3, 58.2, 2, 1, 0), ("gate", "full suite on the final commit", 68.4, 70.6, None, 18, 0))
TOOLS = (("coder", "read_file", 16.1, 16.4, 1, "shopcart/cart.py", "2,140 characters"),
         ("coder", "submit", 23.1, 23.8, 1, "shopcart/cart.py", "1 edit applied; reproduction test passes"),
         ("coder", "submit", 53.1, 53.8, 2, "shopcart/cart.py", "1 edit applied; reproduction test passes"))
MESSAGES = (  # source, target, at, kind, label
    ("controller", "triage", 1.0, "task", "issue"), ("controller", "requirements", 2.0, "task", "issue"),
    ("controller", "planner", 3.4, "task", "requirements"), ("controller", "workspace", 5.0, "task", "plan"),
    ("controller", "reproduce", 6.4, "task", "example"), ("controller", "coder", 10.0, "task", "reproduced defect"),
    ("coder", "tests", 24.0, "patch", "candidate 1"), ("tests", A, 29.0, "review", "evidence for 1"),
    ("tests", B, 29.0, "review", "evidence for 1"), (B, "aggregator", 41.0, "verdict", "approve"),
    (A, "aggregator", 41.0, "verdict", "request_changes"), ("aggregator", "coder", 44.0, "feedback", "feedback from iteration 1"),
    ("coder", "tests", 54.0, "patch", "candidate 2"), ("tests", A, 58.5, "review", "evidence for 2"),
    ("tests", B, 58.5, "review", "evidence for 2"), (A, "aggregator", 66.5, "verdict", "approve"),
    (B, "aggregator", 66.6, "verdict", "approve"), ("aggregator", "gate", 68.0, "result", "no blocking findings"),
    ("gate", "human", 71.2, "result", "frozen artifact"))
EVENTS = (  # at, step, actor, level, message
    (0.0, None, "intake", "info", "Demonstration task submitted"),
    (2.0, "triage", "triage", "info", "Classified as bug (severity medium)"),
    (9.6, "reproduce", "qa", "info", "Reproduced: bulk_discount_percent(10) returned 0.0, expected 5.0"),
    (10.0, "coding", "router", "info", f"Model route for coding: starts with {CODER}"),
    (23.8, "coding", "coding", "info", "Iteration 1: patch committed"),
    (28.6, "testing", "qa", "info", "Iteration 1: reproduction test and suite pass"),
    (40.4, "review", "review-panel", "info", "Iteration 1: Reviewer A requests changes, Reviewer B approves"),
    (42.8, "feedback", "aggregator", "warning", "Check failed: bulk_discount_percent(50) returned 5.0, documented 10.0"),
    (44.0, "feedback", "orchestrator", "info", "Revision requested: iteration 1 -> 2; 1 feedback item"),
    (53.8, "coding", "coding", "info", "Iteration 2: patch committed"),
    (58.2, "testing", "qa", "info", "Iteration 2: all checks pass, including the one from feedback"),
    (66.4, "review", "review-panel", "info", "Iteration 2: both reviewers approve"),
    (71.0, "quality_gate", "quality-gate", "info", "Quality gate passed"),
    (71.2, "approval", "orchestrator", "info", "Waiting for a human decision"))
FINDING = {"severity": "blocking", "title": "The 50-unit tier still excludes exactly 50 units",
           "detail": "The documentation promises 10% off from 50 units. The patch only corrects the 10-unit tier.",
           "file": "shopcart/cart.py", "line": 56, "id": "1.0", "check_id": "demo-check", "evidence": None,
           "suggestion": "Compare the 50-unit tier with >= as well."}
CHECK = {"check_id": "demo-check", "call": "bulk_discount_percent(50)", "expected": "10.0", "image": None,
         "requirement_ref": None, "commit": None, "timed_out": False, "backend": "demonstration", "ran": True}


FACTS: dict[str, dict[str, Any]] = {  # invented models: one with experts, one narrow and deep, one wide and shallow
    CODER: {"architecture": "invented-moe", "parameters": "21B", "layers": 28, "embedding": 2560, "heads": 20,
            "kv_heads": 5, "experts": 64, "experts_used": 6, "quantization": "4-bit"},
    REVIEW_A: {"architecture": "invented-dense", "parameters": "9B", "layers": 56, "embedding": 3072, "heads": 32,
               "kv_heads": 4, "quantization": "8-bit"},
    REVIEW_B: {"architecture": "invented-dense", "parameters": "12B", "layers": 18, "embedding": 4608, "heads": 12,
               "kv_heads": 12, "quantization": "6-bit"}}
SOURCE = "demonstration"


def demo_run() -> dict[str, Any]:
    return {"format": RUN_FORMAT, "id": 0, "origin": "demo", "mode": "demonstration", "title": TITLE, "body": BODY,
            "source": "demonstration", "project": "shopcart (invented)", "kind": "bug", "state": "awaiting_approval",
            "step": "approval", "execution": "none", "profile": "balanced", "labels": ["synthetic"], "actions": [],
            "created_at": 0.0, "started_at": 0.4, "finished_at": 71.2, "updated_at": 71.2, "length": LENGTH,
            "error": None, "budget": {"max_iterations": 4, "max_llm_tokens": 600_000, "max_wall_seconds": 900},
            "usage": {"llm_tokens": sum(c[6] + c[7] for c in CALLS), "test_runs": len(TESTS), "cost_usd": 0.0}, "cost": None,
            "agents": _agents(), "spans": _spans(), "cursor": len(EVENTS), "approvals": [],
            "messages": [{"id": f"d{i}", "from": m[0], "to": m[1], "at": m[2], "kind": m[3], "label": m[4]}
                         for i, m in enumerate(MESSAGES)],
            "events": [{"id": i + 1, "workflow_id": 0, "at": e[0], "step": e[1], "actor": e[2], "level": e[3],
                        "message": e[4], "route": None} for i, e in enumerate(EVENTS)],
            "iterations": _iterations(), "reviews": _reviews(),
            "receipts": [{**CHECK, "at": 42.8, "step": "feedback", "iteration": 1, "source": "reviewer-a", "review_id": 1,
                          "state": "confirmed", "reason": None, "exit_code": 1, "output": "Expected:\n    10.0\nGot:\n    5.0"},
                         {**CHECK, "at": 58.2, "step": "testing", "iteration": 2, "source": "testing", "review_id": None,
                          "state": "passed", "reason": None, "exit_code": 0, "output": "ok"}],
            "diffs": [{"iteration": 1, "at": 23.8, "title": "Iteration 1 patch", "content": PATCH_1, "truncated": False},
                      {"iteration": 2, "at": 53.8, "title": "Iteration 2 patch", "content": PATCH_2, "truncated": False}],
            "decision": {"artifact_sha256": None, "commit": None, "gate_status": "SUCCESS", "kind": "bug",
                         "content": PATCH_2, "withheld_lines": 0, "gate": None, "problems": []},
            "models": _lifecycle(), "progress": _progress(),
            "facts": [{"provider": SOURCE, "model": m, "facts": {k: {"value": v, "source": SOURCE} for k, v in f.items()}}
                      for m, f in FACTS.items()],
            "telemetry": [_reading(t / 2) for t in range(int(LENGTH * 2) + 1)]}


def _lifecycle() -> list[dict[str, Any]]:
    """One model in memory at a time: the invented server frees the last one, then loads the next."""
    out: list[dict[str, Any]] = []
    held: str | None = None

    def add(at: float, model: str, state: str) -> None:
        out.append({"seq": len(out) + 1, "at": round(at, 2), "provider": SOURCE, "model": model, "state": state,
                    "source": SOURCE, "percent": None, "detail": None})

    for c in CALLS:
        model, begins, loading = c[1], c[3] + c[9], c[10]
        if model == held:
            continue
        if held:
            add(begins, held, "unloading")
            add(begins + loading * 0.3, held, "unloaded")
        add(begins + loading * 0.35, model, "loading")
        add(begins + loading, model, "loaded")
        held = model
    return out


def _progress() -> list[dict[str, Any]]:
    """Counters such as a server could report, at the uneven times at which a poll might see them."""
    out: list[dict[str, Any]] = []
    for c in CALLS:
        first = c[3] + c[9] + c[10]
        read = c[4] - c[7] / c[8]  # what the stated speed leaves is the reading of the prompt
        at, step = first, 0
        while at < c[4]:
            reading = at < read
            made = 0 if reading else min(int(c[7] * (at - read) / (c[4] - read)), c[7])
            done = int(c[6] * min((at - first) / (read - first), 1))
            out.append({"at": round(at, 2), "provider": SOURCE, "model": c[1], "agent": c[0], "source": SOURCE,
                        "stage": "reading" if reading else "generating", "prompt_tokens": c[6], "prompt_done": done,
                        "generated": made, "tokens_per_second": None if reading else c[8],
                        "context_used": done + made, "context_limit": 65536})
            step += 1
            at += (0.11, 0.24, 0.16, 0.38, 0.13)[step % 5]
    return out


def _agents() -> list[dict[str, Any]]:
    plain = "demonstration"
    names = (("triage", "Triage", "planner"), ("requirements", "Requirements", "planner"), ("planner", "Planner", "planner"),
             ("workspace", "Workspace", "tool"), ("reproduce", "Reproduction", "test"), ("coder", "Coder", "coder"),
             ("tests", "Test runner", "test"), ("panel", "Review panel", "control"),
             ("aggregator", "Aggregator", "control"), ("gate", "Quality gate", "control"),
             ("human", "Human approval", "human"))
    return [_agent("controller", "Controller", "control", None, plain),
            *(_agent(i, n, k, "controller", plain, model=CODER if i == "coder" else None) for i, n, k in names),
            _agent(A, "Reviewer A", "reviewer", "panel", plain, model=REVIEW_A),
            _agent(B, "Reviewer B", "reviewer", "panel", plain, model=REVIEW_B),
            *(_agent(f"{agent}#{n}", f"{'Session' if agent == 'coder' else 'Checks'} {n}",
                     "session" if agent == "coder" else "test", agent, plain, iteration=n, since=start)
              for agent, _, start, _, n in STEPS if n and agent in ("coder", "tests"))]


def _spans() -> list[dict[str, Any]]:
    out = [_span(f"step-{i}", agent, "step", step, start, end, "succeeded", n, attempt=1, error=None)
           for i, (agent, step, start, end, n) in enumerate(STEPS)]
    out += [_span(f"call-{i}", c[0], "call", c[2], c[3], c[4], "ok", c[5], model=c[1], served_model=c[1],
                  provider="demonstration", execution="demonstration", input_tokens=c[6], output_tokens=c[7],
                  tokens_per_second=c[8], context_limit=65536, queue_seconds=c[9], load_seconds=c[10],
                  generation_seconds=round(c[7] / c[8], 2), first_token_seconds=None, error=None, route=None)
            for i, c in enumerate(CALLS)]
    out += [_span(f"test-{i}", t[0], "test", t[1], t[2], t[3], "failed" if t[6] else "passed", t[4],
                  command="python -m pytest -q", exit_code=1 if t[6] else 0, passed=t[5], failed=t[6], errors=0,
                  summary=f"{t[5]} passed" + (f", {t[6]} failed" if t[6] else ""), output=None, backend="demonstration")
            for i, t in enumerate(TESTS)]
    out += [_span(f"tool-{i}", t[0], "tool", t[1], t[2], t[3], "ok", t[4], path=t[5], result=t[6])
            for i, t in enumerate(TOOLS)]
    out += [_span(f"review-{r['id']}", r["agent"], "review", r["agent"], r["at"] - 0.2, r["at"], r["verdict"],
                  r["iteration"], model=r["model"], findings=len(r["findings"]), error=None) for r in _reviews()]
    out.append(_span("approval", "human", "wait", "waiting for a person", 71.2, None, "waiting"))
    return sorted(out, key=lambda s: (s["start"], s["id"]))


def _iterations() -> list[dict[str, Any]]:
    def one(n: int, start: float, end: float, decision: str, reason: str, blocking: int, summary: str,
            checks: list[tuple[str, bool, str]], feedback: list[dict]) -> dict[str, Any]:
        return {"n": n, "status": "revise" if blocking else "passed", "commit": None, "decision": decision,
                "reason": reason, "blocking": blocking, "started_at": start, "finished_at": end, "summary": summary,
                "checks": [{"name": c[0], "ok": c[1], "note": c[2]} for c in checks], "feedback": feedback}
    return [one(1, 10.0, 44.0, "revise", "1 blocking finding, confirmed by running its check", 1,
                "10-unit boundary corrected", [("Reproduction test", True, "1 passed"), ("Full suite", True, "18 passed")],
                [{"title": FINDING["title"], "severity": "blocking", "file": FINDING["file"], "sources": ["reviewer-a"],
                  "id": "F1", "line": FINDING["line"], "states": ["confirmed"], "check_ids": ["demo-check"], "probe": PROBE}]),
            one(2, 44.0, 68.0, "pass", "No blocking findings and all checks pass", 0, "50-unit boundary corrected as well",
                [("Reproduction test", True, "1 passed"), ("Full suite", True, "18 passed"),
                 ("Checks from feedback", True, "1 passed")], [])]


def _reviews() -> list[dict[str, Any]]:
    rows: tuple[tuple[Any, ...], ...] = (
            (1, A, REVIEW_A, 1, 35.0, "request_changes", "The documented 50-unit tier is still wrong.", [FINDING]),
            (2, B, REVIEW_B, 1, 40.4, "approve", "The reported case is fixed.", []),
            (3, A, REVIEW_A, 2, 62.2, "approve", "Both documented tiers now include their boundary.", []),
            (4, B, REVIEW_B, 2, 66.2, "approve", "The change is minimal and matches the documentation.", []))
    return [{"id": i, "agent": a, "model": m, "iteration": n, "at": at, "verdict": v, "summary": s, "findings": f,
             "simulated": True} for i, a, m, n, at, v, s, f in rows]


def _reading(t: float) -> dict[str, Any]:
    """An invented reading that follows the invented calls."""
    active = [c for c in CALLS if c[3] + c[9] <= t < c[4]]
    loading = any(t < c[3] + c[9] + c[10] for c in active)
    wave = math.sin(t * 2.1) * 3 + math.sin(t * 0.7) * 2
    use = 34 + wave if loading else 91 + wave if active else 6 + abs(wave)
    vram = 2100 + (sum(5200 for _ in active) if not loading else 3600) + (0 if active else 1500 if t > 12 else 0)
    testing = any(x[2] <= t < x[3] for x in TESTS)
    return {"at": t, "source": "demonstration", "cpu_percent": round((46 if testing else 14) + wave, 1),
            "ram_total_mib": 32768, "ram_available_mib": round(17800 - (1500 if active else 0) + wave * 20),
            "gpus": [{"index": 0, "name": "Demonstration GPU", "utilization_percent": round(use, 1),
                      "vram_total_mib": 16384, "vram_used_mib": round(vram), "vram_free_mib": round(16384 - vram),
                      "temperature_c": round(44 + use * 0.24, 1), "power_watts": round(38 + use * 2.6, 1),
                      "power_limit_watts": 360}]}
