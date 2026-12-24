"""Byte-for-byte check of the evaluation files and evidence packages of version 1."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ...config import PROJECT_ROOT

MANIFEST = Path("evaluation") / "heldout" / "history.json"
PATTERNS = ("evaluation/dataset.py", "evaluation/labels.json", "evaluation/results/*", "examples/evidence/**/*")


def current(root: Path = PROJECT_ROOT) -> dict[str, str]:
    files = sorted({p for pattern in PATTERNS for p in root.glob(pattern) if p.is_file()})
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def verify(root: Path = PROJECT_ROOT) -> dict[str, list[str] | int]:
    """What differs from the recorded state. Empty lists mean every historical file is exactly as published."""
    recorded: dict[str, str] = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    found = current(root)
    return {"files": len(recorded), "missing": sorted(set(recorded) - set(found)),
            "added": sorted(set(found) - set(recorded)),
            "changed": sorted(k for k in recorded.keys() & found.keys() if recorded[k] != found[k])}
