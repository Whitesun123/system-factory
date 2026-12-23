"""M2.1: numbered migrations, verified backups, interruption, retry and restore on a copied legacy database."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from systemfactory import migrations
from systemfactory.config import PROJECT_ROOT
from systemfactory.store import Store

from .legacy import LEGACY_STATES, load_legacy_db

LEGACY_TABLES = ["approvals", "attempts", "events", "evidence", "issues", "iterations", "llm_calls", "reviews", "steps",
                 "test_runs", "tool_calls", "workflows"]


@pytest.fixture
def legacy(tmp_path) -> Path:
    return load_legacy_db(tmp_path / "data" / "systemfactory.db", tmp_path / "data")


def _counts(path: Path) -> dict[str, int]:
    con = sqlite3.connect(path)
    try:
        return {t: n for t, n in migrations.row_counts(con).items() if t in LEGACY_TABLES}
    finally:
        con.close()


def _version(path: Path) -> int:
    con = sqlite3.connect(path)
    try:
        return migrations.version(con)
    finally:
        con.close()


def test_fresh_database_gets_every_numbered_migration_and_no_backup(tmp_path):
    store = Store(tmp_path / "new.db")
    st = migrations.status(store.path)
    assert st["version"] == migrations.LATEST and st["pending"] == []
    assert [a["version"] for a in st["applied"]] == list(range(1, migrations.LATEST + 1))
    assert store.migration["backup"] is None and not (tmp_path / migrations.BACKUP_DIR).exists()
    assert Store(tmp_path / "new.db").migration["applied"] == []  # idempotent reopen


def test_legacy_database_is_backed_up_then_migrated_without_losing_rows(legacy):
    before = _counts(legacy)
    assert _version(legacy) == 0 and before["workflows"] == 5
    store = Store(legacy)
    backup = Path(store.migration["backup"])
    assert store.migration["from"] == 0 and store.migration["applied"] == list(range(1, migrations.LATEST + 1))
    assert backup.parent.name == migrations.BACKUP_DIR and _version(backup) == 0 and _counts(backup) == before
    assert _counts(legacy) == before
    for wf_id, state in LEGACY_STATES.items():
        wf = store.workflow(wf_id)
        assert wf["state"] == state and wf["lease_generation"] == 0 and wf["decision_version"] == 0
        opening = wf["usage"]["opening_balance"]  # legacy counters preserved as the ledger's opening balance
        assert opening["llm_tokens"] == wf["usage"]["llm_tokens"] and opening["cost_usd"] == wf["usage"]["cost_usd"]
    assert [a["decision"] for a in store.get_approvals(1)] == ["approved"]


def test_failed_migration_rolls_back_and_a_retry_completes(legacy, monkeypatch):
    def boom(version: int) -> None:
        if version == 3:
            raise RuntimeError("simulated failure inside migration 3")
    monkeypatch.setattr(migrations, "_before_commit", boom)
    with pytest.raises(migrations.MigrationError, match="stays at version 2") as err:
        Store(legacy)
    assert "verified backup" in str(err.value)
    con = sqlite3.connect(legacy)
    assert "ledger" not in migrations.user_tables(con) and migrations.version(con) == 2
    con.close()
    monkeypatch.setattr(migrations, "_before_commit", None)
    store = Store(legacy)
    assert store.migration["from"] == 2 and store.migration["applied"] == list(range(3, migrations.LATEST + 1))


KILL_SCRIPT = """
import os, sys
sys.path.insert(0, sys.argv[2])
from systemfactory import migrations
def die(version):
    if version == int(sys.argv[3]):
        os._exit(9)  # the process dies with the migration's transaction open: no rollback code runs
migrations._before_commit = die
migrations.migrate(sys.argv[1])
"""


@pytest.mark.parametrize("killed_at", [1, 4])
def test_process_killed_mid_migration_leaves_the_previous_version_intact(legacy, killed_at):
    before = _counts(legacy)
    proc = subprocess.run([sys.executable, "-c", KILL_SCRIPT, str(legacy), str(PROJECT_ROOT), str(killed_at)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 9, proc.stderr
    assert _version(legacy) == killed_at - 1 and _counts(legacy) == before
    con = sqlite3.connect(legacy)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    store = Store(legacy)  # retry
    assert store.migration["applied"] == list(range(killed_at, migrations.LATEST + 1))
    assert [w["id"] for w in store.list_workflows()] == [5, 4, 3, 2, 1]


def test_database_from_a_newer_release_is_refused_untouched(tmp_path):
    path = tmp_path / "future.db"
    Store(path)
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    con.close()
    raw = path.read_bytes()
    with pytest.raises(migrations.SchemaTooNew, match="no downgrade"):
        Store(path)
    assert path.read_bytes() == raw


def test_restore_rehearsal_returns_the_exact_legacy_database_and_it_migrates_again(legacy):
    original = _counts(legacy)
    store = Store(legacy)
    store.log(1, "written after the migration")
    store.create_workflow("t", "b", "/r")
    aside = migrations.restore(store.migration["backup"], legacy)
    assert aside.name.startswith(legacy.stem) and "before-restore" in aside.name and _counts(aside) != original
    # M2 remediation (C1): the backup is staged and migrated before the destination is touched, so the restored file
    # is already current; every legacy row is back and the rows written after the backup are gone
    restored = _counts(legacy)
    assert _version(legacy) == migrations.LATEST and {t: restored[t] for t in original} == original
    again = Store(legacy)
    assert again.migration["applied"] == [] and len(again.list_workflows()) == 5


def test_restore_refuses_a_corrupt_backup(legacy, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"SQLite format 3\x00" + b"\x00" * 200)
    with pytest.raises((migrations.MigrationError, sqlite3.DatabaseError)):
        migrations.restore(bad, legacy)
    assert _version(legacy) == 0 and _counts(legacy)["workflows"] == 5


def test_concurrent_first_opens_apply_each_migration_once(legacy):
    errors: list[BaseException] = []

    def open_store() -> None:
        try:
            Store(legacy)
        except BaseException as e:  # noqa: BLE001  surfaced below
            errors.append(e)
    threads = [threading.Thread(target=open_store) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    st = migrations.status(legacy)
    assert [a["version"] for a in st["applied"]] == list(range(1, migrations.LATEST + 1))
    assert st["integrity"] == "ok"


def test_cli_db_status_backup_and_guarded_restore(legacy, monkeypatch, capsys):
    from systemfactory import cli
    monkeypatch.setenv("SF_DATA_DIR", str(legacy.parent))
    monkeypatch.setattr("systemfactory.config.Settings.db_path", property(lambda self: legacy))
    cli.main(["db", "status"])
    assert '"version": 0' in capsys.readouterr().out and _version(legacy) == 0  # status never migrates
    cli.main(["db", "backup"])
    made = capsys.readouterr().out.split("written to ")[1].strip()
    with pytest.raises(SystemExit, match="--yes"):
        cli.main(["db", "restore", "--from", made])
    Store(legacy)
    cli.main(["db", "restore", "--from", made, "--yes"])
    # restored as staged: migrated to the current schema and fenced before the destination was replaced (C1)
    assert _version(legacy) == migrations.LATEST and "previous database was saved" in capsys.readouterr().out
    assert _counts(legacy)["workflows"] == 5
