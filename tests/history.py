"""Commit IDs from before 2026-12-23, when commit messages were rewritten, and what they are called now."""
from __future__ import annotations

import json
from pathlib import Path

COMMITS: dict[str, str] = json.loads(
    (Path(__file__).resolve().parents[1] / "docs" / "history-map.json").read_text(encoding="utf-8"))["commits"]


def current(revision: str) -> str:
    """The present ID of a recorded revision. One that was not rewritten is returned as it is."""
    found = [new for old, new in COMMITS.items() if old.startswith(revision)]
    return found[0] if len(found) == 1 else revision
