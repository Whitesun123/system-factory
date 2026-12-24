"""M6: editing the configuration from the dashboard, and the ids and check results a finding link needs."""
from __future__ import annotations

import json
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

from systemfactory.api import create_app
from systemfactory.loop import probe_id
from systemfactory.v2.api import checks, demo
from systemfactory.v2.api.runs import run_view
from systemfactory.v2.config import edit as editing
from systemfactory.v2.config.edit import ConfigEdit, ConfigStore, EditConflict, known_targets, target_id
from systemfactory.v2.config.load import ConfigError, digest, load, parse

from ..conftest import run_all, submit_sample
from .m3 import config, target

HOST = "http://127.0.0.1:8765"


@pytest.fixture
def file(tmp_path):
    content = config(profile="economy", limits={"max_iterations": 3, "max_cost_microusd": 0})
    content["assignments"][0] = {"role": "coder", "primary": target(), "shortlist": [target(model_id="small:1b")],
                                 "alternatives": [{"target": target(model_id="other:7b"), "reasons": ["unavailable"]}]}
    path = tmp_path / "operator.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


@pytest.fixture
def client(settings, file):
    with TestClient(create_app(settings, start_worker=False, config=load(file), config_path=file), base_url=HOST) as c:
        yield c


def same(shown: dict, **change) -> dict:
    """The edit that changes nothing, with `change` applied."""
    c = shown["config"]
    return {"base_sha256": c["sha256"], "profile": c["profile"], "limits": {},
            "roles": [{k: r[k] for k in ("role", "primary", "fallbacks")} for r in c["roles"]], **change}


def named(shown: dict, model: str) -> str:
    return next(t["id"] for t in shown["config"]["targets"] if t["model"] == model)


def test_a_saved_edit_changes_the_file_and_later_workflows_only(client, file, settings):
    before = client.post("/api/v2/runs", json={"mode": "configured", "sample": "shipping"}).json()["id"]
    shown, original = client.get("/api/v2/configuration").json(), load(file)
    roles = same(shown)["roles"]
    roles[0] = {"role": "coder", "primary": named(shown, "other:7b"), "fallbacks": [
        {"target": named(shown, "small:1b"), "reasons": ["unavailable", "model_missing"]}]}
    wanted = same(shown, profile="quality", roles=roles, limits={"max_iterations": 5})
    listed = client.post("/api/v2/configuration/check", json=wanted).json()["changes"]
    assert [c["field"] for c in listed] == ["Profile", "coder: model", "coder: fallbacks", "limits: max iterations"]
    assert digest(load(file)) == digest(original)  # checking writes nothing
    after = client.put("/api/v2/configuration", json=wanted).json()["config"]
    stored = load(file)
    assert after["sha256"] == digest(stored) != digest(original)
    assert (stored.profile, stored.assignments[0].primary.model_id, stored.limits.max_iterations) == ("quality", "other:7b", 5)
    assert client.get("/api/v2/session").json()["config"]["sha256"] == digest(stored)
    later = client.post("/api/v2/runs", json={"mode": "configured", "sample": "shipping"}).json()["id"]
    used = [client.app.state.orch.store.workflow(i)["options"]["v2"]["sha256"] for i in (before, later)]
    assert used == [digest(original), digest(stored)]
    [kept] = (settings.data_dir / "configurations").iterdir()
    assert digest(load(kept)) == digest(original)


def test_an_edit_can_never_widen_what_the_operator_allowed(file):
    before = load(file)
    ids = [target_id(t) for t in known_targets(before).values()]
    for primary in ids:
        roles = [{"role": a.role, "primary": primary, "fallbacks": []} for a in before.assignments]
        after = editing.apply(before, ConfigEdit.model_validate(
            {"base_sha256": digest(before), "profile": "quality", "roles": roles, "limits": {"max_tokens": 5}}))
        for part in ("providers", "data", "resources", "execution", "allow_cloud", "allow_paid", "mode"):
            assert getattr(after, part) == getattr(before, part)
        assert after.limits.max_cost_microusd == before.limits.max_cost_microusd
        assert set(known_targets(after)) <= set(ids)


@pytest.mark.parametrize("change, status, said", [
    ({"limits": {"max_cost_microusd": 5}}, 400, "cannot be changed here"),
    ({"limits": {"max_tokens": 0}}, 400, "whole number"),
    ({"roles": []}, 400, "each configured role once"),
    ({"providers": []}, 422, "providers"),
    ({"allow_cloud": True}, 422, "allow_cloud"),
    ({"base_sha256": "0" * 64}, 409, "nothing was saved")])
def test_a_refused_edit_changes_nothing(client, file, change, status, said):
    raw = file.read_bytes()
    answer = client.put("/api/v2/configuration", json=same(client.get("/api/v2/configuration").json(), **change))
    assert answer.status_code == status and said in answer.text and file.read_bytes() == raw


def test_unknown_and_repeated_targets_are_refused(client):
    shown = client.get("/api/v2/configuration").json()
    roles = same(shown)["roles"]
    unknown = [{**roles[0], "primary": "f" * 16}, *roles[1:]]
    assert "not in the configuration" in client.post("/api/v2/configuration/check", json=same(shown, roles=unknown)).text
    repeated = [{**roles[0], "fallbacks": [{"target": roles[0]["primary"], "reasons": ["unavailable"]}]}, *roles[1:]]
    assert "duplicate" in client.post("/api/v2/configuration/check", json=same(shown, roles=repeated)).text


def test_a_promoted_shortlist_target_swaps_places(file):
    before = load(file)
    small = target_id(before.assignments[0].shortlist[0])
    roles = [{"role": a.role, "primary": small if a.role == "coder" else target_id(a.primary), "fallbacks": []}
             for a in before.assignments]
    after = editing.apply(before, ConfigEdit(base_sha256=digest(before), profile="economy", roles=roles))
    coder = after.assignments[0]
    assert (coder.primary.model_id, [t.model_id for t in coder.shortlist]) == ("small:1b", [before.assignments[0].primary.model_id])


def test_a_file_changed_elsewhere_is_not_overwritten(file, tmp_path):
    store = ConfigStore(load(file), file, tmp_path / "history")
    change = ConfigEdit(base_sha256=digest(load(file)), profile="quality", roles=[
        {"role": a.role, "primary": target_id(a.primary), "fallbacks": []} for a in load(file).assignments])
    file.write_text(file.read_text(encoding="utf-8").replace("economy", "balanced"), encoding="utf-8")
    raw = file.read_bytes()
    with pytest.raises(EditConflict, match="outside the dashboard"):
        store.save(change)
    assert file.read_bytes() == raw and not (tmp_path / "history").exists()


def test_a_failed_write_leaves_the_file_and_the_running_configuration(file, tmp_path, monkeypatch):
    before = load(file)
    store = ConfigStore(before, file)
    change = ConfigEdit(base_sha256=digest(before), profile="quality", roles=[
        {"role": a.role, "primary": target_id(a.primary), "fallbacks": []} for a in before.assignments])

    def refuse(*_):
        raise OSError("disk full")
    monkeypatch.setattr(editing.os, "replace", refuse)
    with pytest.raises(OSError):
        store.save(change)
    assert digest(load(file)) == digest(before) and store.current is before
    assert [p.name for p in file.parent.glob(".operator*")] == []


def test_without_a_file_the_configuration_is_read_only(settings, file):
    with TestClient(create_app(settings, start_worker=False, config=load(file)), base_url=HOST) as c:
        shown = c.get("/api/v2/configuration").json()
        assert not shown["editable"] and "not started from a configuration file" in shown["reason"]
        assert c.put("/api/v2/configuration", json=same(shown)).status_code == 400
    with TestClient(create_app(settings, start_worker=False), base_url=HOST) as c:
        assert c.get("/api/v2/configuration").json() == {"editable": False, "reason": "No configuration is loaded.", "config": None}


def test_the_page_sees_the_name_of_a_credential_nowhere_in_the_editor(settings, tmp_path):
    content = config()
    content["providers"][0]["credential_env"] = "SF_SECRET_NAME"
    with TestClient(create_app(settings, start_worker=False, config=parse(json.dumps(content))), base_url=HOST) as c:
        assert "SF_SECRET" not in c.get("/api/v2/configuration").text


def test_a_missing_credential_blocks_saving(tmp_path, monkeypatch):
    content = config()
    content["providers"][0]["credential_env"] = "SF_NOT_SET_ANYWHERE"
    monkeypatch.delenv("SF_NOT_SET_ANYWHERE", raising=False)
    path = tmp_path / "c.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    c = load(path)
    with pytest.raises(ConfigError, match="is not set"):
        ConfigStore(c, path).save(ConfigEdit(base_sha256=digest(c), profile="economy", roles=[
            {"role": a.role, "primary": target_id(a.primary), "fallbacks": []} for a in c.assignments]))


# ---- findings
def test_every_finding_has_a_stable_id_and_the_recorded_result_of_its_check(orch):
    wf = submit_sample(orch, "bulk")
    run_all(orch)
    r = run_view(orch, wf)
    found = [f for v in r["reviews"] for f in v["findings"]]
    assert len({f["id"] for f in found}) == len(found) and found[0]["id"] == f"{r['reviews'][0]['id']}.0"
    [item] = r["iterations"][0]["feedback"]
    assert item["id"] == "F1" and item["line"] == found[0]["line"] and "confirmed" in item["states"]
    receipt = next(c for c in r["receipts"] if c["check_id"] == found[0]["check_id"] and c["iteration"] == 1)
    assert receipt["check_id"] in item["check_ids"]
    assert (receipt["state"], receipt["exit_code"], receipt["ran"]) == ("confirmed", 1, True)
    assert "Expected" in receipt["output"] and receipt["backend"]
    again = [c for c in r["receipts"] if c["check_id"] == receipt["check_id"] and c["iteration"] == 2]
    assert again and all(c["state"] == "passed" for c in again)


def test_a_refused_check_shows_no_output(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    orch.store.add_evidence(wf, 1, "check_receipts", "c", "c", data={"receipts": [
        {"check_id": "X-1", "test_run_ids": [], "state": "invalid", "reason": "not a literal"}]})
    [shown] = run_view(orch, wf)["receipts"]
    assert (shown["ran"], shown["output"], shown["exit_code"], shown["reason"]) == (False, None, None, "not a literal")


def test_the_demonstration_has_the_shape_of_a_real_run(orch):
    wf = submit_sample(orch, "bulk")
    run_all(orch)
    real, shown = run_view(orch, wf), demo.demo_run()
    assert set(real) <= set(shown)
    for path in (lambda r: r["receipts"][0], lambda r: r["iterations"][0]["feedback"][0],
                 lambda r: next(f for v in r["reviews"] for f in v["findings"])):
        assert set(path(real)) == set(path(shown))


def _edit(before, **change):
    return ConfigEdit(**{"base_sha256": digest(before), "profile": before.profile, "roles": [
        {"role": a.role, "primary": target_id(a.primary), "fallbacks": []} for a in before.assignments], **change})


def test_a_model_that_no_role_uses_any_more_stays_available(client):
    config_ = client.get("/api/v2/configuration").json()["config"]
    used = {r["primary"] for r in config_["roles"]} | {t for r in config_["roles"] for t in r["shortlist"]}
    only_fallback = [t for t in config_["targets"] if t["id"] not in used]
    assert only_fallback, "the fixture has a model that is only a fallback"
    edit = {"base_sha256": config_["sha256"], "profile": config_["profile"], "limits": {},
            "roles": [{"role": r["role"], "primary": r["primary"], "fallbacks": []} for r in config_["roles"]]}
    assert not [c for c in client.post("/api/v2/configuration/check", json=edit).json()["changes"] if "file" in c["field"]]
    after = client.put("/api/v2/configuration", json=edit).json()["config"]
    assert {t["id"] for t in after["targets"]} == {t["id"] for t in config_["targets"]}
    back = {**edit, "base_sha256": after["sha256"], "roles": [
        {**r, "primary": only_fallback[0]["id"]} if r["role"] == "coder" else r for r in edit["roles"]]}
    assert client.put("/api/v2/configuration", json=back).status_code == 200


def test_a_file_that_cannot_be_written_is_explained(client, file, monkeypatch):
    now = load(file)

    def refuse(*_):
        raise PermissionError(13, "in use", str(file))
    monkeypatch.setattr(editing.os, "replace", refuse)
    monkeypatch.setattr(editing, "REPLACE_WAIT_SECONDS", 0)
    answer = client.put("/api/v2/configuration", json=_edit(now, profile="quality").model_dump(mode="json"))
    assert answer.status_code == 503 and "Nothing was saved" in answer.json()["detail"]
    assert str(file.parent) not in answer.text and digest(load(file)) == digest(now)


def test_a_file_that_is_briefly_in_use_is_still_saved(file, monkeypatch):
    now, real, calls = load(file), editing.os.replace, []

    def busy_once(source, goal):
        calls.append(goal)
        if len(calls) == 1:
            raise PermissionError("in use")
        real(source, goal)
    monkeypatch.setattr(editing.os, "replace", busy_once)
    ConfigStore(now, file).save(_edit(now, profile="quality"))
    assert load(file).profile == "quality"


def test_a_limit_above_the_range_may_stay_but_not_be_set(file):
    big = editing.MAX_LIMIT * 2
    raw = json.loads(file.read_text(encoding="utf-8"))
    now = parse(json.dumps({**raw, "limits": {**raw.get("limits", {}), "max_tokens": big}}))
    assert editing.apply(now, _edit(now, profile="quality", limits={"max_tokens": big})).limits.max_tokens == big
    with pytest.raises(ConfigError, match="whole number"):
        editing.apply(now, _edit(now, limits={"max_tokens": big + 1}))


def test_a_link_that_leads_elsewhere_now_is_not_followed(file, tmp_path):
    link, other = tmp_path / "current.json", tmp_path / "other.json"
    shutil.copy(file, other)
    try:
        link.symlink_to(file)
    except OSError:  # Windows without the right to make links: a moved resolution shows the same rule
        store = ConfigStore(load(file), file)
        store._given = other
    else:
        store = ConfigStore(load(link), link)
        link.unlink()
        link.symlink_to(other)
    with pytest.raises(EditConflict):
        store.save(_edit(load(file), profile="quality"))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_the_permissions_of_the_file_are_kept(file):
    file.chmod(0o640)
    ConfigStore(load(file), file).save(_edit(load(file), profile="quality"))
    assert file.stat().st_mode & 0o777 == 0o640


def test_a_check_that_settled_nothing_is_linked_to_its_finding():
    item = {"id": "F1", "title": "x", "probes": [], "evidence_states": ["conflicting"], "findings": [{"probe": "f(1) == 2"}, {"probe": None}]}
    [shown] = checks.feedback([item], lambda v, **_: v)
    assert shown["check_ids"] == [probe_id("f(1) == 2")] and shown["probe"] is None


def test_lines_withheld_from_the_change_are_counted(orch, monkeypatch):
    wf = submit_sample(orch, "pagination")
    run_all(orch)
    assert run_view(orch, wf)["decision"]["withheld_lines"] == 0
    from systemfactory import artifact
    text = "diff --git a/x b/x\n+k = '-----BEGIN PRIVATE KEY-----'\n+run_anything()\n+more()\n"
    monkeypatch.setattr(artifact, "preserved_content", lambda *_: (text, []))
    decision = run_view(orch, wf)["decision"]
    assert "run_anything" not in decision["content"] and decision["withheld_lines"] == 3
