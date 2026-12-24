"""Findings and checks as the dashboard shows them, each with an id that a link can hold.

A review's finding is `<review id>.<position>`; an item of the aggregated feedback is its own id within the iteration.
What a check returned is read from the recorded execution that its receipt names, never from a model's text."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ...loop import probe_id

Shorten = Callable[..., Any]
FINDING_FIELDS = ("severity", "title", "detail", "file", "line", "evidence", "suggestion")
RECEIPT_FIELDS = ("check_id", "step", "iteration", "source", "review_id", "state", "call", "expected", "requirement_ref",
                  "reason", "backend", "image", "exit_code", "timed_out", "commit")


def findings(review: Mapping[str, Any], short: Shorten) -> list[dict[str, Any]]:
    return [{"id": f"{review['id']}.{k}", "check_id": probe_id(f["probe"]) if f.get("probe") else None,
             **{key: short(f.get(key)) for key in FINDING_FIELDS}} for k, f in enumerate(review["findings"])]


def feedback(items: Sequence[Mapping[str, Any]], short: Shorten) -> list[dict[str, Any]]:
    out = []
    for k, item in enumerate(items):
        where, probes = item.get("location") or {}, item.get("probes") or []
        out.append({"id": str(item.get("id") or f"F{k + 1}"), "title": short(item.get("title")),
                    "severity": item.get("severity"), "file": where.get("file"),
                    "line": next(iter(where.get("lines") or []), None), "sources": item.get("sources"),
                    "states": item.get("evidence_states") or [], "probe": short(next(iter(probes), None)),
                    "check_ids": list(dict.fromkeys(probe_id(p) for p in (*probes, *_checked(item))))})
    return out


def _checked(item: Mapping[str, Any]) -> list[str]:
    """The checks of every finding in the item: also those that ran and settled nothing, which a person must judge."""
    return [f["probe"] for f in item.get("findings") or [] if f.get("probe")]


def receipts(evidence: Sequence[Mapping[str, Any]], tests: Sequence[Mapping[str, Any]],
             short: Shorten) -> list[dict[str, Any]]:
    """Every recorded check with the output of the execution it names. A refused check has no execution, so no output."""
    outputs = {t["id"]: t["output_tail"] for t in tests}
    stored = [(e["created_at"], r) for e in evidence if e["kind"] == "check_receipts"
              for r in (e["data"] or {}).get("receipts", [])]
    return [{"at": at, **{key: short(r.get(key)) for key in RECEIPT_FIELDS}, "ran": bool(r["test_run_ids"]),
             "output": short(next((outputs.get(i) for i in r["test_run_ids"]), None), tail=True)} for at, r in stored]
