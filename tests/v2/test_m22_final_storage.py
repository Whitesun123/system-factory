"""Regression cases for interrupted upgrades, restores and retention."""
import json
import sqlite3
import subprocess
import sys
from contextlib import closing

import pytest

from systemfactory import migrations as m
from systemfactory.ledger import Ledger
from systemfactory.store import Store
from tests.v2.legacy import load_legacy_db
from tests.v2.test_m2r_third import _kill_restore_at
from tests.v2.test_m21_migrations import KILL_SCRIPT, PROJECT_ROOT


@pytest.mark.parametrize("damage", [
    "ALTER TABLE ledger DROP COLUMN reserved_output_tokens",
    "DROP INDEX idx_llm_calls_call_id; CREATE INDEX idx_llm_calls_call_id ON llm_calls(model)",
])
def test_bad_layout_neither_restores_nor_displaces_valid_backup(tmp_path, damage):
    db = tmp_path / "live.db"
    s = Store(db)
    s.create_workflow("first", "", "repo")
    good = m.backup(db)
    bad = m.backup(db)
    with closing(m.connect(bad)) as c:
        c.executescript(damage)
    s.create_workflow("second", "", "repo")
    with pytest.raises(m.RestoreRefused, match="incomplete"):
        m.restore(bad, db)
    assert len(Store(db).list_workflows()) == 2
    assert good not in m.plan_prune(db, keep=1)["_paths"]


@pytest.mark.parametrize("phase", ["staged", "copied"])
def test_failed_rerun_cannot_lift_prior_hold(tmp_path, monkeypatch, phase):
    db = load_legacy_db(tmp_path / "live.db", tmp_path)
    source = m.backup(db)
    _kill_restore_at(phase, source, db)

    def fail(step):
        if step == "copied":
            raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(m, "_restore_phase", fail)
        with pytest.raises(RuntimeError, match="interrupted"):
            m.restore(source, db)
    with pytest.raises(m.MaintenanceInProgress):
        Store(db)
    aside = m.restore(source, db)
    assert len(Store(db).list_workflows()) == 5
    if phase == "staged":
        with closing(sqlite3.connect(aside)) as old:
            old.execute("UPDATE issues SET title='writable'")
            old.commit()


def test_v6_rebuild_keeps_both_writes_fenced_and_legacy_spend_restorable(tmp_path):
    db = load_legacy_db(tmp_path / "live.db", tmp_path)
    with closing(sqlite3.connect(db)) as c:
        usage = json.loads(c.execute("SELECT usage FROM workflows WHERE id=1").fetchone()[0])
        usage.update(llm_tokens=390, cost_usd=0.212345)
        c.execute("UPDATE workflows SET usage=? WHERE id=1", (json.dumps(usage),))
        c.commit()
    source = m.backup(db)
    proc = subprocess.run([sys.executable, "-c", KILL_SCRIPT, str(db), str(PROJECT_ROOT), "7"], timeout=120)
    assert proc.returncode == 9
    with closing(sqlite3.connect(db)) as old:
        assert m.version(old) == 6 and m.has_barrier(old)
        for sql in ("INSERT INTO reviews DEFAULT VALUES", "UPDATE workflows SET usage='{}'"):
            with pytest.raises(sqlite3.OperationalError, match="sf_writer"):
                old.execute(sql)
    m.migrate(db)
    m.restore(source, db)
    ledger = Ledger(Store(db))
    ledger.reserve("new", 1, input_tokens=20, output_tokens=10, microusd=10, rate_version="v")
    assert ledger.committed(1).tokens == 420
    assert ledger.committed(1).microusd == 212355
