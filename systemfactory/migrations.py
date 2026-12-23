"""Numbered schema migrations, consistent backups and restore (M2.1).

A database records its schema version in `PRAGMA user_version` and in the `schema_migrations` audit table. Each
migration runs in one `BEGIN IMMEDIATE` transaction together with its version bump, so an interruption (crash, kill,
power loss) leaves the database at the previous version with its data intact, and the next open retries.

Before migrating a database that already holds data, a consistent copy is taken with SQLite's online backup API and
verified (`integrity_check` plus per-table row counts) before any migration is applied; if the copy cannot be
verified, nothing is migrated. A database written by a newer System Factory is refused rather than downgraded.

Version 1 is the v1 baseline (the schema of release 458d50b, including its ad-hoc column additions); it is idempotent
so that unversioned legacy databases are adopted in place. Later versions only add tables, columns and indexes; legacy
values are preserved (the M2.3 ledger keeps the old usage counters as its starting balance).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BACKUP_DIR = "backups"


class MigrationError(RuntimeError):
    """The database could not be brought to the expected schema; nothing was written past the last good version."""


class SchemaTooNew(MigrationError):
    """The database was written by a newer System Factory."""


class RestoreRefused(MigrationError):
    """The restore source cannot be proven to be an intact, compatible System Factory database: nothing was changed."""


class MaintenanceInProgress(MigrationError):
    """A restore holds the database: writes are refused until it is finished or re-run."""


BARRIER_MESSAGE = "sf-writer-barrier: this database needs a System Factory writer of schema"
MAINTENANCE_MESSAGE = "sf-maintenance: the database is held by a restore that has not finished"


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Callable[[sqlite3.Connection], None]
    check: Callable[[sqlite3.Connection], list[str]] | None = None  # postconditions, verified before the commit


# ---------------------------------------------------------------- version 1: v1 baseline (frozen, never edit)
BASELINE_V1 = """
CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT, issue_id INTEGER NOT NULL REFERENCES issues(id), repo TEXT NOT NULL,
    kind TEXT, state TEXT NOT NULL, current_step TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
    options TEXT NOT NULL DEFAULT '{}', budget TEXT NOT NULL DEFAULT '{}', usage TEXT NOT NULL DEFAULT '{}',
    data TEXT NOT NULL DEFAULT '{}', branch TEXT, worktree TEXT, base_commit TEXT, error TEXT, lease_owner TEXT,
    heartbeat_at REAL, created_at REAL NOT NULL, updated_at REAL NOT NULL, started_at REAL, finished_at REAL);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    seq INTEGER NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, output TEXT NOT NULL DEFAULT '{}', error TEXT, started_at REAL,
    finished_at REAL, UNIQUE(workflow_id, name));
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, step_id INTEGER NOT NULL REFERENCES steps(id),
    workflow_id INTEGER NOT NULL REFERENCES workflows(id), n INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
    detail TEXT NOT NULL DEFAULT '{}', started_at REAL NOT NULL, finished_at REAL);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id), ts REAL NOT NULL,
    level TEXT NOT NULL, step TEXT, actor TEXT NOT NULL, message TEXT NOT NULL, data TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    step TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    decision TEXT NOT NULL, actor TEXT NOT NULL, comment TEXT NOT NULL DEFAULT '', ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS iterations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id), n INTEGER NOT NULL,
    status TEXT NOT NULL, base TEXT, "commit" TEXT, fingerprint TEXT, patch TEXT NOT NULL DEFAULT '{}',
    tests TEXT NOT NULL DEFAULT '{}', feedback TEXT NOT NULL DEFAULT '{}', failure_signature TEXT,
    blocking_count INTEGER, decision TEXT, decision_reason TEXT, started_at REAL NOT NULL, finished_at REAL,
    UNIQUE(workflow_id, n));
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    iteration INTEGER NOT NULL, reviewer TEXT NOT NULL, adapter TEXT NOT NULL, provider TEXT NOT NULL,
    model TEXT NOT NULL, simulated INTEGER NOT NULL, verdict TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
    findings TEXT NOT NULL DEFAULT '[]', input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0, seconds REAL NOT NULL DEFAULT 0,
    error TEXT, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id), iteration INTEGER,
    step TEXT NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL, execution TEXT NOT NULL, model TEXT NOT NULL,
    served_model TEXT, model_digest TEXT, model_details TEXT NOT NULL DEFAULT '{}', base_url TEXT, purpose TEXT,
    status TEXT NOT NULL, error TEXT, started_at REAL NOT NULL, finished_at REAL, runtime_seconds REAL,
    load_seconds REAL, eval_seconds REAL, input_tokens INTEGER, output_tokens INTEGER, done_reason TEXT,
    prompt_sha256 TEXT, response_sha256 TEXT, prompt TEXT, response TEXT);
CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id), iteration INTEGER,
    step TEXT NOT NULL, role TEXT NOT NULL, llm_call_id INTEGER, tool TEXT NOT NULL, args TEXT NOT NULL DEFAULT '{}',
    ok INTEGER NOT NULL, result TEXT NOT NULL DEFAULT '', seconds REAL NOT NULL DEFAULT 0, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS test_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id), iteration INTEGER,
    step TEXT NOT NULL, purpose TEXT NOT NULL, command TEXT NOT NULL, commit_sha TEXT, exit_code INTEGER NOT NULL,
    timed_out INTEGER NOT NULL DEFAULT 0, passed INTEGER, failed INTEGER, errors INTEGER, summary TEXT,
    seconds REAL NOT NULL, output_tail TEXT, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_events_wf ON events(workflow_id, id);
CREATE INDEX IF NOT EXISTS idx_steps_wf ON steps(workflow_id, seq);
CREATE INDEX IF NOT EXISTS idx_wf_state ON workflows(state)
"""


def _columns(c: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def _add_columns(c: sqlite3.Connection, table: str, columns: list[tuple[str, str]]) -> None:
    have = _columns(c, table)
    for name, decl in columns:
        if name not in have:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _statements(script: str) -> list[str]:
    return [s.strip() for s in script.split(";") if s.strip()]


def _v1_baseline(c: sqlite3.Connection) -> None:
    for stmt in _statements(BASELINE_V1):  # executescript() would commit the surrounding transaction
        c.execute(stmt)
    _add_columns(c, "attempts", [("iteration", "INTEGER")])
    _add_columns(c, "test_runs", [("backend", "TEXT")])
    _add_columns(c, "reviews", [("execution", "TEXT"), ("model_digest", "TEXT"), ("llm_call_id", "INTEGER"),
                                ("checks", "TEXT"), ("analysis", "TEXT")])


def _v2_ownership(c: sqlite3.Connection) -> None:
    """M2.2: fenced leases and persisted intent for side effects."""
    _add_columns(c, "workflows", [("lease_generation", "INTEGER NOT NULL DEFAULT 0"), ("lease_expires_at", "REAL")])
    c.execute("""CREATE TABLE IF NOT EXISTS effects (
        id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id INTEGER NOT NULL REFERENCES workflows(id),
        kind TEXT NOT NULL, lease_generation INTEGER NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}',
        outcome TEXT, created_at REAL NOT NULL, finished_at REAL)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_effects_open ON effects(workflow_id, status)")


def _v3_ledger(c: sqlite3.Connection) -> None:
    """M2.3: reservation ledger keyed by a stable call id. Legacy usage counters become the opening balance."""
    c.execute("""CREATE TABLE IF NOT EXISTS ledger (
        call_id TEXT PRIMARY KEY, workflow_id INTEGER NOT NULL REFERENCES workflows(id), step TEXT, role TEXT,
        attempt_id INTEGER, lease_generation INTEGER, status TEXT NOT NULL,
        reserved_tokens INTEGER NOT NULL, reserved_microusd INTEGER NOT NULL, rate_version TEXT,
        input_tokens INTEGER, output_tokens INTEGER, cost_microusd INTEGER, malformed INTEGER NOT NULL DEFAULT 0,
        llm_call_id INTEGER, note TEXT, created_at REAL NOT NULL, settled_at REAL)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_ledger_wf ON ledger(workflow_id, status)")
    _add_columns(c, "llm_calls", [("call_id", "TEXT")])
    for row in c.execute("SELECT id, usage FROM workflows").fetchall():
        usage = json.loads(row[1] or "{}")
        if "opening_balance" in usage:
            continue
        usage["opening_balance"] = {"llm_tokens": usage.get("llm_tokens", 0) or 0,
                                    "cost_usd": usage.get("cost_usd", 0.0) or 0.0,
                                    "source": "usage counters recorded before the M2.3 ledger"}
        c.execute("UPDATE workflows SET usage = ? WHERE id = ?", (json.dumps(usage), row[0]))


def _v4_decisions(c: sqlite3.Connection) -> None:
    """M2.4: decisions bound to a frozen artifact, with optimistic concurrency on the workflow."""
    _add_columns(c, "workflows", [("decision_version", "INTEGER NOT NULL DEFAULT 0")])
    _add_columns(c, "approvals", [("artifact", "TEXT"), ("step", "TEXT"), ("from_state", "TEXT"),
                                  ("gate_ref", "TEXT"), ("decision_version", "INTEGER")])


def _v5_execution_identity(c: sqlite3.Connection) -> None:
    """M2.5: per-check execution identity (backend image) for evidence."""
    _add_columns(c, "test_runs", [("image", "TEXT")])


_USAGE_COLUMNS = ("input_tokens", "output_tokens", "cost_usd")


def _make_review_usage_nullable(c: sqlite3.Connection) -> None:
    """A review whose provider did not report usage stores NULL, never 0 (table rebuild; rows unchanged).

    Decided from SQLite's own column metadata, not from the declaration text, so differently spelled declarations of
    an older schema (case, spacing, defaults) are converted too."""
    info = {r[1]: r for r in c.execute("PRAGMA table_info(reviews)")}
    if not any(info[col][3] for col in _USAGE_COLUMNS if col in info):
        return  # already nullable
    sql = c.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'reviews'").fetchone()[0]
    new_sql = sql
    for col in _USAGE_COLUMNS:
        new_sql = re.sub(rf"(\b{col}\b\s+\w+)\s+NOT\s+NULL", r"\1", new_sql, flags=re.I)
    new_sql = re.sub(r"^\s*CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?\"?reviews\"?", "CREATE TABLE reviews_rebuilt",
                     new_sql, count=1, flags=re.I)
    cols = ", ".join(f'"{r[1]}"' for r in c.execute("PRAGMA table_info(reviews)"))
    c.execute(new_sql)
    c.execute(f"INSERT INTO reviews_rebuilt({cols}) SELECT {cols} FROM reviews")
    c.execute("DROP TABLE reviews")
    c.execute("ALTER TABLE reviews_rebuilt RENAME TO reviews")


def _v6_nullable_review_usage(c: sqlite3.Connection) -> None:
    _make_review_usage_nullable(c)


def _review_usage_is_nullable(c: sqlite3.Connection) -> list[str]:
    info = {r[1]: r for r in c.execute("PRAGMA table_info(reviews)")}
    return [f"reviews.{col} is still NOT NULL" for col in _USAGE_COLUMNS if col in info and info[col][3]]


def _dedupe_call_ids(c: sqlite3.Connection) -> int:
    """Call ids written twice by concurrent recorders (review H5) are kept, renamed so the unique index can exist."""
    dupes = c.execute("SELECT id, call_id FROM llm_calls WHERE call_id IS NOT NULL AND id NOT IN (SELECT MIN(id) FROM"
                      " llm_calls WHERE call_id IS NOT NULL GROUP BY call_id)").fetchall()
    for row_id, call_id in dupes:
        c.execute("UPDATE llm_calls SET call_id = ? WHERE id = ?", (f"{call_id}:duplicate-row-{row_id}", row_id))
    return len(dupes)


def _reconcile_unledgered_usage(c: sqlite3.Connection) -> None:
    """Spend written by a writer that bypassed the ledger (an older System Factory still running after migration 3,
    review H3) shows up as legacy counters above what the ledger explains: it joins the opening balance, so budget
    admission and the counters agree again. Nothing is lowered."""
    for wf_id, usage_json in c.execute("SELECT id, usage FROM workflows").fetchall():
        usage = json.loads(usage_json or "{}")
        opening = dict(usage.get("opening_balance") or {})
        tokens, micro = c.execute("SELECT COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)), 0),"
                                  " COALESCE(SUM(COALESCE(cost_microusd, 0)), 0) FROM ledger WHERE workflow_id = ? AND"
                                  " status = 'settled'", (wf_id,)).fetchone()
        extra_tokens = int(usage.get("llm_tokens") or 0) - int(opening.get("llm_tokens") or 0) - int(tokens)
        extra_cost = float(usage.get("cost_usd") or 0.0) - float(opening.get("cost_usd") or 0.0) - micro / 1_000_000
        if extra_tokens <= 0 and extra_cost <= 1e-9:
            continue
        opening["llm_tokens"] = int(opening.get("llm_tokens") or 0) + max(extra_tokens, 0)
        opening["cost_usd"] = float(opening.get("cost_usd") or 0.0) + max(extra_cost, 0.0)
        opening["unledgered"] = {"llm_tokens": max(extra_tokens, 0), "cost_usd": max(extra_cost, 0.0),
                                 "source": "usage recorded outside the ledger (an older System Factory writing after "
                                           "the M2.3 migration); added to the opening balance by migration 7"}
        usage["opening_balance"] = opening
        c.execute("UPDATE workflows SET usage = ? WHERE id = ?", (json.dumps(usage), wf_id))


def _v7_integrity(c: sqlite3.Connection) -> None:
    """M2 remediation: installation metadata and the writer barrier, decision inspection kept outside the artifact,
    split and request-bound reservations, audited ledger resolutions, unique call ids and corrective conversions."""
    c.execute("CREATE TABLE IF NOT EXISTS sf_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    c.execute("INSERT OR IGNORE INTO sf_meta(key, value) VALUES ('installation_epoch', ?)", (uuid.uuid4().hex,))
    _add_columns(c, "approvals", [("inspection", "TEXT")])
    _add_columns(c, "test_runs", [("attempt_row", "INTEGER"), ("role", "TEXT")])  # per-execution receipts (M3)
    _add_columns(c, "ledger", [("reserved_input_tokens", "INTEGER"), ("reserved_output_tokens", "INTEGER"),
                               ("request_sha256", "TEXT"), ("attempt_row", "INTEGER"), ("dispatched_at", "REAL")])
    c.execute("""CREATE TABLE IF NOT EXISTS ledger_resolutions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, call_id TEXT NOT NULL REFERENCES ledger(call_id),
        workflow_id INTEGER NOT NULL REFERENCES workflows(id), actor TEXT NOT NULL, reason TEXT NOT NULL,
        evidence TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL, created_at REAL NOT NULL)""")
    _dedupe_call_ids(c)
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_llm_calls_call_id ON llm_calls(call_id) WHERE call_id IS NOT NULL")
    _make_review_usage_nullable(c)
    _reconcile_unledgered_usage(c)


def _check_v7(c: sqlite3.Connection) -> list[str]:
    problems = _review_usage_is_nullable(c)
    tables = set(user_tables(c))
    problems += [f"table {t} is missing" for t in ("sf_meta", "ledger_resolutions", "ledger", "effects")
                 if t not in tables]
    if "inspection" not in _columns(c, "approvals"):
        problems.append("approvals.inspection is missing")
    index = c.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_llm_calls_call_id' "
                      "AND tbl_name = 'llm_calls'").fetchone()
    expected = "CREATE UNIQUE INDEX idx_llm_calls_call_id ON llm_calls(call_id) WHERE call_id IS NOT NULL"
    if not index or "".join(index[0].lower().split()) != "".join(expected.lower().split()):
        problems.append("the unique call-id index is missing or incorrect")
    problems += [f"test_runs.{col} is missing" for col in ("attempt_row", "role") if col not in _columns(c, "test_runs")]
    problems += [f"ledger.{col} is missing" for col in ("request_sha256", "dispatched_at")
                 if col not in _columns(c, "ledger")]
    return problems


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "v1 baseline (release 458d50b)", _v1_baseline),
    Migration(2, "M2.2 leases and effect intents", _v2_ownership),
    Migration(3, "M2.3 reservation ledger", _v3_ledger),
    Migration(4, "M2.4 artifact-bound decisions", _v4_decisions),
    Migration(5, "M2.5 execution identity", _v5_execution_identity),
    Migration(6, "M2.3 nullable review usage", _v6_nullable_review_usage, _review_usage_is_nullable),
    Migration(7, "M2R storage integrity and writer barrier", _v7_integrity, _check_v7),
)
LATEST = MIGRATIONS[-1].version
assert [m.version for m in MIGRATIONS] == list(range(1, LATEST + 1)), "migrations must be numbered 1..N"
WRITER_VERSION = LATEST  # what this code passes to the writer barrier

# Test hooks: called after a migration's statements and before its version is committed; and at restore phases.
_before_commit: Callable[[int], None] | None = None
_restore_phase: Callable[[str], None] | None = None


# ---------------------------------------------------------------- connections and the writer barrier
def register_writer(c: sqlite3.Connection) -> None:
    """Declare this connection a writer of schema WRITER_VERSION. The barrier triggers call `sf_writer()`: a
    connection without it (any older System Factory, which cannot know this function) cannot write at all."""
    c.create_function("sf_writer", 0, lambda: WRITER_VERSION, deterministic=True)


def connect(path: Path | str) -> sqlite3.Connection:
    """A read/write connection of this System Factory version (autocommit; transactions are explicit)."""
    c = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    c.execute("PRAGMA busy_timeout=15000")
    register_writer(c)
    return c


_connect = connect


def _read_only(path: Path) -> sqlite3.Connection:
    """Open an existing SQLite file without ever creating or writing it."""
    if not path.is_file():
        raise RestoreRefused(f"{path} does not exist or is not a file; nothing was changed")
    if path.stat().st_size == 0:
        raise RestoreRefused(f"{path} is empty; nothing was changed")
    with open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise RestoreRefused(f"{path} is not an SQLite database; nothing was changed")
    c = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=15, isolation_level=None)
    c.execute("PRAGMA busy_timeout=15000")
    return c


def _install_barrier(c: sqlite3.Connection) -> None:
    """(Re)create the writer barrier on every table: writes need `sf_writer() >= WRITER_VERSION` and no maintenance.

    Idempotent, and re-run after migrations because rebuilding a table drops its triggers."""
    c.execute("CREATE TABLE IF NOT EXISTS sf_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sf_writer_%'"
                             ).fetchall():
        c.execute(f'DROP TRIGGER "{name}"')
    for table in user_tables(c):
        if table == "sf_meta":
            continue  # maintenance state itself is written while the barrier is closed
        for op in ("INSERT", "UPDATE", "DELETE"):
            c.execute(f'CREATE TRIGGER "sf_writer_{table}_{op.lower()}" BEFORE {op} ON "{table}" BEGIN '
                      f"SELECT RAISE(ABORT, '{BARRIER_MESSAGE} {WRITER_VERSION}') WHERE sf_writer() < {WRITER_VERSION}; "
                      f"SELECT RAISE(ABORT, '{MAINTENANCE_MESSAGE}') WHERE EXISTS "
                      f"(SELECT 1 FROM sf_meta WHERE key = 'maintenance'); END")


def _remove_barrier(c: sqlite3.Connection) -> None:
    """Re-open a database to the release that wrote it (a migration that did not complete, a pre-migration copy)."""
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sf_writer_%'"
                             ).fetchall():
        c.execute(f'DROP TRIGGER "{name}"')


def foreign_objects(c: sqlite3.Connection) -> list[str]:
    """Triggers and views System Factory never creates: a database carrying them was not written by it."""
    return [f"{kind} {name}" for kind, name in c.execute(
        "SELECT type, name FROM sqlite_master WHERE (type = 'view') OR (type = 'trigger' AND name NOT LIKE"
        " 'sf_writer_%') ORDER BY name")]


def has_barrier(c: sqlite3.Connection) -> bool:
    actual = {tuple(r) for r in c.execute("SELECT tbl_name, name FROM sqlite_master WHERE type = 'trigger'")}
    required = {(t, f"sf_writer_{t}_{op}") for t in user_tables(c) if t != "sf_meta"
                for op in ("insert", "update", "delete")}
    return bool(required) and required <= actual


def _any_barrier(c: sqlite3.Connection) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sf_writer_%' LIMIT 1"
                     ).fetchone() is not None


# ---------------------------------------------------------------- inspection
def version(c: sqlite3.Connection) -> int:
    return int(c.execute("PRAGMA user_version").fetchone()[0])


def user_tables(c: sqlite3.Connection) -> list[str]:
    return [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                                    " ORDER BY name")]


def row_counts(c: sqlite3.Connection) -> dict[str, int]:
    return {t: int(c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in user_tables(c)}


def maintenance(c: sqlite3.Connection) -> str | None:
    if "sf_meta" not in user_tables(c):
        return None
    row = c.execute("SELECT value FROM sf_meta WHERE key = 'maintenance'").fetchone()
    return row[0] if row else None


def status(path: Path | str) -> dict:
    path = Path(path)
    with _closing(_read_only(path)) as c:
        v = version(c)
        applied = (c.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall()
                   if "schema_migrations" in user_tables(c) else [])
        return {"path": str(path), "version": v, "latest": LATEST, "pending": [m.version for m in MIGRATIONS
                                                                               if m.version > v],
                "applied": [{"version": a, "name": n, "applied_at": t} for a, n, t in applied],
                "integrity": c.execute("PRAGMA quick_check").fetchone()[0], "rows": row_counts(c),
                "writer_barrier": has_barrier(c), "maintenance": maintenance(c),
                "backups": backup_inventory(path)}


class _closing:
    def __init__(self, c: sqlite3.Connection):
        self.c = c

    def __enter__(self) -> sqlite3.Connection:
        return self.c

    def __exit__(self, *exc) -> None:
        self.c.close()


REQUIRED_V1_TABLES = frozenset({"issues", "workflows", "steps", "attempts", "events", "evidence", "approvals"})


def inspect_database(c: sqlite3.Connection, label: str) -> dict:
    """Prove that `c` is an intact System Factory database this code can adopt, or raise RestoreRefused."""
    try:
        check = c.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.DatabaseError as e:
        raise RestoreRefused(f"{label} cannot be read as a database ({e}); nothing was changed") from e
    if check != "ok":
        raise RestoreRefused(f"{label} failed integrity_check ({check}); nothing was changed")
    v = version(c)
    if v > LATEST:
        raise RestoreRefused(f"{label} has schema version {v}; this System Factory supports up to {LATEST}. "
                             "Nothing was changed (no downgrade)")
    tables = set(user_tables(c))
    missing = sorted(REQUIRED_V1_TABLES - tables)
    if missing:
        raise RestoreRefused(f"{label} is not a System Factory database (missing tables: {', '.join(missing)}); "
                             "nothing was changed")
    if v >= 1:
        if "schema_migrations" not in tables:
            raise RestoreRefused(f"{label} claims schema version {v} but has no migration history; nothing was changed")
        applied = dict(c.execute("SELECT version, name FROM schema_migrations").fetchall())
        expected = {m.version: m.name for m in MIGRATIONS if m.version <= v}
        if applied != expected:
            raise RestoreRefused(f"{label} has a migration history this System Factory did not write ({applied}); "
                                 "nothing was changed")
    violations = c.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise RestoreRefused(f"{label} has {len(violations)} foreign-key violation(s); nothing was changed")
    foreign = foreign_objects(c)
    if foreign:
        raise RestoreRefused(f"{label} contains schema objects System Factory never creates ({', '.join(foreign)}); "
                             "nothing was changed")
    return {"version": v, "rows": row_counts(c)}


# ---------------------------------------------------------------- backup and restore
def backup(path: Path | str, dest: Path | None = None, *, label: str = "manual") -> Path:
    """A consistent online copy (SQLite backup API), verified before it is returned. The copy is a closed,
    rollback-journal file, so it can later be inspected strictly read-only."""
    path = Path(path)
    if not path.is_file():
        raise MigrationError(f"there is no database at {path} to back up")
    with _closing(connect(path)) as src:
        src.execute("BEGIN")  # one read snapshot for the version, the row counts and the copied pages
        v = version(src)
        expected = row_counts(src)
        if dest is None:
            stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + f"-{uuid.uuid4().hex[:8]}"
            dest = path.parent / BACKUP_DIR / f"{path.stem}.v{v}.{label}.{stamp}{path.suffix or '.db'}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            raise MigrationError(f"backup target {dest} already exists")
        with _closing(sqlite3.connect(str(dest), isolation_level=None)) as out:
            src.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
        src.execute("COMMIT")
    verify_copy(dest, expected)
    return dest


def verify_copy(copy: Path, expected_rows: dict[str, int] | None = None) -> None:
    with _closing(_read_only(Path(copy))) as c:
        check = c.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise MigrationError(f"backup {copy} failed integrity_check: {check}")
        if expected_rows is not None and row_counts(c) != expected_rows:
            raise MigrationError(f"backup {copy} row counts differ from the source")


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve() or (a.exists() and b.exists() and os.path.samefile(a, b))
    except OSError:
        return False


def _phase(name: str) -> None:
    if _restore_phase is not None:
        _restore_phase(name)


def _lease_floor(path: Path) -> int:
    """The highest lease generation any owner of the current database may still hold."""
    if not path.is_file():
        return 0
    with _closing(_read_only(path)) as c:
        if "lease_generation" not in _columns(c, "workflows"):
            return 0
        return int(c.execute("SELECT COALESCE(MAX(lease_generation), 0) FROM workflows").fetchone()[0])


def active_leases(path: Path, now: float | None = None) -> list[dict]:
    """Workflows a live worker holds right now (an unexpired lease): restore must not pull the floor from under it."""
    if not path.is_file():
        return []
    with _closing(_read_only(path)) as c:
        return _live_leases(c, time.time() if now is None else now)


def _live_leases(c: sqlite3.Connection, now: float) -> list[dict]:
    if "lease_expires_at" not in _columns(c, "workflows"):
        return []
    rows = c.execute("SELECT id, lease_owner, lease_expires_at FROM workflows WHERE state = 'running' AND"
                     " lease_owner IS NOT NULL AND lease_expires_at > ?", (now,)).fetchall()
    return [{"workflow": r[0], "owner": r[1], "expires_at": r[2]} for r in rows]


def _layout_errors(c: sqlite3.Connection) -> list[str]:
    """Compare the migrated copy with a fresh schema, including the columns used by writes."""
    errors = []
    with _closing(sqlite3.connect(":memory:")) as reference:
        for migration in MIGRATIONS:
            migration.apply(reference)
        reference.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
                          "applied_at REAL NOT NULL, backup TEXT)")
        for table in user_tables(reference):
            info = f'PRAGMA table_info("{table}")'
            actual = {r[1]: tuple(r[2:]) for r in c.execute(info)}
            for row in reference.execute(info):
                if actual.get(row[1]) != tuple(row[2:]):
                    errors.append(f"{table}.{row[1]} missing or incompatible")
            fk = f'PRAGMA foreign_key_list("{table}")'
            if set(c.execute(fk)) != set(reference.execute(fk)):
                errors.append(f"{table} foreign keys differ")
    return errors


def _stage(src: Path, staged: Path, floor: int) -> dict:
    """Copy the verified source into a staging file, migrate it to LATEST and fence every lease: the destination is
    only touched once this copy has been proven complete."""
    with _closing(_read_only(src)) as s:
        s.execute("BEGIN")
        info = inspect_database(s, str(src))
        with _closing(sqlite3.connect(str(staged), isolation_level=None)) as out:
            s.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
        s.execute("COMMIT")
    verify_copy(staged, info["rows"])
    migrate(staged, backup_first=False)
    with _closing(connect(staged)) as c:
        c.execute("BEGIN IMMEDIATE")
        # a copy already at LATEST skipped every migration: prove it has everything they would have created
        problems = [p for m in MIGRATIONS if m.check for p in m.check(c)] + foreign_objects(c) + _layout_errors(c)
        if problems:
            c.execute("ROLLBACK")
            raise RestoreRefused(f"{src} is incomplete for schema {LATEST} ({'; '.join(problems)}); nothing was "
                                 "changed")
        _install_barrier(c)  # whatever the copy carried, the barrier is this code's own
        # Exercise the reservation write on the staging file only. Extra mandatory
        # columns and incompatible constraints can pass a column-presence check.
        c.execute("SAVEPOINT reservation_probe")
        try:
            c.execute("INSERT INTO ledger(call_id, workflow_id, status, reserved_tokens, reserved_microusd, "
                      "reserved_input_tokens, reserved_output_tokens, created_at) "
                      "SELECT ?, id, 'reserved', 2, 0, 1, 1, ? FROM workflows LIMIT 1",
                      (uuid.uuid4().hex, time.time()))
        except sqlite3.Error as exc:
            raise RestoreRefused(f"{src} cannot record a reservation: {exc}") from exc
        finally:
            c.execute("ROLLBACK TO reservation_probe")
            c.execute("RELEASE reservation_probe")
        top = max(floor, int(c.execute("SELECT COALESCE(MAX(lease_generation), 0) FROM workflows").fetchone()[0]))
        # every claim after the restore gets a generation above anything a pre-restore owner may hold
        c.execute("UPDATE workflows SET lease_generation = ?", (top + 1,))
        c.execute("UPDATE workflows SET lease_owner = NULL, lease_expires_at = 0 WHERE state = 'running'")
        stamp = {"restore_epoch": uuid.uuid4().hex, "restored_from": src.name, "restored_at": str(time.time()),
                 "maintenance": "restore in progress"}
        for key, value in stamp.items():
            c.execute("INSERT OR REPLACE INTO sf_meta(key, value) VALUES (?, ?)", (key, value))
        c.execute("COMMIT")
        rows = row_counts(c)
    return {**info, "staged_rows": rows, "generation": top + 1}


UNREADABLE_FLOOR = 2 ** 40  # lease floor when the current database cannot be read: above any generation in use
ORIGIN_KEY = "restore_origin"  # the destination's barrier state before the first hold, kept across interrupted runs
_DAMAGED_CODES = {11, 26}  # SQLITE_CORRUPT, SQLITE_NOTADB: the only errors that make a destination "damaged"


def _is_damage(e: BaseException) -> bool:
    """Corruption, not contention: a locked, busy, full or unreachable database is refused, never set aside (review
    of M2.1: `database is locked` is a DatabaseError too, and must not lead to a forced replacement)."""
    if not isinstance(e, sqlite3.DatabaseError):
        return False
    code = getattr(e, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xFF) in _DAMAGED_CODES
    text = str(e).lower()
    return "malformed" in text or "not a database" in text


def restore(backup_file: Path | str, path: Path | str, *, force: bool = False) -> Path:
    """Replace the database at `path` with a verified backup. Returns the verified copy of the previous database.

    Refused, with the destination untouched, when the source is missing, empty, not SQLite, not a System Factory
    database (or carries schema objects it never creates), newer than this code, incomplete for its version, has a
    foreign migration history, is the destination itself, or when a live worker still holds a lease (unless `force`).

    Order (review C1/H3): the destination is closed first, in one write transaction that re-checks the leases and
    sets the maintenance flag behind the writer barrier, so nothing can commit between the check, the copy of the
    previous database and the replacement. The source is then staged: copied, migrated, checked and fenced (every
    lease generation lifted above any pre-restore owner's) before the destination is replaced. Any failure puts the
    previous database back, with its own barrier state and any inherited hold. A destination that cannot be read is
    only replaced with `force`; its files are then set aside byte for byte.

    Stop every System Factory process using the database first.
    """
    src, dst = Path(backup_file), Path(path)
    if _same_file(src, dst):
        raise RestoreRefused(f"{src} is the database being restored; nothing was changed")
    with _closing(_read_only(src)) as c:
        inspect_database(c, str(src))  # cheap refusal before anything is touched
    stage_dir = dst.parent / BACKUP_DIR / "restore-staging"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged = stage_dir / f"{dst.stem}.staged.{uuid.uuid4().hex[:8]}{dst.suffix or '.db'}"
    held = _hold_destination(dst, force)  # None: there is no destination yet
    try:
        info = _stage(src, staged, held["floor"] if held else 0)
    except BaseException:
        _remove_db_files(staged)
        if held:
            _release_destination(dst, held)
        raise
    _phase("staged")
    aside = held["aside"] if held else None
    try:
        if held and held["damaged"]:
            _remove_db_files(dst)  # its bytes are kept aside; a page copy into a damaged file is not trusted
        with _closing(connect(staged)) as s, _closing(connect(dst)) as d:
            s.backup(d)  # page-level copy into the live file: consistent with its WAL, unlike a file copy
        _phase("copied")
        with _closing(connect(dst)) as d:
            got = inspect_database(d, str(dst))
            if got["version"] != LATEST or got["rows"] != info["staged_rows"]:
                raise MigrationError(f"restored database {dst} does not match the staged copy")
            d.execute("DELETE FROM sf_meta WHERE key IN ('maintenance', ?)", (ORIGIN_KEY,))  # barrier opens again
    except BaseException:
        try:
            _put_back(dst, held)
        except BaseException as e:
            raise MigrationError(f"restore failed and putting the previous database back failed too ({e}); the "
                                 f"previous database is preserved at {aside}") from e
        finally:
            _remove_db_files(staged)
        raise
    _remove_db_files(staged)
    return aside or dst


def _hold_destination(dst: Path, force: bool) -> dict | None:
    """Close the destination to every writer and keep a verified copy of it, as it was, before anything changes."""
    if not dst.is_file():
        return None
    try:
        with _closing(connect(dst)) as c:
            c.execute("BEGIN IMMEDIATE")  # no claim or decision can commit between this check and the flag
            try:
                had_barrier, had_meta = has_barrier(c), "sf_meta" in user_tables(c)
                preexisting = maintenance(c) is not None  # an earlier restore (or another tool) holds it already
                origin = _origin(c) if preexisting else None
                if origin is not None:  # an interrupted run recorded what the database was like before it
                    had_barrier, had_meta = origin["had_barrier"], origin["had_meta"]
                live = _live_leases(c, time.time())
                if live and not force:
                    raise RestoreRefused(f"workers still hold leases on {dst}: {live}. Stop them (or let the leases "
                                         "expire) first; nothing was changed")
                floor = (int(c.execute("SELECT COALESCE(MAX(lease_generation), 0) FROM workflows").fetchone()[0])
                         if "lease_generation" in _columns(c, "workflows") else 0)
                if not has_barrier(c):
                    _install_barrier(c)  # older writers of this database are stopped by the flag as well
                if origin is None:  # persisted with the flag: a killed run must not lose the original state
                    c.execute("INSERT OR REPLACE INTO sf_meta(key, value) VALUES (?, ?)",
                              (ORIGIN_KEY, json.dumps({"had_barrier": had_barrier, "had_meta": had_meta})))
                c.execute("INSERT OR REPLACE INTO sf_meta(key, value) VALUES ('maintenance', 'restore in progress')")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
    except sqlite3.DatabaseError as e:
        if not _is_damage(e):
            raise RestoreRefused(f"the current database {dst} is in use or unavailable ({e}); nothing was changed. "
                                 "Stop every System Factory process using it and try again") from e
        if not force:
            raise RestoreRefused(f"the current database {dst} cannot be read ({e}); nothing was changed. Re-run with "
                                 "--force to set its files aside unchanged and restore over it") from e
        return {"aside": _set_aside_raw(dst), "floor": UNREADABLE_FLOOR, "damaged": True}
    held: dict[str, Any] = {"floor": floor, "damaged": False, "had_barrier": had_barrier, "had_meta": had_meta,
                            "preexisting": preexisting}
    try:
        held["aside"] = _previous_copy(dst, held)
    except BaseException as e:
        _release_destination(dst, held)
        if not (force and _is_damage(e)):
            raise
        # damaged pages behind a readable header: with --force its files are kept aside byte for byte (review)
        return {"aside": _set_aside_raw(dst), "floor": UNREADABLE_FLOOR, "damaged": True}
    return held


def _origin(c: sqlite3.Connection) -> dict | None:
    row = c.execute("SELECT value FROM sf_meta WHERE key = ?", (ORIGIN_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row else None
    except ValueError:
        return None
    if isinstance(data, dict) and isinstance(data.get("had_barrier"), bool) and isinstance(data.get("had_meta"), bool):
        return data
    return None


def _previous_copy(dst: Path, held: dict) -> Path:
    """A verified copy of the destination exactly as it was before the hold (flag and added barrier removed)."""
    aside = backup(dst, label="before-restore")
    with _closing(connect(aside)) as a:
        a.execute("BEGIN IMMEDIATE")
        _unhold(a, {**held, "preexisting": False})  # the copy is the database as it was before any restore
        a.execute("COMMIT")
        a.execute("VACUUM")
    verify_copy(aside)
    return aside


def _unhold(c: sqlite3.Connection, held: dict) -> None:
    if held.get("preexisting"):
        return  # a flag this run did not set stays: the earlier restore it belongs to has not been verified
    if "sf_meta" in user_tables(c):
        c.execute("DELETE FROM sf_meta WHERE key IN ('maintenance', ?)", (ORIGIN_KEY,))
    if not held.get("had_barrier"):
        _remove_barrier(c)
        if not held.get("had_meta"):
            c.execute("DROP TABLE IF EXISTS sf_meta")


def _release_destination(dst: Path, held: dict) -> None:
    """Undo the hold on a destination that was never replaced."""
    if held.get("damaged"):
        return
    with _closing(connect(dst)) as c:
        c.execute("BEGIN IMMEDIATE")
        _unhold(c, held)
        c.execute("COMMIT")


def _put_back(dst: Path, held: dict | None) -> None:
    if held is None:
        _remove_db_files(dst)  # there was no database before: leave none
        return
    if held["damaged"]:  # the unreadable files go back exactly as they were
        _remove_db_files(dst)
        for suffix in ("", "-wal", "-shm", "-journal"):
            if Path(str(held["aside"]) + suffix).is_file():
                shutil.copyfile(str(held["aside"]) + suffix, str(dst) + suffix)
        return
    with _closing(_read_only(held["aside"])) as a, _closing(connect(dst)) as d:
        if not held["preexisting"]:
            a.backup(d)
            return
        # The operator's copy stays usable by the original release. Rebuild the inherited
        # hold separately so even a crash during rollback cannot expose an unverified image.
        with tempfile.TemporaryDirectory() as folder, _closing(connect(Path(folder) / "held.db")) as temp:
            a.backup(temp)
            _install_barrier(temp)
            origin = {k: held[k] for k in ("had_barrier", "had_meta")}
            temp.execute("INSERT OR REPLACE INTO sf_meta VALUES (?, ?)", (ORIGIN_KEY, json.dumps(origin)))
            temp.execute("INSERT OR REPLACE INTO sf_meta VALUES ('maintenance', 'restore in progress')")
            temp.backup(d)


def _set_aside_raw(dst: Path) -> Path:
    """Byte-for-byte copies of an unreadable database and its journal files (they may matter to a forensic look)."""
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + f"-{uuid.uuid4().hex[:8]}"
    base = dst.parent / BACKUP_DIR / f"{dst.stem}.unreadable.{stamp}{dst.suffix or '.db'}"
    base.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm", "-journal"):
        if Path(str(dst) + suffix).is_file():
            shutil.copyfile(str(dst) + suffix, str(base) + suffix)
    return base


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).unlink(missing_ok=True)
        except OSError:
            pass


# ---------------------------------------------------------------- retention (preview first; the owner sets the policy)
_BACKUP_NAME = re.compile(r"\.v(\d+)\.([\w-]+)\.(\d{8}T\d{6})-[0-9a-f]{8}\.")


def backup_inventory(path: Path | str) -> dict:
    folder = Path(path).parent / BACKUP_DIR
    files = sorted(folder.glob(f"{Path(path).stem}.v*.*")) if folder.is_dir() else []
    return {"directory": str(folder), "count": len(files), "bytes": sum(f.stat().st_size for f in files)}


def plan_prune(path: Path | str, *, keep: int, older_than_days: float | None = None,
               now: float | None = None) -> dict:
    """Which backups a pruning run would delete. Never deletes: the newest copy of every label (the last verified
    rollback set), any backup the current database's migration history names, and the newest `keep` overall."""
    path = Path(path)
    if keep < 1:
        raise ValueError("keep must be at least 1")
    folder = path.parent / BACKUP_DIR
    entries: list[dict[str, Any]] = []
    for f in sorted(folder.glob(f"{path.stem}.v*.*")) if folder.is_dir() else []:
        m = _BACKUP_NAME.search(f.name)
        if m:
            st = f.stat()
            entries.append({"file": f, "label": m.group(2), "stamp": m.group(3), "bytes": st.st_size,
                            "mtime": st.st_mtime, "order": (m.group(3), st.st_mtime_ns)})
    entries.sort(key=lambda e: e["order"], reverse=True)
    referenced: set[str] = set()
    if path.is_file():
        with _closing(_read_only(path)) as c:
            if "schema_migrations" in user_tables(c):
                referenced = {r[0] for r in c.execute("SELECT backup FROM schema_migrations WHERE backup IS NOT NULL")}
    protected: dict[str, str] = {}
    for e in entries:
        e["intact"] = _intact(e["file"])
        if not e["intact"]:  # never counted as a rollback copy, never deleted automatically: a human looks at it
            protected[e["file"].name] = "unreadable or damaged: kept for inspection, not a rollback copy"
    for e in [e for e in entries if e["intact"]][:keep]:  # damaged files are kept anyway and take no slot
        protected.setdefault(e["file"].name, f"among the newest {keep}")
    for e in entries:
        if e["file"].name in referenced:
            protected[e["file"].name] = "named by the migration history"
    for label in {e["label"] for e in entries}:
        newest = next((e for e in entries if e["label"] == label and e["intact"]), None)
        if newest is not None:  # the newest copy that verifies, not merely the newest file
            protected[newest["file"].name] = f"newest intact {label} backup (rollback set)"
    now = time.time() if now is None else now
    delete = [e for e in entries if e["file"].name not in protected
              and (older_than_days is None or now - e["mtime"] > older_than_days * 86400)]
    return {"keep": [{"file": n, "reason": r} for n, r in sorted(protected.items())],
            "delete": [{"file": e["file"].name, "bytes": e["bytes"]} for e in delete],
            "bytes_freed": sum(e["bytes"] for e in delete), "_paths": [e["file"] for e in delete]}


def _intact(f: Path) -> bool:
    try:
        with tempfile.TemporaryDirectory() as folder:
            staged = Path(folder) / "check.db"
            _stage(f, staged, 0)
        return True
    except (MigrationError, sqlite3.Error, OSError):
        return False


def prune(path: Path | str, *, keep: int, older_than_days: float | None = None) -> dict:
    plan = plan_prune(path, keep=keep, older_than_days=older_than_days)
    for f in plan.pop("_paths"):
        f.unlink()  # every candidate verified intact when the plan was made; damaged copies are never candidates
    return plan


WAL_SWITCH_SECONDS = 15.0


def _enable_wal(c: sqlite3.Connection) -> None:
    """Switching a rollback-journal database to WAL needs an exclusive lock and SQLite reports contention at once,
    without its busy handler: retry for a bounded time so concurrent first opens of a legacy file do not fail."""
    deadline = time.monotonic() + WAL_SWITCH_SECONDS
    while True:
        try:
            c.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


# ---------------------------------------------------------------- migrate
def migrate(path: Path | str, *, backup_first: bool = True) -> dict:
    """Bring the database to LATEST. Returns what was done. Raises before any write if the database is newer, or while
    an interrupted restore holds it in maintenance."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _closing(connect(path)) as c:
        start = version(c)  # read before anything is written, including the journal mode
        if start > LATEST:
            raise SchemaTooNew(f"database {path} has schema version {start}; this System Factory supports up to "
                               f"{LATEST}. Refusing to open it (no downgrade).")
        held = maintenance(c)
        if held:
            raise MaintenanceInProgress(f"database {path} is held for maintenance ({held}): a restore did not finish. "
                                        "Re-run `python -m systemfactory db restore` from the same backup.")
        _enable_wal(c)
        if start == LATEST:
            return {"from": start, "to": start, "applied": [], "backup": None}
        has_data = any(n for n in row_counts(c).values())
        if has_data and c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise MigrationError(f"database {path} failed quick_check; not migrating it")
    # the rollback copy is taken first, so it is exactly what the previous release wrote and can run on (review:
    # a barrier inside the pre-migration copy would lock that release out of its own rollback)
    backup_path = _pre_migration_copy(path) if has_data and backup_first else None
    installed = False
    if has_data:
        with _closing(connect(path)) as c:
            # close the database to older writers before the first migration: nothing they write can then fall
            # between the migrations (for example after the ledger takes over the usage counters)
            c.execute("BEGIN IMMEDIATE")
            installed = not _any_barrier(c)
            _install_barrier(c)
            c.execute("COMMIT")
    try:
        return _apply_migrations(path, start, backup_path)
    except BaseException:
        if installed:  # a barrier the database already had (or another process set) is never removed here
            _reopen_if_incomplete(path)
        raise


def _pre_migration_copy(path: Path) -> Path:
    copy = backup(path, label="pre-migration")
    with _closing(connect(copy)) as c:
        if _any_barrier(c):  # left by an earlier attempt that was killed before it could re-open the database
            _remove_barrier(c)
    verify_copy(copy)
    return copy


def _reopen_if_incomplete(path: Path) -> None:
    """A migration that did not reach LATEST leaves the database to the release that can still write it. Called only
    by the run that installed the barrier; one the database already carried is never removed."""
    try:
        with _closing(connect(path)) as c:
            c.execute("BEGIN IMMEDIATE")
            if version(c) < LATEST:
                _remove_barrier(c)
            c.execute("COMMIT")
    except sqlite3.Error:
        pass  # the original error is the one to report; the barrier then stays closed, which is the safe side


def _apply_migrations(path: Path, start: int, backup_path: Path | None) -> dict:
    applied = []
    with _closing(connect(path)) as c:
        c.execute("PRAGMA foreign_keys=OFF")  # ALTER/backfill only; restored to ON by every Store connection
        for m in MIGRATIONS:
            c.execute("BEGIN IMMEDIATE")
            try:
                if version(c) >= m.version:  # another process applied it meanwhile
                    c.execute("ROLLBACK")
                    continue
                fenced = _any_barrier(c)
                m.apply(c)
                c.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL, backup TEXT)""")
                c.execute("INSERT INTO schema_migrations(version, name, applied_at, backup) VALUES (?,?,?,?)",
                          (m.version, m.name, time.time(), backup_path.name if backup_path else None))
                c.execute(f"PRAGMA user_version = {m.version}")
                if m.version == LATEST or (fenced and not has_barrier(c)):
                    _install_barrier(c)  # rebuilt and new tables must be fenced before this commit
                problems = m.check(c) if m.check else []
                if problems:
                    raise MigrationError("postcondition failed: " + "; ".join(problems))
                if _before_commit is not None:
                    _before_commit(m.version)
                c.execute("COMMIT")
            except BaseException as e:
                c.execute("ROLLBACK")
                if isinstance(e, Exception):
                    raise MigrationError(f"migration {m.version} ({m.name}) failed and was rolled back: {e}. "
                                         f"The database stays at version {version(c)}"
                                         + (f"; a verified backup is at {backup_path}" if backup_path else "")) from e
                raise
            applied.append(m.version)
    return {"from": start, "to": LATEST, "applied": applied, "backup": str(backup_path) if backup_path else None}
