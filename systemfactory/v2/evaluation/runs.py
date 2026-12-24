"""One folder per evaluation run: what was planned, every result as it arrived, and the receipt behind each.

    <data>/evaluation/<run id>/run.json       identity and plan, written before the first trial
                               trials.jsonl   one line per result, only ever appended
                               receipts/      the review or workflow record each result was derived from
                               finished.json  written last, with the digest of the results

A run is never continued or changed: fresh inference and rescoring each get a new run. A run without `finished.json` was
interrupted, and its missing trials are reported as not attempted. Nothing is written beside the results of version 1."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from ...redaction import redact_obj
from .ports import Result, Trial

FORMAT = 1
RUN_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
UNFINISHED = "the run did not finish"
MAX_BYTES = 64 * 1024 * 1024
MANIFEST_KEYS = {"run_id", "kind", "label", "execution", "created_at", "suite", "identity", "subjects", "repetitions", "order",
                 "source", "simulated", "planned"}
RESULT_KEYS = {f.name for f in fields(Result)}
TRIAL_KEYS = {f.name for f in fields(Trial)}
UNSAFE = re.compile(r"[^A-Za-z0-9._=-]+")


class RunError(ValueError):
    """The run does not exist, is damaged, or may not be used for this."""


def folder(data_dir: Path) -> Path:
    return data_dir / "evaluation"


@dataclass(frozen=True)
class Planned:
    case_id: str
    subject: str
    repetition: int


@dataclass
class Run:
    """An open run. Implements `ports.ResultSink`."""
    path: Path
    manifest: dict[str, Any]
    started: float = field(default_factory=time.monotonic)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def id(self) -> str:
        return str(self.manifest["run_id"])

    def append(self, result: Result) -> None:
        if result.trial.run_id != self.id:
            raise RunError("the result belongs to another run")
        line = json.dumps(redact_obj(asdict(result), code=True))  # ASCII: no character inside a text can end the line
        with self._lock:
            if (self.path / "finished.json").exists():
                raise RunError(f"run {self.id} is finished; start a new one")
            with open(self.path / "trials.jsonl", "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")

    def receipt(self, name: str, content: Mapping[str, Any]) -> str:
        """Store what a result was derived from. Recognisable secrets are withheld, and the record says so."""
        given = dict(content)
        kept = redact_obj(given, code=True)
        if json.dumps(kept) != json.dumps(given):
            kept["redacted"] = True
        ref = f"receipts/{UNSAFE.sub('_', name)}.json"
        with open(self.path / ref, "x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(kept, indent=1))
        return ref

    def finish(self, **facts: Any) -> None:
        with self._lock:
            content = {"finished_at": time.time(), "wall_seconds": round(time.monotonic() - self.started, 1),
                       "plan_sha256": _sha(self.path / "run.json"), "results_sha256": _sha(self.path / "trials.jsonl"),
                       "receipts_sha256": _receipts_sha(self.path), **facts}
            _write(self.path / "finished.json", content)


def create(data_dir: Path, *, kind: str, label: str, execution: str, suite: Mapping[str, Any],
           identity: Mapping[str, Any], subjects: Sequence[str], repetitions: int, planned: Sequence[Planned],
           order: str, source: str | None = None, source_problems: Sequence[str] = (), simulated: Sequence[str] = ()) -> Run:
    """`simulated` names the subjects whose answers came from no model, also when they are scored again later."""
    ident = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    path = folder(data_dir) / ident
    (path / "receipts").mkdir(parents=True)
    manifest = {"format": FORMAT, "run_id": ident, "kind": kind, "label": label, "execution": execution,
                "created_at": time.time(), "suite": dict(suite), "identity": dict(identity),
                "subjects": list(subjects), "repetitions": repetitions, "order": order, "source": source,
                "simulated": list(simulated), "source_problems": list(source_problems),
                "planned": [asdict(p) for p in planned]}
    (path / "trials.jsonl").touch()
    _write(path / "run.json", manifest)
    return Run(path, manifest)


def _write(path: Path, content: Mapping[str, Any]) -> None:
    """Whole or not at all: a reader, or a crash, never leaves half a file."""
    part = path.with_suffix(".part")
    part.write_text(json.dumps(content, indent=1), encoding="utf-8", newline="\n")
    os.replace(part, path)


@dataclass(frozen=True)
class Stored:
    """A run as it was recorded."""
    path: Path
    manifest: dict[str, Any]
    results: list[dict[str, Any]]
    finished: dict[str, Any] | None
    problems: list[str]

    @property
    def id(self) -> str:
        return str(self.manifest["run_id"])

    def receipt(self, ref: str | None) -> dict[str, Any]:
        if not ref or not re.fullmatch(r"receipts/[A-Za-z0-9._=-]+\.json", ref):
            return {}
        try:
            content = json.loads((self.path / ref).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RunError(f"evaluation run {self.id} is damaged: {ref} cannot be read") from e
        if not isinstance(content, dict):
            raise RunError(f"evaluation run {self.id} is damaged: {ref} is not a record")
        return content


def read(data_dir: Path, run_id: str, *, verify: bool = True) -> Stored:
    """`verify=False` leaves out the hashes of all receipts, for a list of many runs."""
    if not RUN_ID.fullmatch(run_id):
        raise RunError(f"not a run id: {run_id!r}")
    path = folder(data_dir) / run_id
    if not (path / "run.json").is_file():
        raise RunError(f"there is no evaluation run {run_id}" if not path.exists() else
                       f"evaluation run {run_id} was interrupted before it was planned")
    try:
        return _read(path, run_id, verify)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        if isinstance(e, RunError):
            raise
        raise RunError(f"evaluation run {run_id} is damaged ({type(e).__name__})") from e


def _read(path: Path, run_id: str, verify: bool) -> Stored:
    manifest = json.loads((path / "run.json").read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT:
        raise RunError(f"evaluation run {run_id} has format {manifest.get('format')}; this version reads {FORMAT}")
    if manifest["run_id"] != run_id or not MANIFEST_KEYS <= manifest.keys():
        raise RunError(f"evaluation run {run_id} is damaged: its plan is incomplete")
    if (path / "trials.jsonl").stat().st_size > MAX_BYTES:
        raise RunError(f"evaluation run {run_id} has more results than this version reads")
    problems = [f"its source {manifest['source']}: {p}" for p in manifest.get("source_problems", [])]
    results = []
    for n, line in enumerate((path / "trials.jsonl").read_text(encoding="utf-8").split("\n"), 1):
        if not line:
            continue
        try:
            result = json.loads(line)
            if not RESULT_KEYS <= result.keys() or not TRIAL_KEYS <= result["trial"].keys():
                raise ValueError("incomplete")
            results.append(result)
        except (ValueError, AttributeError):  # a line cut off when the process ended is not a result
            problems.append(f"result line {n} cannot be read")
    done = path / "finished.json"
    finished = json.loads(done.read_text(encoding="utf-8")) if done.exists() else None
    if finished is None:
        problems.append(UNFINISHED)
    elif finished["plan_sha256"] != _sha(path / "run.json"):
        problems.append("the plan was changed after the run finished")
    elif finished["results_sha256"] != _sha(path / "trials.jsonl"):
        problems.append("the results were changed after the run finished")
    elif verify and finished["receipts_sha256"] != _receipts_sha(path):
        problems.append("the receipts were changed after the run finished")
    return Stored(path, manifest, results, finished, problems)


def ids(data_dir: Path) -> list[str]:
    root = folder(data_dir)
    return sorted((p.name for p in root.iterdir() if RUN_ID.fullmatch(p.name)), reverse=True) if root.is_dir() else []


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _receipts_sha(path: Path) -> str:
    whole = hashlib.sha256()
    for p in sorted((path / "receipts").iterdir()):
        whole.update(f"{p.name}:{_sha(p)}\n".encode())
    return whole.hexdigest()
