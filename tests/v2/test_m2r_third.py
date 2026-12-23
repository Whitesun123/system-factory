"""M2.1 remediation, third pass: findings of the focused review of the second-pass corrections.

Every database is a disposable copy under the test's own directory; reviewers are synthetic adapters. Offline only:
no model is loaded and no provider is called."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from systemfactory import migrations, review_spend
from systemfactory.config import PROJECT_ROOT
from systemfactory.ledger import Ledger
from systemfactory.redaction import redact, redact_obj
from systemfactory.statemachine import WF
from systemfactory.store import Store

from ..conftest import run_all, submit_sample
from .legacy import load_legacy_db
from .test_m2r_spend import APPROVE, bounded  # noqa: F401  (fixture)
from .test_m2r_storage import _content


@pytest.fixture
def live(tmp_path) -> Store:
    store = Store(tmp_path / "live" / "systemfactory.db")
    wf = store.create_workflow("keep me", "body", "/repo")
    store.log(wf, "a row the refused restore must not touch")
    return store


# ---------------------------------------------------------------- restore: contention is not damage
def test_a_locked_destination_is_refused_even_with_force_and_kept(live, monkeypatch):
    source = migrations.backup(live.path)
    live.create_workflow("written after the backup", "b", "/r")
    before = _content(Path(live.path))
    real = migrations.connect

    def quick(path):  # the default busy timeout is 15 s; the outcome is the same, only sooner
        c = real(path)
        c.execute("PRAGMA busy_timeout=200")
        return c
    monkeypatch.setattr(migrations, "connect", quick)
    holder = sqlite3.connect(live.path, isolation_level=None)
    migrations.register_writer(holder)
    holder.execute("BEGIN IMMEDIATE")  # another process is writing
    try:
        with pytest.raises(migrations.RestoreRefused, match="in use or unavailable"):
            migrations.restore(source, live.path, force=True)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert _content(Path(live.path)) == before  # not set aside, not replaced
    assert not list((Path(live.path).parent / migrations.BACKUP_DIR).glob("*.unreadable.*"))


# ---------------------------------------------------------------- restore: an interrupted run keeps the origin
def _kill_restore_at(phase: str, source: Path, db: Path) -> None:
    script = textwrap.dedent(f"""
        import os
        from systemfactory import migrations
        migrations._restore_phase = lambda phase: os._exit(3) if phase == {phase!r} else None
        migrations.restore({str(source)!r}, {str(db)!r})
    """)
    killed = subprocess.run([sys.executable, "-c", script], cwd=PROJECT_ROOT, capture_output=True, text=True,
                            timeout=120)
    assert killed.returncode == 3, killed.stderr


def test_a_rerun_restore_keeps_the_original_barrier_state_and_never_clears_a_flag_it_did_not_set(tmp_path):
    db = load_legacy_db(tmp_path / "data" / "systemfactory.db", tmp_path / "data")  # v1: no barrier, no sf_meta
    source = migrations.backup(db, label="manual")
    _kill_restore_at("staged", source, db)  # held, flag set, barrier added: then the process dies
    # a re-run that is refused while staging leaves the earlier run's flag in place: that restore is not verified
    bad = tmp_path / "bad.db"
    sqlite3.connect(bad).close()
    bad.write_bytes(b"not a database at all")
    with pytest.raises(migrations.MigrationError):
        migrations.restore(bad, db)
    with sqlite3.connect(db) as c:
        assert migrations.maintenance(c) == "restore in progress"
    with pytest.raises(migrations.MigrationError, match="maintenance"):
        Store(db)
    # the completed re-run sets aside the database as it was before the first run: no barrier v1 never had
    aside = migrations.restore(source, db)
    with sqlite3.connect(aside) as c:
        assert not migrations.has_barrier(c) and "sf_meta" not in migrations.user_tables(c)
    with sqlite3.connect(db) as c:
        assert migrations.maintenance(c) is None
        assert c.execute("SELECT COUNT(*) FROM sf_meta WHERE key = ?", (migrations.ORIGIN_KEY,)).fetchone()[0] == 0


# ---------------------------------------------------------------- restore: page damage behind a readable header
def _damage_pages(db: Path) -> None:
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=DELETE")
    con.close()
    data = bytearray(db.read_bytes())
    page = int.from_bytes(data[16:18], "big") or 65536
    for p in range(2, len(data) // page):  # every page but the header page: b-tree pages become garbage
        start = p * page
        data[start:start + 64] = b"\xff" * 64
    db.write_bytes(bytes(data))


def test_force_sets_aside_a_destination_damaged_behind_a_readable_header(live):
    for i in range(200):
        live.log(1, f"filler row {i} " + "x" * 200)
    source = migrations.backup(live.path)
    db = Path(live.path)
    _damage_pages(db)
    damaged = db.read_bytes()
    with pytest.raises(migrations.MigrationError):
        migrations.restore(source, db)  # without --force: refused and untouched
    assert db.read_bytes() == damaged
    aside = migrations.restore(source, db, force=True)
    assert aside.read_bytes() == damaged  # its bytes are kept for inspection
    assert migrations.status(db)["integrity"] == "ok" and Store(db).workflow(1)["issue_title"] == "keep me"


# ---------------------------------------------------------------- retention: damaged files take no slot
def test_damaged_backups_do_not_use_up_the_keep_slots(live):
    made = [migrations.backup(live.path, label="manual") for _ in range(4)]
    made[3].write_bytes(b"not a database")  # the newest file is damaged
    plan = migrations.plan_prune(live.path, keep=2)
    kept = {k["file"] for k in plan["keep"]}
    assert {made[1].name, made[2].name, made[3].name} <= kept  # the two newest intact copies, and the damaged one
    assert [d["file"] for d in plan["delete"]] == [made[0].name]


# ---------------------------------------------------------------- redaction: linear, and never hides code
@pytest.mark.parametrize("hostile", ["a-" * 20000, "a.a." * 10000, ("token=" + "a" * 600 + " ") * 60,
                                     '"' + "a\\" * 20000, "x://" * 10000],
                         ids=["dashes", "dots", "long-values", "escapes", "schemes"])
def test_redaction_stays_fast_on_adversarial_output(hostile):
    start = time.perf_counter()
    redact(hostile)
    redact(hostile, code=True)
    assert time.perf_counter() - start < 1.0  # was 8 s and more on 20 000 characters


@pytest.mark.parametrize("line", ["secret = x if y else eval(p)", "if token == expected:", "token != other",
                                  "api_key = load_key()", "password_ok = check(password)"])
def test_code_mode_never_rewrites_expressions(line):
    assert redact(line, code=True) == line
    assert redact_obj({"diff": f"+    {line}\n"}) == {"diff": f"+    {line}\n"}


@pytest.mark.parametrize("text", ["clientSecret=abc123", "dbPassword=abc123", "SECRET_KEY_BASE=abc123",
                                  "PASSWORD_1=abc123", "https://tok123@host/x", "redis://:pw123@host",
                                  "https://u:p@ss123@host/x", 'api_key: "ab\\"cd123"'])
def test_formerly_missed_secret_forms_are_redacted(text):
    out = redact(text)
    assert "123" not in out and "<redacted" in out, out


def test_code_mode_still_withholds_literal_and_environment_secrets():
    diff = '+DB_PASSWORD=hunter2\n+password = "hunter2"\n+key = "sk-' + "a" * 30 + '"\n'
    assert "hunter2" not in redact(diff, code=True) and "sk-aaa" not in redact(diff, code=True)


# ---------------------------------------------------------------- reviews: no dead end in the ledger
def _by_role(orch, wf_id: int) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in Ledger(orch.store).entries(wf_id):
        out.setdefault(e["role"], []).append(e["status"])
    return out


def test_a_review_that_cannot_be_recorded_after_the_call_is_left_resolvable(orch, bounded, monkeypatch):  # noqa: F811
    bounded.script = {"bounded-a": [dict(APPROVE)] * 2, "bounded-b": [dict(APPROVE)] * 2}
    real = orch.store.add_review
    failed: list[str] = []

    def add_review(wf_id, n, rec, **kwargs):
        if rec["reviewer"] == "bounded-a" and not failed:
            failed.append("once")
            raise sqlite3.OperationalError("disk I/O error")
        return real(wf_id, n, rec, **kwargs)
    monkeypatch.setattr(orch.store, "add_review", add_review)
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    # it was sent and may have been billed: held as uncertain (a human can resolve it), never left `dispatched`
    assert _by_role(orch, wf_id)["bounded-a"] == ["uncertain"] and bounded.calls["bounded-a"] == 1
    assert orch.store.workflow(wf_id)["state"] in (WF.FAILED, WF.BLOCKED)  # a storage error ends the step
    (entry,) = Ledger(orch.store).unresolved_paid(wf_id, step="review", role="bounded-a")  # no blind repeat
    resolved = Ledger(orch.store).resolve(entry["call_id"], actor="operator", reason="provider console checked",
                                          evidence="invoice line", outcome="settled", input_tokens=10,
                                          output_tokens=5, cost_microusd=10)
    assert Ledger(orch.store).entry(entry["call_id"])["status"] == "settled" and resolved  # before: `dispatched`, which ledger-resolve refuses: a dead end


def test_a_failure_before_dispatch_is_unsent_and_retried(orch, bounded, monkeypatch):  # noqa: F811
    bounded.script = {"bounded-a": [dict(APPROVE)] * 2, "bounded-b": [dict(APPROVE)] * 2}
    real = review_spend.dispatch
    failed: list[str] = []

    def dispatch(ctx, key):
        if "bounded-a" in key and not failed:
            failed.append("once")
            raise sqlite3.OperationalError("database is locked")
        return real(ctx, key)
    monkeypatch.setattr(review_spend, "dispatch", dispatch)
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    assert _by_role(orch, wf_id)["bounded-a"][0] == "unsent"  # nothing left: free to retry, not a billing question
    assert bounded.calls["bounded-a"] == 1  # the retry sent it once


def test_malformed_reported_usage_does_not_break_recording_the_review(orch, bounded):  # noqa: F811
    odd = {**APPROVE, "input_tokens": {}, "output_tokens": "5", "cost_usd": float("nan")}
    bounded.script = {"bounded-a": [odd] * 2, "bounded-b": [dict(APPROVE)] * 2}
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    (rec, *_) = [r for r in orch.store.get_reviews(wf_id) if r["reviewer"] == "bounded-a"]
    assert rec["verdict"] == "approve"
    assert (rec["input_tokens"], rec["output_tokens"], rec["cost_usd"]) == (None, None, None)  # unknown, not zero
