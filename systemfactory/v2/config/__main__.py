"""Regenerate or check the committed JSON Schema: python -m systemfactory.v2.config [--check]."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .schema import WorkflowConfig

SCHEMA_PATH = Path(__file__).with_name("workflow.schema.json")


def schema_text() -> str:
    """Sorted keys, two-space indentation and a final LF, as documented in systemfactory/v2/README.md."""
    return json.dumps(WorkflowConfig.model_json_schema(), indent=2, sort_keys=True) + "\n"


def main(argv: list[str]) -> int:
    current = SCHEMA_PATH.read_text(encoding="utf-8") if SCHEMA_PATH.exists() else None
    if "--check" in argv:
        if current != schema_text():
            print(f"{SCHEMA_PATH.name} is stale; run python -m systemfactory.v2.config", file=sys.stderr)
            return 1
        return 0
    with open(SCHEMA_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(schema_text())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
