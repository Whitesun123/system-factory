"""A real v1 database (produced by release 458d50b: approved, awaiting approval, cancelled, failed and a workflow
left RUNNING by a crashed worker), loaded under a test data directory. Machine paths were replaced by /legacy-data."""
from __future__ import annotations

import sqlite3
from pathlib import Path

FIXTURE = Path(__file__).with_name("fixtures") / "legacy_v1_458d50b.sql"
LEGACY_STATES = {1: "approved", 2: "awaiting_approval", 3: "cancelled", 4: "failed", 5: "running"}


def load_legacy_db(db_path: Path, data_dir: Path) -> Path:
    sql = FIXTURE.read_text(encoding="utf-8").replace("/legacy-data", data_dir.as_posix())
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        con.executescript(sql)
    finally:
        con.close()
    return db_path
