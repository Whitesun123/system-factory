"""M2 remediation, storage (review C1, H3, M2): restore safety, the writer barrier, restore fencing, schema drift,
unique call ids and backup retention. Every database here is a disposable copy under the test's own directory."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import textwrap
import time
from pathlib import Path

import pytest

from systemfactory import migrations
from systemfactory.config import PROJECT_ROOT
from systemfactory.ledger import Ledger
from systemfactory.store import LeaseLost, Store

from ..history import current
from .legacy import load_legacy_db

BASELINE_RELEASE = current("458d50b")
V1_TABLES = ("approvals", "attempts", "events", "evidence", "issues", "steps", "workflows")


def _refused(excinfo) -> None:
    """Refusals are `RestoreRefused` (a MigrationError): checked by name so the same test also runs, and fails on
    behaviour, against the pre-remediation tree."""
    assert type(excinfo.value).__name__ == "RestoreRefused", repr(excinfo.value)


@pytest.fixture
def legacy(tmp_path) -> Path:
    return load_legacy_db(tmp_path / "data" / "systemfactory.db", tmp_path / "data")


@pytest.fixture
def live(tmp_path) -> Store:
    """A current database with rows: the destination a restore must never damage."""
    store = Store(tmp_path / "live" / "systemfactory.db")
    wf = store.create_workflow("keep me", "body", "/repo")
    store.log(wf, "a row the refused restore must not touch")
    return store


def _content(path: Path) -> str:
    """A digest of the database's logical content (schema and rows), read without writing anything."""
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return hashlib.sha256("\n".join(con.iterdump()).encode()).hexdigest()
    finally:
        con.close()


def _db(path: Path, sql: str, *, user_version: int | None = None) -> Path:
    con = sqlite3.connect(path)
    con.executescript(sql)
    if user_version is not None:
        con.execute(f"PRAGMA user_version = {user_version}")
    con.commit()
    con.close()
    return path


# ---- C1: invalid sources leave the destination untouched ------------------------------------------------------------
def _bad_sources(tmp_path: Path, live: Store) -> dict[str, Path]:
    v1_tables = "".join(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY);" for t in V1_TABLES)
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"SQLite format 3\x00" + b"\x00" * 200)
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    text = tmp_path / "notes.txt"
    text.write_text("not a database", encoding="utf-8")
    foreign = _db(tmp_path / "foreign-history.db", v1_tables + "CREATE TABLE schema_migrations(version INTEGER PRIMARY"
                  " KEY, name TEXT, applied_at REAL, backup TEXT); INSERT INTO schema_migrations VALUES (1,'other',0,"
                  "NULL);", user_version=1)
    return {"missing": tmp_path / "does-not-exist.db", "empty": empty, "not sqlite": text, "corrupt": corrupt,
            "unrelated": _db(tmp_path / "unrelated.db", "CREATE TABLE notes(id INTEGER PRIMARY KEY, body TEXT);"),
            "future": _db(tmp_path / "future.db", v1_tables, user_version=migrations.LATEST + 1),
            "foreign history": foreign, "itself": Path(live.path)}


@pytest.mark.parametrize("case", ["missing", "empty", "not sqlite", "corrupt", "unrelated", "future",
                                  "foreign history", "itself"])
def test_restore_refuses_an_invalid_source_and_changes_nothing(tmp_path, live, case):
    source = _bad_sources(tmp_path, live)[case]
    before = _content(Path(live.path))
    with pytest.raises(migrations.MigrationError) as refused:
        migrations.restore(source, live.path)
    _refused(refused)
    assert _content(Path(live.path)) == before
    assert len(live.list_workflows()) == 1
    if case == "missing":
        assert not source.exists()  # opening it did not create an empty database


def test_valid_legacy_restore_keeps_every_row_identity_decision_and_balance(legacy, tmp_path):
    original = sqlite3.connect(legacy)
    rows = {t: original.execute(f"SELECT * FROM {t} ORDER BY id").fetchall()
            for t in ("workflows", "approvals", "steps", "events", "evidence")}
    original.close()
    store = Store(legacy)  # migrates, keeping a verified backup of the v1 file
    store.create_workflow("written after the backup", "b", "/r")
    migrations.restore(store.migration["backup"], legacy)
    restored = Store(legacy)
    con = sqlite3.connect(Path(legacy).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for t, before in rows.items():
            ids = [r[0] for r in con.execute(f"SELECT id FROM {t} ORDER BY id")]
            assert ids == [r[0] for r in before], t
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        con.close()
    assert [a["decision"] for a in restored.get_approvals(1)] == ["approved"]
    assert all("opening_balance" in w["usage"] for w in restored.list_workflows())


def test_an_interrupted_restore_holds_the_database_until_it_is_rerun(live, tmp_path):
    source = migrations.backup(live.path)
    live.create_workflow("written after the backup", "b", "/r")
    script = textwrap.dedent(f"""
        import os
        from systemfactory import migrations
        migrations._restore_phase = lambda phase: os._exit(3) if phase == "copied" else None
        migrations.restore({str(source)!r}, {str(live.path)!r})
    """)
    killed = subprocess.run([sys.executable, "-c", script], cwd=PROJECT_ROOT, capture_output=True, text=True,
                            timeout=120)
    assert killed.returncode == 3, killed.stderr
    with pytest.raises(migrations.MigrationError, match="maintenance"):
        Store(live.path)  # a half-finished restore is never opened for work
    with pytest.raises(migrations.MigrationError, match="maintenance"):
        live.create_workflow("a writer that was already running", "b", "/r")  # the barrier refuses it
    migrations.restore(source, live.path)
    assert [w["issue_title"] for w in Store(live.path).list_workflows()] == ["keep me"]


def test_a_failure_after_the_copy_puts_the_previous_database_back(live, tmp_path, monkeypatch):
    source = migrations.backup(live.path)
    live.create_workflow("must survive the failed restore", "b", "/r")
    before = _content(Path(live.path))

    def fail(phase: str) -> None:
        if phase == "copied":
            raise OSError("disk full while verifying")
    monkeypatch.setattr(migrations, "_restore_phase", fail, raising=False)
    with pytest.raises(OSError):
        migrations.restore(source, live.path)
    assert _content(Path(live.path)) == before


# ---- H3: restore fences every lease issued before it ------------------------------------------------------------------
def test_restore_refuses_live_leases_and_fences_every_pre_restore_owner(tmp_path):
    store = Store(tmp_path / "data" / "systemfactory.db")
    wf = store.create_workflow("t", "b", "/r")
    first = store.claim_next_lease("worker-a")
    snapshot = migrations.backup(store.path)  # taken while worker-a held generation 1
    store.update_workflow(wf, lease_expires_at=time.time() - 1)
    store.recover_stale()
    second = store.claim_next_lease("worker-a")  # the same owner name, a later generation
    assert (first.generation, second.generation) == (1, 2)
    with pytest.raises(migrations.MigrationError, match="leases") as refused:
        migrations.restore(snapshot, store.path)  # a live worker still owns workflow 1
    _refused(refused)
    migrations.restore(snapshot, store.path, force=True)
    for lease in (first, second):
        assert not store.renew(lease)
        with store.bound(lease), pytest.raises(LeaseLost):
            store.log(wf, "a pre-restore owner writes")
    assert store.recover_stale() == [wf]  # the restored RUNNING row is recovered, not left to a ghost owner
    third = store.claim_next_lease("worker-a")
    assert third.generation > second.generation


# ---- H3: older writers cannot write to a migrated database ------------------------------------------------------------
def _baseline_package(tmp_path: Path) -> Path:
    repo = os.environ.get("SF_RELEASE_REPO") or str(PROJECT_ROOT)  # where the release history lives
    try:
        archive = subprocess.run(["git", "-C", repo, "archive", BASELINE_RELEASE, "systemfactory"],
                                 capture_output=True, timeout=60)
    except OSError as e:
        pytest.skip(f"git unavailable: {e}")
    if archive.returncode != 0:
        pytest.skip(f"release {BASELINE_RELEASE} is not in this checkout's history")
    out = tmp_path / "release-458d50b"
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(out, filter="data")
    return out


def _old_writer(package: Path, db: Path, code: str) -> subprocess.CompletedProcess:
    script = "from systemfactory.store import Store\n" f"s = Store({str(db)!r})\n" + code
    return subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(package)!r})\n" + script],
                          cwd=package, capture_output=True, text=True, timeout=120)


def test_the_real_baseline_writer_is_refused_by_a_migrated_database(legacy, tmp_path):
    package = _baseline_package(tmp_path)
    before = _old_writer(package, legacy, "s.add_usage(1, llm_tokens=20, cost_usd=0.1)")
    assert before.returncode == 0, before.stderr  # the release still writes its own, unmigrated database
    store = Store(legacy)
    committed = Ledger(store).committed(1)
    after = _old_writer(package, legacy, "s.add_usage(1, llm_tokens=70, cost_usd=0.1)")
    assert after.returncode != 0 and "sf_writer" in after.stderr
    assert Ledger(store).committed(1) == committed and store.workflow(1)["usage"]["llm_tokens"] == \
        store.workflow(1)["usage"]["opening_balance"]["llm_tokens"]
    read = _old_writer(package, legacy, "print(len(s.list_workflows()))")
    assert read.returncode == 0 and read.stdout.strip() == "5"  # old readers keep working


def test_the_barrier_is_closed_before_the_first_migration_runs(legacy, monkeypatch):
    seen: list[list[str]] = []

    def committed_triggers(version: int) -> None:
        if version == 1:  # another connection sees only what was committed before migration 1
            con = sqlite3.connect(Path(legacy).resolve().as_uri() + "?mode=ro", uri=True)
            try:
                seen.append([r[0] for r in con.execute("SELECT tbl_name FROM sqlite_master WHERE type = 'trigger'"
                                                       " AND name LIKE 'sf_writer_%'")])
            finally:
                con.close()
    monkeypatch.setattr(migrations, "_before_commit", committed_triggers)
    Store(legacy)
    assert seen and "workflows" in seen[0]  # older writers were locked out before any data was transformed


def test_spend_written_outside_the_ledger_joins_the_opening_balance(tmp_path):
    store = Store(tmp_path / "x.db")
    wf = store.create_workflow("t", "b", "/r")
    store.add_usage(wf, llm_tokens=70, cost_usd=0.1)  # what an older writer did after migration 3
    assert Ledger(store).committed(wf).tokens == 0  # the disagreement the review reproduced
    con = migrations.connect(store.path)
    try:
        con.row_factory = sqlite3.Row
        con.execute("BEGIN IMMEDIATE")
        migrations._reconcile_unledgered_usage(con)  # part of migration 7
        con.execute("COMMIT")
    finally:
        con.close()
    committed = Ledger(store).committed(wf)
    assert (committed.tokens, committed.microusd) == (70, 100_000)
    assert store.workflow(wf)["usage"]["opening_balance"]["unledgered"]["llm_tokens"] == 70


# ---- M2: schema drift, unique call ids, retention ---------------------------------------------------------------------
def test_a_differently_spelled_legacy_schema_still_gets_nullable_review_usage(tmp_path):
    sql = (Path(__file__).parent / "fixtures" / "legacy_v1_458d50b.sql").read_text(encoding="utf-8")
    sql = sql.replace("input_tokens INTEGER NOT NULL DEFAULT 0", "input_tokens integer not null default 0", 1)
    assert "input_tokens integer not null default 0" in sql
    db = tmp_path / "data" / "variant.db"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.executescript(sql.replace("/legacy-data", (tmp_path / "data").as_posix()))
    con.close()
    Store(db)
    con = sqlite3.connect(db)
    notnull = {r[1]: r[3] for r in con.execute("PRAGMA table_info(reviews)")}
    con.close()
    assert (notnull["input_tokens"], notnull["output_tokens"], notnull["cost_usd"]) == (0, 0, 0)


def test_one_call_id_can_name_only_one_call_row(tmp_path):
    store = Store(tmp_path / "x.db")
    wf = store.create_workflow("t", "b", "/r")
    rec = {"workflow_id": wf, "step": "coding", "role": "coding", "provider": "p", "execution": "real-local",
           "model": "m", "status": "ok", "started_at": 0.0, "call_id": "same"}
    store.add_llm_call(rec)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_llm_call(rec)


def test_pruning_is_previewed_and_keeps_the_rollback_set(live, tmp_path, capsys, monkeypatch):
    made = [migrations.backup(live.path, label=label) for label in ("manual", "manual", "manual", "before-restore")]
    plan = migrations.plan_prune(live.path, keep=1)
    deleted = {d["file"] for d in plan["delete"]}
    assert deleted == {made[0].name, made[1].name}  # the newest manual and the newest before-restore stay
    assert all(f.exists() for f in made)  # planning deleted nothing
    from systemfactory import cli
    monkeypatch.setattr("systemfactory.config.Settings.db_path", property(lambda self: Path(live.path)))
    with pytest.raises(SystemExit, match="--keep"):
        cli.main(["db", "prune"])
    cli.main(["db", "prune", "--keep", "1"])
    assert "nothing deleted" in capsys.readouterr().out and all(f.exists() for f in made)
    cli.main(["db", "prune", "--keep", "1", "--yes"])
    assert [f.exists() for f in made] == [False, False, True, True]


def test_status_reports_barrier_maintenance_and_backup_space(live):
    migrations.backup(live.path)
    st = migrations.status(live.path)
    assert st["writer_barrier"] is True and st["maintenance"] is None
    assert st["backups"]["count"] == 1 and st["backups"]["bytes"] > 0


def test_copying_a_database_file_is_not_how_restore_works(live, tmp_path):
    """Guard against a regression to a byte copy: the restored file must be a staged, fenced database."""
    source = migrations.backup(live.path)
    copy = tmp_path / "copy.db"
    shutil.copyfile(source, copy)
    migrations.restore(copy, live.path)
    con = sqlite3.connect(Path(live.path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        meta = dict(con.execute("SELECT key, value FROM sf_meta"))
    finally:
        con.close()
    assert meta["restored_from"] == "copy.db" and "maintenance" not in meta and meta["restore_epoch"]


# ---- second independent review of the remediation: rollback, restore holds and damaged or tampered files -------------
def test_the_old_release_keeps_writing_after_a_failed_migration_and_on_its_rollback_copy(legacy, tmp_path,
                                                                                          monkeypatch):
    package = _baseline_package(tmp_path)

    def fail(version: int) -> None:
        if version == 3:
            raise RuntimeError("injected failure")
    monkeypatch.setattr(migrations, "_before_commit", fail)
    with pytest.raises(migrations.MigrationError, match="injected"):
        Store(legacy)
    wrote = _old_writer(package, legacy, "s.add_usage(1, llm_tokens=5, cost_usd=0.01)")
    assert wrote.returncode == 0, wrote.stderr  # the release that wrote the database can still write it
    monkeypatch.setattr(migrations, "_before_commit", None)
    Store(legacy)  # the retried migration completes
    con = sqlite3.connect(Path(legacy).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        name = con.execute("SELECT backup FROM schema_migrations WHERE backup IS NOT NULL ORDER BY version DESC"
                           ).fetchone()[0]
    finally:
        con.close()
    rollback = tmp_path / "rollback.db"
    shutil.copyfile(Path(legacy).parent / migrations.BACKUP_DIR / name, rollback)
    wrote = _old_writer(package, rollback, "s.add_usage(1, llm_tokens=5, cost_usd=0.01)")
    assert wrote.returncode == 0, wrote.stderr  # the pre-migration copy is a working rollback for that release


def test_nothing_commits_while_a_restore_holds_the_destination(live, monkeypatch):
    before = _content(live.path)
    source = migrations.backup(live.path)
    blocked: list[str] = []

    def write_during(phase: str) -> None:
        if phase == "staged":
            try:
                live.log(1, "a write between the lease check and the replacement")
            except Exception as e:  # noqa: BLE001  the barrier's refusal, whatever exception class carries it
                blocked.append(str(e))
    monkeypatch.setattr(migrations, "_restore_phase", write_during)
    aside = migrations.restore(source, live.path)
    assert blocked and "maintenance" in blocked[0].lower()
    assert _content(aside) == before  # the previous database exactly as it was: no flag, same barrier


def test_a_refused_staging_releases_the_destination(live, tmp_path):
    before = _content(live.path)
    tampered = tmp_path / "no-ledger.db"
    shutil.copyfile(migrations.backup(live.path), tampered)
    con = sqlite3.connect(tampered)
    con.execute("DROP TABLE ledger_resolutions")
    con.commit()
    con.close()
    with pytest.raises(migrations.MigrationError) as refused:
        migrations.restore(tampered, live.path)
    _refused(refused)
    assert _content(live.path) == before
    live.log(1, "the destination is writable again")


@pytest.mark.parametrize("tamper", ["DROP INDEX idx_llm_calls_call_id",
                                    "CREATE TRIGGER approve_all AFTER INSERT ON events BEGIN SELECT 1; END",
                                    "CREATE VIEW v AS SELECT 1"])
def test_a_latest_backup_that_is_incomplete_or_carries_foreign_objects_is_refused(live, tmp_path, tamper):
    before = _content(live.path)
    copy = tmp_path / "tampered.db"
    shutil.copyfile(migrations.backup(live.path), copy)
    con = sqlite3.connect(copy)
    con.execute(tamper)
    con.commit()
    con.close()
    with pytest.raises(migrations.MigrationError) as refused:
        migrations.restore(copy, live.path)
    _refused(refused)
    assert _content(live.path) == before


def test_a_backup_without_the_barrier_is_restored_with_it(live, tmp_path):
    copy = tmp_path / "no-barrier.db"
    shutil.copyfile(migrations.backup(live.path), copy)
    con = sqlite3.connect(copy)
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
        con.execute(f'DROP TRIGGER "{name}"')
    con.commit()
    con.close()
    migrations.restore(copy, live.path)
    assert migrations.status(live.path)["writer_barrier"] is True


def test_an_unreadable_current_database_is_replaced_only_with_force(live, tmp_path):
    source = migrations.backup(live.path)
    db = Path(live.path)
    for suffix in ("-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    garbage = b"SQLite format 3\x00" + os.urandom(4096)
    db.write_bytes(garbage)
    with pytest.raises(migrations.MigrationError) as refused:
        migrations.restore(source, db)
    _refused(refused)
    assert db.read_bytes() == garbage
    aside = migrations.restore(source, db, force=True)
    assert aside.read_bytes() == garbage  # the damaged file is kept byte for byte
    assert migrations.status(db)["integrity"] == "ok" and Store(db).workflow(1)["issue_title"] == "keep me"


def test_pruning_never_deletes_the_last_intact_copy_or_stops_at_a_damaged_one(live):
    made = [migrations.backup(live.path, label="manual") for _ in range(4)]
    made[1].write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)  # a damaged deletion candidate
    made[3].write_bytes(b"not a database")  # the newest manual copy is damaged
    plan = migrations.plan_prune(live.path, keep=1)
    kept = {k["file"]: k["reason"] for k in plan["keep"]}
    assert made[2].name in kept and "intact" in kept[made[2].name]  # the newest copy that verifies
    assert "unreadable" in kept[made[1].name] and "unreadable" in kept[made[3].name]
    result = migrations.prune(live.path, keep=1)
    assert [f.exists() for f in made] == [False, True, True, True] and result["delete"]
