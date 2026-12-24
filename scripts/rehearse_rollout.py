"""Rehearse the step from version 1 to version 2 and back, in a folder that is thrown away.

    python scripts/rehearse_rollout.py [--v1 COMMIT] [--out report.json]

Version 1 is taken from git and creates a data directory with its own code, in a temporary folder. That directory is then
migrated, read, used, restored and rolled back in place: it stores absolute paths, so a copy of the folder would still work
on the repositories of the first one. Nothing is approved, no model is asked and no existing data directory is touched.
Every step states what was observed; the exit code is 0 only if all of them hold."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SAMPLES = ("pagination", "bulk")
TABLES = ("issues", "workflows", "steps", "events", "evidence", "approvals", "iterations", "reviews", "test_runs")
VERSION_1 = "7e9586f"  # the last commit of version 1
UNREACHABLE = "http://127.0.0.1:9"  # nothing listens there: the opt-in is recorded, not run


class Rehearsal:
    def __init__(self, work: Path, ref: str):
        self.work, self.ref = work, ref
        self.old_code, self.data, self.backup = work / "v1-code", work / "data", work / "before.db"
        self.before: dict[str, Any] = {}
        self.steps: list[dict[str, Any]] = []

    def step(self, name: str, holds: bool, **seen: Any) -> bool:
        self.steps.append({"step": name, "holds": bool(holds), **seen})
        print(f"{'ok  ' if holds else 'FAIL'} {name}", flush=True)
        return bool(holds)

    def cli(self, code: Path, data: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("SF_")}
        return subprocess.run([sys.executable, "-B", "-m", "systemfactory", *args], cwd=code, text=True, encoding="utf-8",
                              errors="replace", env={**env, "SF_DATA_DIR": str(data), "PYTHONIOENCODING": "utf-8"},
                              capture_output=True, timeout=300)

    @property
    def db(self) -> Path:
        return database(self.data)


def database(data: Path) -> Path:
    from systemfactory.config import Settings
    return Settings(data_dir=data).db_path


def rows(db: Path) -> dict[str, int]:
    c = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}  # noqa: S608  fixed names
    finally:
        c.close()


def states(db: Path) -> list[str]:
    c = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return [s for (s,) in c.execute("SELECT state FROM workflows ORDER BY id")]
    finally:
        c.close()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def branches(data: Path) -> dict[str, str]:
    return {repo.name: subprocess.run(["git", "for-each-ref", "--format=%(refname) %(objectname)"], cwd=repo, text=True,
                                      capture_output=True, check=True).stdout for repo in sorted((data / "repos").iterdir())}


def settle(db: Path) -> None:
    """Fold the write-ahead log into the file, so that the file alone is complete."""
    c = sqlite3.connect(db)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()


def version_1(r: Rehearsal) -> None:
    archive = r.work / "v1.tar"
    subprocess.run(["git", "archive", "-o", str(archive), r.ref], cwd=ROOT, check=True, capture_output=True)
    with tarfile.open(archive) as tar:
        tar.extractall(r.old_code, filter="data")
    commands = [("init-demo",), *(("submit", "--sample", s) for s in SAMPLES), ("run",), ("export", "1")]
    done = [r.cli(r.old_code, r.data, *c) for c in commands]
    failed = [f"{' '.join(c)}: {d.stderr[-300:]}" for c, d in zip(commands, done, strict=True) if d.returncode]
    settle(r.db)
    r.before = {"rows": rows(r.db), "branches": branches(r.data)}
    r.step("version 1 creates its own data", not failed and r.before["rows"]["workflows"] == len(SAMPLES), failed=failed,
           commit=subprocess.run(["git", "rev-parse", r.ref], cwd=ROOT, text=True, capture_output=True).stdout.strip(),
           rows=r.before["rows"])


def migrate(r: Rehearsal) -> None:
    from systemfactory import migrations
    untouched, status = sha(r.db), migrations.status(r.db)
    r.step("reading the status changes nothing", sha(r.db) == untouched and bool(status["pending"]), pending=status["pending"])
    opened = r.cli(ROOT, r.data, "status")
    after = migrations.status(r.db)
    r.step("version 2 migrates and keeps every row", opened.returncode == 0 and not after["pending"] and after["integrity"] == "ok"
           and rows(r.db) == r.before["rows"], version=after["version"], error=opened.stderr[-300:])
    found = sorted(p for p in r.data.rglob("*.v0.pre-migration.*.db"))
    if found:
        shutil.copy2(found[0], r.backup)
    r.step("a copy from before the migration exists", len(found) == 1 and rows(r.backup) == r.before["rows"], found=[b.name for b in found])


def read_with_version_2(r: Rehearsal) -> None:
    from systemfactory.config import Settings
    from systemfactory.orchestrator import Orchestrator
    from systemfactory.v2.api.runs import run_view
    from systemfactory.v2.config.load import parse
    orch = Orchestrator(Settings(data_dir=r.data))
    old = [w["id"] for w in orch.store.list_workflows()]
    views = {i: run_view(orch, i) for i in old}
    r.step("the dashboard shows the old workflows and their changes",
           all(v["state"] == "awaiting_approval" and v["diffs"] and not v["approvals"] for v in views.values()),
           states={i: v["state"] for i, v in views.items()})
    export, before = r.cli(ROOT, r.data, "export", "1", "--out", str(r.work / "again")), r.data / "evidence" / "wf-1" / "patch.diff"
    r.step("both versions export the same change", export.returncode == 0 and before.exists()
           and before.read_bytes() == (r.work / "again" / "patch.diff").read_bytes(), error=export.stderr[-300:])
    refusals = {i: [refused(orch, i, bound) for bound in (False, True)] for i in old}
    r.step("an old result that was still waiting cannot be approved by version 2", all("Review it and decide again" in first
           and "cannot be approved" in second for first, second in refusals.values())
           and all(run_view(orch, i)["state"] == "awaiting_approval" for i in old), refusals=refusals)
    target = {"provider_id": "local", "model_id": "none", "context_limit": 4096, "max_output_tokens": 512}
    config = parse(json.dumps({"schema_version": 2, "mode": "real", "data": {"source_to": ["local"]},
                               "providers": [{"id": "local", "kind": "ollama", "locality": "local", "origin": UNREACHABLE}],
                               "assignments": [{"role": role, "primary": target} for role in ("coder", "reviewer_a", "reviewer_b")]}))
    chosen, plain = orch.submit("opt-in", "x", config=config), orch.submit("ordinary", "x")
    stored = [orch.store.workflow(i)["options"] for i in (chosen, plain, old[0])]
    r.step("version 2 models are used only by a workflow that asks for them", [("v2" in o) for o in stored] == [True, False, False])


def refused(orch: Any, wf_id: int, bound: bool) -> str:
    """Version 1 did not record which commit its gate had checked, so an approval must be refused, first without and
    then with the digest that version 2 gave the result. Returns the refusal, or nothing if it went through."""
    from systemfactory.orchestrator import IllegalTransition, StaleDecision
    try:
        digest = orch.store.workflow(wf_id)["data"]["artifact"]["sha256"] if bound else None
        orch.approve(wf_id, "rehearsal", artifact_sha256=digest, require_binding=True)
    except (StaleDecision, IllegalTransition) as e:
        return str(e)
    return ""


def old_reader(r: Rehearsal) -> None:
    """Whatever version 1 does with a migrated database, it must not damage it."""
    settle(r.db)
    before = rows(r.db)
    status = r.cli(r.old_code, r.data, "status")
    written = r.cli(r.old_code, r.data, "submit", "--sample", "pagination")
    r.step("version 1 cannot write to a migrated database", written.returncode != 0 and "sf_writer" in written.stderr
           and rows(r.db) == before,
           read="works" if status.returncode == 0 else "refused", message=(written.stderr.strip().splitlines() or [""])[-1][:300])


def restore(r: Rehearsal) -> None:
    from systemfactory import migrations
    done = r.cli(ROOT, r.data, "db", "restore", "--from", str(r.backup), "--yes")
    after = migrations.status(r.db)
    r.step("version 2 restores that copy", done.returncode == 0 and after["integrity"] == "ok" and rows(r.db) == r.before["rows"],
           version=after["version"], error=done.stderr[-300:])


def roll_back(r: Rehearsal) -> None:
    for part in (r.db, r.db.with_name(r.db.name + "-wal"), r.db.with_name(r.db.name + "-shm")):
        part.unlink(missing_ok=True)
    shutil.copy2(r.backup, r.db)
    kept = branches(r.data) == r.before["branches"]
    done = [r.cli(r.old_code, r.data, *c) for c in (("status",), ("submit", "--sample", "pagination"), ("run",))]
    r.step("the repositories are as version 1 left them", kept)
    r.step("version 1 works again with that copy", not any(d.returncode for d in done)
           and states(r.db) == ["awaiting_approval"] * (len(SAMPLES) + 1), error="".join(d.stderr for d in done)[-300:])


def published_packages(r: Rehearsal) -> None:
    from systemfactory.v2.evaluation import history
    seen = history.verify()
    r.step("the published evaluation and evidence files are unchanged", not (seen["missing"] or seen["added"] or seen["changed"]), files=seen["files"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v1", default=VERSION_1, help="the commit or branch that holds version 1")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="sf-rollout-", ignore_cleanup_errors=True) as td:
        r = Rehearsal(Path(td), args.v1)
        for part in (version_1, migrate, read_with_version_2, old_reader, restore, roll_back, published_packages):
            part(r)
    holds = all(s["holds"] for s in r.steps)
    if args.out:
        args.out.write_text(json.dumps({"holds": holds, "steps": r.steps}, indent=1), encoding="utf-8")
    failed = [s for s in r.steps if not s["holds"]]
    print(json.dumps(failed, indent=1) if failed else f"all {len(r.steps)} steps hold")
    return 0 if holds else 1


if __name__ == "__main__":
    sys.exit(main())
