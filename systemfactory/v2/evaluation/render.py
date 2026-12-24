"""Reports as Markdown, for the command line and for files a person keeps."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

WORDS = {"real-local": "real local models", "simulated": "SIMULATED, no model was asked",
         "replay": "recorded answers scored again, no model was asked"}


def _rate(r: Mapping[str, Any] | None) -> str:
    return "not recorded" if r is None else f"{r['count']} of {r['of']}"


def _spread(s: Mapping[str, Any] | None) -> str:
    return "not recorded" if s is None else f"{s['median']:g} s, p95 {s['p95']:g} s ({s['of']})"


def _known(value: Any, unit: str = "") -> str:
    return "not recorded" if value is None else f"{value:,}{unit}"


def _by_case(rows: list[Mapping[str, Any]]) -> list[str]:
    """One line per case and repetition, naming everyone who approved the defect."""
    found: dict[tuple[str, str, int], list[str]] = {}
    for r in rows:
        found.setdefault((r["case"], r["category"], r["repetition"]), []).append(r["subject"])
    return [f"- {case} ({category}), repetition {n}: {', '.join(sorted(who))}" for (case, category, n), who in sorted(found.items())]


def summary(s: Mapping[str, Any]) -> str:
    names = [x["subject"] + (" (simulated)" if x["simulated"] else "") for x in s["subjects"]]
    lines = [f"# Evaluation {s['run_id']}", "", f"- Kind: {s['kind']}, {WORDS.get(s['execution'], s['execution'])}"
             + (f". Source: {s['source']}" if s["source"] else ""),
             f"- Suite: {s['suite']['name']} {s['suite']['version']}, {s['suite']['cases']} of {s['suite']['size']} cases, "
             f"{'all held out' if s['suite']['held_out'] else 'not all held out'}, {s['repetitions']} repetition(s)",
             f"- Sandbox: {s['identity']['sandbox']['backend']}, {s['identity']['sandbox']['image'] or 'no image'}",
             *(["- Times and tokens are those of the source."] if s["execution"] == "replay" else []),
             *(f"- **Problem: {p}**" for p in s["problems"]), "",
             "| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]

    def row(title: str, pick: Any) -> None:
        lines.append(f"| {title} | " + " | ".join(pick(x) for x in s["subjects"]) + " |")
    for key in ("planned", "attempted", "completed", "failed", "skipped", "not_attempted", "escalated"):
        row(key.replace("_", " ").capitalize(), lambda x, k=key: str(x["counts"][k]))
    for key in (k for k in s["subjects"][0]["verified"] if k != "escalations"):
        title = key.replace("_", " ").capitalize()
        row(title, lambda x, k=key: _rate(x["verified"][k]))
        if any(x["raw"] for x in s["subjects"]):
            row(f"{title}, before the checks were run", lambda x, k=key: _rate((x["raw"] or {}).get(k)))
    row("Inspected the change", lambda x: _rate(x["inspection"]))
    row("Hidden check passed", lambda x: _rate(x["oracle"]))
    for title, key in (("Total time", "total"), ("Waiting for the model slot", "queue"), ("Loading", "load")):
        row(title, lambda x, k=key: _spread(x["latency"][k]))
    row("Output tokens per second", lambda x: _known((x["decode_tokens_per_second"] or {}).get("value")))
    row("Tokens in / out", lambda x: f"{_known(x['tokens']['input'])} / {_known(x['tokens']['output'])}")
    row("Fees", lambda x: _known(x["cost"]["microusd"], " micro-USD"))
    memory = s["memory"]
    lines += ["", f"Peak GPU memory: {_known(memory['peak_vram_mib'], ' MiB')}"
              + (f" ({memory['memory_source']})" if memory["memory_source"] else ""), "", "## " + ("Offered for approval, but wrong" if s["kind"] == "tasks" else "False approvals"), ""]
    lines += _by_case(s["false_approvals"]) or ["None."]
    if s["rescored"]:
        lines += ["", "## Compared with the recorded decisions", "",
                  f"{s['rescored']['compared']} compared, {len(s['rescored']['changed'])} different.",
                  *(f"- {c['case']}, {c['subject']}: {' / '.join(map(str, c['before']))} became {' / '.join(map(str, c['now']))}"
                    for c in s["rescored"]["changed"])]
    return "\n".join(lines) + "\n"


def comparison(c: Mapping[str, Any]) -> str:
    lines = [f"# {c['before']['run_id']} and {c['after']['run_id']}", "",
             f"{c['shared']} trials on {c['shared_cases']} cases were completed in both. "
             f"Different: {', '.join(c['varied']) or 'nothing that was recorded'}.", ""]
    if c["results"]:
        lines += ["| On the shared trials | Before | After |", "|---|---|---|",
                  *(f"| {k.replace('_', ' ').capitalize()} | {_rate(c['results']['before'][k])} | {_rate(c['results']['after'][k])} |"
                    for k in c["results"]["before"])]
    lines += ["", "## Changed decisions", "",
              *([f"- {x['case']}, repetition {x['repetition']}: {x['before']} became {x['after']} ({x['kind']})" for x in c["changes"]]
                or ["None."]),
              *(["", "## Completed before, not after", "",
                 *(f"- {x['case']}, repetition {x['repetition']}: {x['reason']}" for x in c["lost"])] if c["lost"] else []),
              "", "## Reasons against relying on this comparison", "", *([f"- {a}" for a in c["against"]] or [
                  "- None was found. Whether to change the configuration is a person's decision."])]
    return "\n".join(lines) + "\n"
