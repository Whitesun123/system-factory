"""What a result depends on, recorded before the first trial so that two runs can be told apart later."""
from __future__ import annotations

import hashlib
import json
import platform
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ... import reviewers
from ...config import PROJECT_ROOT
from ...execution import ExecutionBackend
from ...orchestrator import source_provenance
from ..config.load import digest as config_digest
from ..config.schema import WorkflowConfig
from ..providers.ports import ChatRequest
from ..resources import monitor

SEED = 7  # what `TargetSession.ask` sends for a review
PROMPT_ROLES = {"reviewer-a": "ollama-a", "reviewer-b": "ollama-b"}
SAMPLE_SECONDS = 1.0


def describe(backend: ExecutionBackend, config: WorkflowConfig | None, roles: tuple[str, ...]) -> dict[str, Any]:
    """`varied` in a comparison names these keys, so each holds one thing that can be changed on its own."""
    targets = {a.role: [{**t.identity(), "context_limit": t.context_limit, "max_output_tokens": t.max_output_tokens}
                        for t in a.targets]  # the first one, then every other that a request may go to
               for a in config.assignments if a.role in roles} if config else {}
    return {"configuration": config_digest(config) if config else "simulated", "profile": config.profile if config else None,
            "targets": targets,
            "providers": {p.id: {"kind": p.kind, "locality": p.locality} for p in config.providers} if config else {},
            "limits": config.limits.model_dump(mode="json") if config else {},
            "sampling": {"seed": SEED, "temperature": ChatRequest.__dataclass_fields__["temperature"].default,
                         "seed_support": "not verified"} if config else {},
            "prompts": prompts() if config else {}, "code": code(),
            "sandbox": {"backend": backend.name, "image": backend.image_ref()},
            "tools": {"python": platform.python_version(), "platform": platform.platform()},
            "source": {k: v for k, v in source_provenance().items() if k != "recorded_at"}}


def prompts() -> dict[str, str]:
    """The review instructions with their schema, by role."""
    return {name: hashlib.sha256(json.dumps(
        [reviewers.OLLAMA_REVIEW_SYSTEM, *reviewers.REVIEWER_FOCUS[focus], reviewers.CHECKS_INSTRUCTIONS,
         reviewers.OLLAMA_REVIEW_SCHEMA], sort_keys=True).encode()).hexdigest() for name, focus in PROMPT_ROLES.items()}


def code(root: Path = PROJECT_ROOT) -> str:
    """All of System Factory's own code, committed or not. Line endings do not count."""
    whole = hashlib.sha256()
    for path in sorted([*(root / "systemfactory").rglob("*.py"), root / "evaluation" / "harness.py"]):
        whole.update(path.relative_to(root).as_posix().encode() + path.read_bytes().replace(b"\r\n", b"\n"))
    return whole.hexdigest()


class Memory:
    """The highest memory use seen while real models ran, read once a second. A shorter peak can be missed."""

    def __init__(self, sample: Callable[[], Any] = monitor.sample):
        self._sample, self._stop = sample, threading.Event()
        self.vram: int | None = None
        self.ram: int | None = None
        self._thread = threading.Thread(target=self._run, name="sf-evaluation-memory", daemon=True)

    def __enter__(self) -> Memory:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def _run(self) -> None:
        while True:
            for s in self._sample():
                self.vram = _higher(self.vram, s.vram_total_mib, s.vram_free_mib)
                self.ram = _higher(self.ram, s.ram_total_mib, s.ram_available_mib)
            if self._stop.wait(SAMPLE_SECONDS):
                return

    def facts(self) -> dict[str, Any]:
        return {"peak_vram_mib": self.vram, "peak_ram_mib": self.ram,
                "memory_source": f"whole machine, read every {SAMPLE_SECONDS:g} s"}


def _higher(best: int | None, total: int | None, free: int | None) -> int | None:
    return best if total is None or free is None else max(best or 0, total - free)
