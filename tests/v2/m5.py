"""Helpers for the M5 suites: scripted planner, tester, coder and reviewers. No model runs."""
from __future__ import annotations

import json
from typing import Any

from systemfactory import projects
from systemfactory.v2.config.load import parse
from systemfactory.v2.config.schema import WorkflowConfig

from .m3 import config, target

BREAKS = "timesheet/breaks.py"
PLAN = {"reason": "the limit is exclusive", "targets": [BREAKS], "criteria": ["E1"], "risks": ["the 9 hour limit"]}
RULE = "A shift of 9 hours or more includes an unpaid break of 45 minutes."
NINE = {"requirement": "README", "rule": RULE, "function": "break_minutes", "call": "break_minutes(540)", "expected": "45"}
SIX_RULE = "A shift of 6 hours or more includes an unpaid break of 30 minutes."
SIX = {**NINE, "rule": SIX_RULE, "call": "break_minutes(361)", "expected": "30"}


def reply(content: Any) -> dict:
    return {"content": content if isinstance(content, str) else json.dumps(content), "prompt_eval_count": 100,
            "eval_count": 20}


def edit(search: str, replace: str, file: str = BREAKS) -> dict:
    return {"action": "submit", "summary": "scripted", "edits": [{"file": file, "search": search, "replace": replace}]}


FIX_SIX = edit("worked > 360", "worked >= 360")
FIX_NINE = edit("worked > 540", "worked >= 540")


def review(*checks: tuple[str, str, str], verdict: str = "approve") -> dict:
    """Each check is (call, expected, rule)."""
    return {"analysis": "", "verdict": verdict, "summary": "scripted", "findings": [], "checks": [
        {"function": call.split("(")[0], "call": call, "expected": want, "rule": rule} for call, want, rule in checks]}


def with_roles(url: str, *extra: str, **overrides: Any) -> WorkflowConfig:
    """Coder and both reviewers, plus the named roles, each on the scripted endpoint."""
    base = config(url, **overrides)
    base["assignments"] += [{"role": r, "primary": target()} for r in extra]
    return parse(json.dumps(base))


def submit(orch, key: str, **kw: Any) -> int:
    project, s = projects.sample(key)
    return orch.submit(s["title"], s["body"], project=project.id, source=f"sample:{key}", **kw)
