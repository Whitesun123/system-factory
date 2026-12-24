"""What a run says, and what may be concluded from two of them.

Every rate has its denominator beside it. Figures that nobody recorded are None, never zero. Two runs are compared on the
trials that both completed for the same frozen case, and a comparison never recommends a promotion: it can only name
reasons against one, or leave the decision to a person."""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .runs import RunError, Stored
from .suite import SuiteError, load

VARIABLES = ("profile", "targets", "providers", "limits", "sampling", "prompts", "code", "sandbox", "tools")
MIN_CASES = 20  # below this a difference of one case is a matter of chance
Row = dict[str, Any]


def summarize(run: Stored) -> dict[str, Any]:
    m, rows = run.manifest, _rows(run)
    return {"run_id": run.id, "kind": m["kind"], "label": m["label"], "execution": m["execution"], "source": m.get("source"), "simulated": m["simulated"],
            "created_at": m["created_at"], "finished_at": (run.finished or {}).get("finished_at"),
            "wall_seconds": (run.finished or {}).get("wall_seconds"), "suite": _suite(m["suite"]),
            "repetitions": m["repetitions"], "order": m["order"], "identity": _shown(m["identity"]), "problems": run.problems,
            "subjects": [_subject(s, s in m["simulated"], [p for p in m["planned"] if p["subject"] == s], [r for r in rows if r["subject"] == s])
                         for s in m["subjects"]],
            "false_approvals": [_shown_row(r) for r in rows if _false_approval(r)],
            "memory": {k: (run.finished or {}).get(k) for k in ("peak_vram_mib", "peak_ram_mib", "memory_source")},
            "rescored": {"compared": run.finished["compared"], "changed": run.finished["changed"]}
            if run.finished and "compared" in run.finished else None}


def _suite(suite: Mapping[str, Any]) -> dict[str, Any]:
    return {**{k: suite[k] for k in ("name", "version", "sha256", "size", "held_out")}, "cases": len(suite["cases"])}


def _shown(identity: Mapping[str, Any]) -> dict[str, Any]:
    """Without the list of modified files, which can name private work."""
    source = identity.get("source") or {}
    return {**identity, "source": {k: source.get(k) for k in ("system_factory_version", "source_revision", "source_dirty")}}


def _rows(run: Stored) -> list[Row]:
    """The results with their labels. A run made with other cases or labels cannot be read against the present ones."""
    try:
        suite = load(run.manifest["suite"]["name"])
    except SuiteError as e:
        raise RunError(str(e)) from e
    if run.manifest["suite"]["sha256"] != suite.sha256:
        raise RunError(f"run {run.id} used suite {run.manifest['suite']['name']} {run.manifest['suite']['version']}, "
                       f"which is not the present one ({suite.version})")
    labels = {c.id: c for c in suite.cases}
    out = []
    for r in run.results:
        t, case = r["trial"], labels.get(r["trial"]["case_id"])
        if case is None or case.sha256 != t["case_sha256"]:
            raise RunError(f"run {run.id} is damaged: a result names a case that is not in its suite")
        receipt = run.receipt(r["evidence_ref"]) if r["status"] != "skipped" else {}
        calls = (receipt.get("answer") or receipt).get("calls") or []
        inspected = (receipt.get("decision") or {}).get("inspected") if r["status"] == "completed" else None
        # a workflow is wrong when it offers a change that breaks the rule; a review when it approves a labelled defect
        defect = case.expected_blocking if case.expected_blocking is not None else r["oracle_passed"] is False
        out.append({"case": case.id, "case_sha256": t["case_sha256"], "category": case.category, "subject": t["subject"],
                    "repetition": t["repetition"], "defect": defect, "workflow": case.expected_blocking is None,
                    "status": r["status"], "reason": r["reason"], "raw": r["raw"], "verified": r["verified"],
                    "oracle_passed": r["oracle_passed"], "elapsed": r["elapsed_seconds"], "usage": r["usage"],
                    "served": sorted({f"{c.get('model')} {c.get('model_digest')}" for c in calls}), "queue": _sum(calls, "queue_seconds"), "inspected": inspected})
    return out


def _false_approval(r: Row, key: str = "verified") -> bool:
    return r["status"] == "completed" and r["defect"] and r[key] == "approve"


def _shown_row(r: Row) -> Row:
    return {k: r[k] for k in ("case", "category", "subject", "repetition", "raw", "verified", "oracle_passed")}


def _subject(name: str, simulated: bool, planned: Sequence[Row], rows: Sequence[Row]) -> dict[str, Any]:
    done = [r for r in rows if r["status"] == "completed"]
    attempted = [r for r in rows if r["status"] != "skipped"]
    answered = [r for r in attempted if r["usage"]["rate_version"] is not None or r["elapsed"] is not None]
    judged = [r for r in attempted if r["oracle_passed"] is not None]
    return {"subject": name, "simulated": simulated,
            "counts": {"planned": len(planned), "attempted": len(attempted), "completed": len(done),
                       "failed": sum(r["status"] == "error" for r in rows), "skipped": sum(r["status"] == "skipped" for r in rows),
                       "not_attempted": len(planned) - len(rows), "escalated": sum(r["verified"] == "escalate" for r in done)},
            "raw": _decisions(done, "raw") if any(r["raw"] for r in done) else None,
            "verified": _workflows(attempted) if any(p["workflow"] for p in attempted) else _decisions(done, "verified"),
            "inspection": _rate(sum(bool(r["inspected"]) for r in done), len(done)) if any(r["inspected"] is not None for r in done) else None,
            "oracle": _rate(sum(r["oracle_passed"] is True for r in judged), len(judged)),
            "latency": {"queue": _spread(r["queue"] for r in answered), "total": _spread(r["elapsed"] for r in answered),
                        "load": _spread(r["usage"]["load_seconds"] for r in answered)},
            "decode_tokens_per_second": _throughput(answered),
            "tokens": {"input": _total(answered, "input_tokens"), "output": _total(answered, "output_tokens"),
                       "unreported": sum(r["usage"]["output_tokens"] is None for r in answered)},
            "cost": {"microusd": _total(answered, "cost_microusd"),
                     "rates": sorted({r["usage"]["rate_version"] for r in answered if r["usage"]["rate_version"]}),
                     "unreported": sum(r["usage"]["cost_microusd"] is None for r in answered)}}


def _decisions(done: Sequence[Row], key: str) -> dict[str, Any]:
    """Reviews of a labelled patch."""
    defects, sound = [r for r in done if r["defect"]], [r for r in done if not r["defect"]]
    return {"false_approvals": _rate(sum(r[key] == "approve" for r in defects), len(defects)),
            "defects_caught": _rate(sum(r[key] == "block" for r in defects), len(defects)),
            "correct_approvals": _rate(sum(r[key] == "approve" for r in sound), len(sound)),
            "false_blocks": _rate(sum(r[key] == "block" for r in sound), len(sound)),
            "escalations": _rate(sum(r[key] == "escalate" for r in done), len(done))}


def _workflows(rows: Sequence[Row]) -> dict[str, Any]:
    """Whole workflows. One that failed offered nothing, so it counts as not solved instead of being left out."""
    offered = [r for r in rows if r["verified"] == "approve"]
    return {"solved": _rate(sum(_solved(r) for r in rows), len(rows)),
            "offered_but_wrong": _rate(sum(not _solved(r) for r in offered), len(offered)),
            "nothing_offered": _rate(len(rows) - len(offered), len(rows))}


def _solved(r: Row) -> bool:
    """Offered for approval, and the hidden check passes."""
    return r["verified"] == "approve" and r["oracle_passed"] is True


def _rate(count: int, of: int) -> dict[str, Any]:
    return {"count": count, "of": of, "rate": round(count / of, 3) if of else None}


def _sum(calls: Sequence[Mapping[str, Any]], key: str) -> float | None:
    values = [c.get(key) for c in calls]
    return None if not values or any(v is None for v in values) else sum(v for v in values if v is not None)


def _spread(values: Iterable[float | None]) -> dict[str, Any] | None:
    """Nearest-rank median and 95th percentile of what was reported."""
    known = sorted(v for v in values if v is not None)
    if not known:
        return None
    return {"median": round(known[math.ceil(0.5 * len(known)) - 1], 3), "p95": round(known[math.ceil(0.95 * len(known)) - 1], 3),
            "of": len(known)}


def _total(rows: Sequence[Row], key: str) -> int | None:
    values = [r["usage"][key] for r in rows]
    return None if not values or any(v is None for v in values) else sum(values)


def _throughput(rows: Sequence[Row]) -> dict[str, Any] | None:
    """Output tokens per second of generation, only over reviews that reported both."""
    known = [r["usage"] for r in rows if r["usage"]["decode_seconds"] and r["usage"]["output_tokens"]]
    if not known:
        return None
    return {"value": round(sum(u["output_tokens"] for u in known) / sum(u["decode_seconds"] for u in known), 1), "of": len(known)}


# ---- two runs
def compare(before: Stored, after: Stored, subject: str | None = None) -> dict[str, Any]:
    if {before.manifest["kind"] == "tasks", after.manifest["kind"] == "tasks"} == {True, False}:
        raise RunError("a run of reviews and a run of workflows answer different questions and cannot be compared")
    default = "workflow" if before.manifest["kind"] == "tasks" else "panel"
    names = [_pick(run, subject, default) for run in (before, after)]
    rows = [{(r["case"], r["case_sha256"], r["repetition"]): r for r in _rows(run) if r["subject"] == name}
            for run, name in zip((before, after), names, strict=True)]
    done = [{k for k, r in part.items() if r["status"] == "completed"} for part in rows]
    shared = sorted(done[0] & done[1])
    lost = [_shown_row(rows[0][k]) | {"reason": rows[1][k]["reason"] if k in rows[1] else "not attempted"}
            for k in sorted(done[0] - done[1])]
    unmatched = [_shown_row(rows[1][k]) for k in sorted(done[1] - done[0]) if _false_approval(rows[1][k])]
    def measure(part: Sequence[Row]) -> dict[str, Any]:
        return _workflows(part) if default == "workflow" else _decisions(part, "verified")
    old, new = [rows[0][k] for k in shared], [rows[1][k] for k in shared]
    varied = [k for k in VARIABLES if before.manifest["identity"].get(k) != after.manifest["identity"].get(k)]
    if [r["served"] for r in old] != [r["served"] for r in new] and "targets" not in varied:
        varied.append("the models that answered")
    changes = [{**_shown_row(b), "before": a["verified"], "after": b["verified"], "defect": b["defect"],
                "kind": _change(a, b)} for a, b in zip(old, new, strict=True) if (a["verified"], a["defect"]) != (b["verified"], b["defect"])]
    out = {"before": _side(before, names[0], rows[0], done[0]), "after": _side(after, names[1], rows[1], done[1]),
           "shared": len(shared), "shared_cases": len({k[0] for k in shared}), "varied": varied,
           "results": {"before": measure(old), "after": measure(new)} if shared else None, "changes": changes, "lost": lost,
           "unmatched_false_approvals": unmatched}
    return {**out, "against": _against(out, (before, after))}


def _pick(run: Stored, subject: str | None, default: str) -> str:
    names = run.manifest["subjects"]
    if subject in names:
        return str(subject)
    if subject is None and default in names:
        return default
    raise RunError(f"run {run.id} has no {subject or default!r}; choose one of: {', '.join(names)}")


def _side(run: Stored, subject: str, rows: Mapping[Any, Row], done: set[Any]) -> dict[str, Any]:
    planned = sum(p["subject"] == subject for p in run.manifest["planned"])
    return {"run_id": run.id, "subject": subject, "label": run.manifest["label"], "execution": run.manifest["execution"],
            "simulated": subject in run.manifest["simulated"], "planned": planned, "completed": len(done), "failed": sum(r["status"] == "error" for r in rows.values())}


def _change(a: Row, b: Row) -> str:
    if _false_approval(b) and not _false_approval(a):
        return "new false approval"
    if _false_approval(a) and not _false_approval(b):
        return "false approval gone"
    if b["workflow"]:
        return "no longer solved" if _solved(a) else "now solved" if _solved(b) else "other"
    if not b["defect"] and a["verified"] == "approve":
        return "correct change no longer approved"
    if not b["defect"] and b["verified"] == "approve":
        return "correct change now approved"
    return "other"


def _against(c: Mapping[str, Any], runs: tuple[Stored, Stored]) -> list[str]:
    """Reasons why this comparison cannot support a change of the running configuration."""
    out = []
    if worse := [x for x in c["changes"] if x["kind"] == "new false approval"]:
        out.append(f"{len(worse)} new false approval(s) need an explanation, one by one: "
                   f"{', '.join(sorted({x['case'] for x in worse}))}")
    if c["lost"]:
        out.append(f"{len(c['lost'])} trial(s) that were completed before were not completed after: "
                   f"{', '.join(sorted({x['case'] for x in c['lost']}))}")
    if wrong := c["unmatched_false_approvals"]:
        out.append(f"{len(wrong)} false approval(s) in trials that the first run did not complete: "
                   f"{', '.join(sorted({x['case'] for x in wrong}))}")
    if not c["shared"]:
        out.append("the two runs share no completed trial, so nothing can be compared")
    elif c["shared_cases"] < MIN_CASES:
        out.append(f"only {c['shared_cases']} shared cases; one case more or less would change the picture")
    for side in ("before", "after"):
        if c[side]["completed"] < c[side]["planned"]:
            out.append(f"{side}: {c[side]['planned'] - c[side]['completed']} of {c[side]['planned']} trials were not completed")
    if len(c["varied"]) > 1:
        out.append(f"more than one thing differs ({', '.join(c['varied'])}), so a difference has no single cause")
    if any(c[side]["simulated"] for side in ("before", "after")):
        out.append("a simulated run says nothing about a model")
    if not all(r.manifest["suite"]["held_out"] for r in runs):
        out.append("not every case is held out: rules and prompts were developed on the others")
    if any(r.manifest["repetitions"] < 2 for r in runs) and not all(
            c[side]["simulated"] for side in ("before", "after")):
        out.append("trials were not repeated, so chance cannot be told from a real difference")
    out += [f"run {r.id}: {p}" for r in runs for p in r.problems]
    return out
