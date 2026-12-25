"""The cases an evaluation runs on, checked against their frozen content before anything is started.

`seen` holds the 23 cases of version 1: prompts and rules were developed on them, so results on them are a regression
check, not evidence of quality. `held-out` was written for M7 and must not be used for tuning. A label or a hidden check
is only read here and by the scoring, never by anything that builds an agent's input."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ...config import PROJECT_ROOT
from ...projects import PROJECTS, sample

HELD_OUT = PROJECT_ROOT / "evaluation" / "heldout"
SUITES = ("held-out", "seen", "tasks")
CASE_KEYS = ("issue", "path", "before", "after", "tests")


class SuiteError(ValueError):
    """A case, a label or the manifest is not what was frozen."""


@dataclass(frozen=True)
class Case:
    id: str
    sha256: str
    content: Mapping[str, Any]
    expected_blocking: bool | None  # None for a workflow task: every task has a complete solution
    category: str
    held_out: bool
    oracle: str = field(repr=False)


@dataclass(frozen=True)
class Suite:
    name: str
    version: str
    sha256: str  # over every case and label
    cases: tuple[Case, ...]

    def pick(self, ids: list[str] | None) -> tuple[Case, ...]:
        if not ids:
            return self.cases
        known = {c.id: c for c in self.cases}
        if missing := [i for i in ids if i not in known]:
            raise SuiteError(f"suite {self.name} has no case {', '.join(missing)}")
        return tuple(known[i] for i in dict.fromkeys(ids))


def digest(content: Any) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def case_sha256(content: Mapping[str, Any]) -> str:
    return digest({k: content[k] for k in CASE_KEYS if k in content} | {k: content[k] for k in ("project",) if k in content})


def load(name: str) -> Suite:
    if name not in SUITES:
        raise SuiteError(f"unknown suite {name!r} (available: {', '.join(SUITES)})")
    if name == "seen":
        return _seen()
    frozen = manifest()
    if (found := contents()) != frozen["content"]:
        raise SuiteError(f"the held-out suite differs from its manifest (version {frozen['version']}): "
                         f"{', '.join(_differences(found, frozen['content']))}. Results would not be comparable, "
                         "so nothing was run")
    cases = _held_out() if name == "held-out" else _tasks()
    return _suite(name, frozen["version"], cases)


def manifest() -> dict[str, Any]:
    return json.loads((HELD_OUT / "manifest.json").read_text(encoding="utf-8"))


def contents() -> dict[str, str]:
    """What the manifest freezes: every case, every task and all labels."""
    labels = json.loads((HELD_OUT / "labels.json").read_text(encoding="utf-8"))
    return {**{c.id: c.sha256 for c in (*_held_out(), *_tasks())}, "labels": digest(labels)}


def _differences(found: Mapping[str, str], frozen: Mapping[str, str]) -> list[str]:
    return sorted(k for k in {*found, *frozen} if found.get(k) != frozen.get(k))


def _suite(name: str, version: str, cases: list[Case]) -> Suite:
    return Suite(name, version, digest([[c.id, c.sha256, c.expected_blocking, c.oracle] for c in cases]), tuple(cases))


def _labels() -> dict[str, Any]:
    return json.loads((HELD_OUT / "labels.json").read_text(encoding="utf-8"))


def _held_out() -> list[Case]:
    from evaluation.heldout.cases import CASE_IDS, build_case
    labels, out = _labels(), []
    if set(CASE_IDS) != set(labels["cases"]):
        raise SuiteError("held-out cases and labels name different cases")
    for ident in CASE_IDS:
        content, label = build_case(ident), labels["cases"][ident]
        out.append(Case(ident, case_sha256(content), content, label["expected_blocking"], label["category"], True,
                        labels["oracles"][content["base"]]))
    return out


def _tasks() -> list[Case]:
    from evaluation.heldout.cases import TASKS
    out = []
    for ident, label in _labels()["tasks"].items():
        if held := bool(label.get("held_out")):
            task: Mapping[str, str] = TASKS[ident]
            project = PROJECTS[task["project"]]
        else:
            project, task = sample(ident)
        content = {"project": project.id, "base_commit": project.base_commit,
                   "issue": {"title": task["title"], "body": task["body"]}}
        out.append(Case(ident, case_sha256(content), content, None, "held-out task" if held else "sample task", held,
                        label["oracle"]))
    return out


def _seen() -> Suite:
    from evaluation import harness
    from evaluation.dataset import CASE_IDS
    cases = []
    for ident in CASE_IDS:
        content = harness.build_case(ident)
        label = harness.LABELS["cases"][ident]
        cases.append(Case(ident, case_sha256(content), content, label["expected_blocking"], label["category"], False,
                          harness.LABELS["oracles"][content["base"]]))
    return _suite("seen", "v1", cases)


def write_manifest(version: str, path: Path = HELD_OUT / "manifest.json") -> None:
    """Freeze the present content under a new version. Older results stay tied to the version they were made with."""
    if path.exists() and json.loads(path.read_text(encoding="utf-8"))["version"] == version:
        raise SuiteError(f"version {version} is already frozen; use a new one")
    path.write_text(json.dumps({"version": version, "content": contents()}, indent=1) + "\n", encoding="utf-8",
                    newline="\n")
