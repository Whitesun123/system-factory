"""Registered projects: the only repositories System Factory creates itself and offers for work. The included ones are
registered here; those a person added are in `own_projects`.

A registration fixes what a workflow may rely on: the template, the exact base commit it produces, the test command and
the sandbox image. Work always starts from that commit, wherever the repository's own branches have moved since. Nothing
a client of the API sends can add a project or alter one. A Python caller may
still pass another repository. It is untrusted, has no pinned base and starts from its current HEAD."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import demo, own_projects
from .config import PROJECT_ROOT, Settings
from .context import PYTEST
from .execution import SANDBOX_IMAGE
from .sandbox import Git, GitError

# The recipe of the sandbox image as it was reviewed: a changed file fails the test suite until the new content has
# been reviewed and recorded here. Every receipt names the immutable ID of the image that really ran.
IMAGE_RECIPE: Mapping[str, str] = {
    "sandbox/Dockerfile": "b852d3a48a5c5fe8611c42566f5983a37b9cd162b7ac5a01125beec7a49f3d47",
    "sandbox/requirements.txt": "955870d373dfc90285fd18bf2f2ea230bb0acc580a99049fd495aec55b18accc",
}


@dataclass(frozen=True)
class Project:
    id: str  # also the name of its folder in the data directory
    summary: str
    template: Path | None  # None: added by a person, who may update the copy from their folder
    base_commit: str  # what the template produces, on any machine
    commit_message: str = field(repr=False)
    samples: Mapping[str, Mapping[str, str]] = field(repr=False)
    test_command: tuple[str, ...] = PYTEST  # arguments of `python`; a test path may follow
    image: str = SANDBOX_IMAGE

    def repo(self, settings: Settings) -> Path:
        return settings.repos_dir / self.id

    def record(self) -> dict[str, Any]:
        """What a workflow stores: a later change of the registry does not alter work already submitted."""
        return {"id": self.id, "base_commit": self.base_commit, "test_command": list(self.test_command),
                "image": self.image}


TIMESHEET_SAMPLES: dict[str, dict[str, str]] = {
    "overlap": {
        "label": "Bug: touching shifts count as overlapping (fixed in iteration 1)",
        "title": "Back-to-back shifts are reported as overlapping",
        "body": (
            "A shift that starts exactly when the other one ends is reported as an overlap. The README says that shifts "
            "that merely touch do not overlap, so this is wrong.\n\n"
            "```python\n"
            ">>> from timesheet.shifts import overlaps\n"
            ">>> overlaps((600, 900), (480, 600))\n"
            "False\n"
            "```\n"),
    },
    "breaks": {
        "label": "Bug: no break at exactly 6 hours (fails review in iteration 1, corrected in iteration 2)",
        "title": "No unpaid break for a shift of exactly 6 hours",
        "body": (
            "A shift of 6 hours or more includes an unpaid break of 30 minutes, but a shift of exactly 6 hours gets none. "
            "This is wrong.\n\n"
            "```python\n"
            ">>> from timesheet.breaks import break_minutes\n"
            ">>> break_minutes(360)\n"
            "30\n"
            "```\n"),
    },
    "duration": {
        "label": "Bug: durations with spaces (beyond the simulated coder; exhausts its retries)",
        "title": "Durations with a space are rejected",
        "body": (
            "Typing `1h 30m` instead of `1h30m` fails with an error. A space between the parts should be accepted; "
            "this is incorrect behaviour.\n\n"
            "```python\n"
            ">>> from timesheet.durations import parse_duration\n"
            ">>> parse_duration(\"1h 30m\")\n"
            "90\n"
            "```\n"),
    },
}

SHOPCART = Project("shopcart", "Shopping cart with coupons, shipping and pagination", demo.DEMO_TEMPLATE,
                   "9538aec9ecd9fe940fb033954b4f95a5104ee72e", demo.COMMIT_MESSAGE, demo.SAMPLES)
TIMESHEET = Project("timesheet", "Working hours: shifts, breaks, overtime and durations",
                    PROJECT_ROOT / "demo" / "timesheet_template", "77a9b4abd4b46bf18e160c08a241686aef2bf47c",
                    "Initial timesheet library (contains planted bugs)", TIMESHEET_SAMPLES)
PROJECTS: Mapping[str, Project] = {p.id: p for p in (SHOPCART, TIMESHEET)}
DEFAULT = SHOPCART.id


def known(settings: Settings) -> Mapping[str, Project]:
    """The included projects and those the person added."""
    own = {e.id: Project(e.id, e.summary, None, e.base_commit, "", {}) for e in own_projects.entries(settings).values()
           if not e.removed}
    return {**own, **PROJECTS}  # an included one cannot be replaced


def get(ident: str, settings: Settings) -> Project:
    offered = known(settings)
    if ident not in offered:
        raise ValueError(f"unknown project {ident!r} (registered: {', '.join(offered)})")
    return offered[ident]


def sample(key: str) -> tuple[Project, Mapping[str, str]]:
    """The sample task with this name and the project it belongs to. Names are unique across projects."""
    for project in PROJECTS.values():
        if key in project.samples:
            return project, project.samples[key]
    raise KeyError(f"unknown sample {key}")


def sample_keys() -> list[str]:
    return [key for project in PROJECTS.values() for key in project.samples]


def at(settings: Settings, repo: Path) -> Project | None:
    """The registered project whose managed repository this path is."""
    try:
        resolved = repo.resolve()
        return next((p for p in known(settings).values() if p.repo(settings).resolve() == resolved), None)
    except OSError:
        return None


def create(settings: Settings, project: Project, *, force: bool = False) -> str:
    """Create the project's repository if it is missing. An existing one is only replaced with `force`."""
    if project.template is None:
        raise ValueError(f"{project.id} was added from a folder; it is updated from there, not from a template")
    return demo.create_repo(settings, project.repo(settings), project.template, project.commit_message, force=force)


def create_all(settings: Settings) -> list[str]:
    return [demo.init_demo_repo(settings) if p.id == DEFAULT else create(settings, p) for p in PROJECTS.values()]


def problem(git: Git, repo: Path, project: Project) -> str | None:
    """Why work on this project cannot start from its reviewed base, or None."""
    try:
        git.out(repo, "cat-file", "-e", f"{project.base_commit}^{{commit}}")
    except GitError:
        if project.template is None:
            return f"the copy of project {project.id} is damaged or missing; if it is missing, add its folder again"
        return (f"the repository of project {project.id} does not contain its reviewed base commit "
                f"{project.base_commit[:10]}; recreate it with `python -m systemfactory init-demo --project "
                f"{project.id} --force`")
    return None
