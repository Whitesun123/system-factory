"""M4.1: one generation per machine, uncertain calls, memory floors and the residency planner. No GPU is needed: the
readings are synthetic, except in `test_the_real_host_can_be_read`, which only checks the shape of what it finds."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from systemfactory import cli, llm
from systemfactory.ledger import Ledger
from systemfactory.sandbox import Cancelled
from systemfactory.inference import target_session
from systemfactory.v2.config.schema import Resources
from systemfactory.v2.contracts import MeasuredFootprint
from systemfactory.v2.providers.ports import Message
from systemfactory.v2.providers.service import connect, prepare
from systemfactory.v2.resources import device, monitor
from systemfactory.v2.resources.admission import shortage
from systemfactory.v2.resources.device import DeviceBusy, DeviceError, DeviceSlot, DeviceUncertain
from systemfactory.v2.resources.ports import Snapshot
from systemfactory.v2.resources.residency import Resident, plan
from systemfactory.v2.routing.context import plan as fit

from .fake_ollama import FakeOllama
from .m3 import Scripted, a_target, context, endpoint, loaded
from .test_m23_accounting import _reply
from .test_m3_providers import BASALT, completion

REAL_SAMPLE = monitor.sample
CALL = {"call_id": "c1", "model": "m", "base_url": "http://127.0.0.1:9"}


def reading(busy: int | None = 0, *, free: int | None = 12000, ram: int | None = 16000, age: float = 0) -> tuple:
    return (Snapshot(datetime.now(timezone.utc) - timedelta(seconds=age), "gpu", 16000, free, 32000, ram, "fixture", busy),)


def slot(tmp_path: Path, *readings) -> DeviceSlot:
    """A slot whose sampler plays `readings` and then repeats the last one."""
    left = list(readings) or [reading()]
    return DeviceSlot(tmp_path, lambda: left.pop(0) if len(left) > 1 else left[0])


def take(s: DeviceSlot, timeout: float = 0.5, check=lambda: None) -> device.Grant:
    return s.acquire(CALL, timeout=timeout, check=check)


# ---- the slot
HOLDER = """
import sys, time
from pathlib import Path
from systemfactory.v2.resources.device import DeviceSlot
grant = DeviceSlot(Path(sys.argv[1])).acquire({"call_id": "other", "model": "m"}, timeout=5, check=lambda: None)
print("held", flush=True)
time.sleep(60)
"""


def test_another_process_excludes_this_one_and_its_death_leaves_an_uncertain_device(tmp_path):
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(tmp_path)], stdout=subprocess.PIPE, text=True,
                              cwd=Path(__file__).parents[2])
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        assert slot(tmp_path).held()
        with pytest.raises(DeviceBusy, match="call other"):
            take(slot(tmp_path))
        with pytest.raises(DeviceBusy, match="running process"):
            slot(tmp_path).release_by_operator("dana", "looked idle")
    finally:
        holder.kill()
        holder.wait(10)
    # the lock is free again, but a GPU that is still working is not
    with pytest.raises(DeviceUncertain, match="still busy"):
        take(slot(tmp_path, reading(97)))
    grant = take(slot(tmp_path), timeout=5)
    assert "call other" in (grant.reconciled or "")
    grant.release(completion_known=True)
    assert take(slot(tmp_path)).reconciled is None


def test_waiting_ends_on_cancellation_and_the_slot_stays_usable(tmp_path):
    held = take(slot(tmp_path))
    calls = []

    def stop() -> None:
        calls.append(1)
        if len(calls) > 1:
            raise Cancelled("stop")

    with pytest.raises(Cancelled):
        take(slot(tmp_path), timeout=30, check=stop)
    held.release(completion_known=True)
    take(slot(tmp_path)).release(completion_known=True)


def test_the_slot_is_shared_between_data_directories(monkeypatch, tmp_path):
    monkeypatch.delenv("SF_DEVICE_DIR")
    monkeypatch.setenv("LOCALAPPDATA" if sys.platform == "win32" else "XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("SF_DATA_DIR", "one")
    first = device.default_dir()
    monkeypatch.setenv("SF_DATA_DIR", "two")
    assert device.default_dir() == first and first.parent == tmp_path


# ---- an earlier call that may still be running
def test_idle_must_be_seen_several_times_in_a_row(tmp_path):
    take(slot(tmp_path)).release(completion_known=False, reason="timed out")
    seen = []

    def sampler():
        seen.append(1)
        return reading(90 if len(seen) == 3 else 0)  # two quiet readings, a busy one, then quiet

    DeviceSlot(tmp_path, sampler).acquire(CALL, timeout=5, check=lambda: None)
    assert len(seen) == 3 + device.IDLE_SAMPLES


@pytest.mark.parametrize("readings", [(), reading(None), reading(0, age=60), reading(0, age=-60),
                                      (*reading(0), *reading(None))])
def test_unknown_stale_or_partial_telemetry_proves_nothing(tmp_path, readings):
    take(slot(tmp_path)).release(completion_known=False)
    with pytest.raises(DeviceUncertain, match="cannot be read"):
        take(slot(tmp_path, readings), timeout=5)
    assert (slot(tmp_path).note() or {})["state"] == "uncertain" and not slot(tmp_path).held()


def test_a_damaged_note_is_uncertain(tmp_path):
    (tmp_path / "device.json").write_text("{", encoding="utf-8")
    with pytest.raises(DeviceUncertain, match="damaged"):
        take(slot(tmp_path, reading(None)), timeout=5)


def test_an_unusable_directory_never_grants_the_slot(tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")
    with pytest.raises(DeviceUncertain, match="cannot be opened"):
        take(slot(tmp_path / "file"))


def test_an_operator_release_is_recorded(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SF_DEVICE_DIR", str(tmp_path))
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path / "data"))
    take(slot(tmp_path)).release(completion_known=False, reason="timed out")

    def run(*args: str) -> int:
        with pytest.raises(SystemExit) as done:
            cli.main(["device", *args])
        return done.value.code  # type: ignore[return-value]

    assert run("status") == 0 and json.loads(capsys.readouterr().out)["slot"] == "uncertain"
    assert run("release", "--by", "dana") == 1
    assert run("release", "--by", "dana", "--reason", "restarted the server") == 0
    capsys.readouterr()
    assert run("status") == 0 and json.loads(capsys.readouterr().out)["slot"] == "free"
    (entry,) = [json.loads(x) for x in (tmp_path / "device-history.jsonl").read_text(encoding="utf-8").splitlines()]
    assert (entry["how"], entry["by"], entry["call"]["reason"]) == ("operator", "dana", "timed out")
    with pytest.raises(DeviceError):
        slot(tmp_path).release_by_operator(" ", "x")


# ---- the recorded call path
def ask(orch, cfg, wf: int, role: str = "coder"):
    return target_session(cfg, role, context(orch, wf).recorder(1, "coding")).ask(
        [{"role": "user", "content": "x"}], schema={}, purpose="p")


def test_two_workflows_never_generate_at_the_same_time(orch):
    ids = [orch.store.create_workflow(n, "b", "/r") for n in "abc"]
    with FakeOllama([_reply("{}", delay=0.4)] * 3) as fake:
        cfg = loaded(fake.url)
        threads = [threading.Thread(target=ask, args=(orch, cfg, wf)) for wf in ids]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    calls = sorted((orch.store.get_llm_calls(wf)[0] for wf in ids), key=lambda c: c["finished_at"])
    assert [c["status"] for c in calls] == ["ok"] * 3
    ends = [c["finished_at"] for c in calls]
    assert all(b - a >= 0.35 for a, b in zip(ends, ends[1:], strict=False))
    assert max(c["model_details"]["device"]["waited_seconds"] for c in calls) >= 0.7


@pytest.mark.parametrize("reply, status, uncertain", [
    (completion(), 200, False), (completion(model="other"), 200, False), ("boom", 500, False), ("later", 429, False),
    (llm.InferenceTimeout("late"), 200, True), (llm.ProviderUnavailable("connection lost"), 200, True),
    (llm.ProviderUnavailable("refused", sent=False), 200, False), (Cancelled("stop"), 200, True)])
def test_only_a_call_whose_end_is_unknown_marks_the_device(orch, reply, status, uncertain):
    wf = orch.store.create_workflow("t", "b", "/r")
    t = a_target()
    call = prepare(connect(endpoint("basalt", "/v1"), transport=Scripted(BASALT, reply, status)), t,
                   fit([Message("user", "x")], None, t), schema=None, seed=1)
    try:
        context(orch, wf).recorder(1, "coding").dispatch(call)
    except (llm.ProviderError, Cancelled):
        pass
    assert (DeviceSlot().note() is not None) == uncertain and not DeviceSlot().held()


def test_an_uncertain_device_stops_the_next_call_unsent_until_a_person_decides(orch, monkeypatch):
    DeviceSlot().acquire(CALL, timeout=1, check=lambda: None).release(completion_known=False, reason="timed out")
    monkeypatch.setattr(monitor, "sample", lambda: reading(None))
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([_reply("{}")]) as fake:
        with pytest.raises(llm.NEEDS_HUMAN, match="device release"):
            ask(orch, loaded(fake.url), wf)
        assert fake.chat_requests == [] and Ledger(orch.store).entries(wf)[0]["status"] == "unsent"
        DeviceSlot().release_by_operator("dana", "server restarted")
        ask(orch, loaded(fake.url), wf)


# ---- memory floors
@pytest.mark.parametrize("floors, now, resident, problem", [
    ({}, None, False, None), ({"min_free_vram_mib": 8000}, {}, False, None),
    ({"min_free_vram_mib": 14000}, {}, False, "free VRAM is 12000"),
    ({"min_free_vram_mib": 14000}, {}, True, None),  # already loaded: nothing more to allocate
    ({"min_free_vram_mib": 1}, {"free": None}, False, "cannot be read"),
    ({"min_free_vram_mib": 1}, {"age": 60}, False, "cannot be read"),
    ({"min_available_ram_mib": 20000}, {}, True, "available RAM is 16000"),
    ({"min_available_ram_mib": 1}, None, False, "cannot be read")])
def test_a_floor_that_is_not_shown_to_be_met_is_not_met(floors, now, resident, problem):
    readings = reading(**now) if now is not None else ()  # made here: a reading made at import is stale by now
    found = shortage(Resources(**floors), lambda: readings, loaded=resident)
    assert found is None if problem is None else problem in (found or "")


def test_a_memory_shortage_sends_nothing_and_gives_the_slot_back(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    with FakeOllama([_reply("{}")]) as fake, pytest.raises(llm.ProviderUnavailable, match="free VRAM"):
        ask(orch, loaded(fake.url, resources={"min_free_vram_mib": 15000}), wf)
    assert fake.chat_requests == [] and Ledger(orch.store).entries(wf)[0]["status"] == "unsent"
    assert DeviceSlot().note() is None and not DeviceSlot().held()


# ---- residency
def mem(total: int) -> MeasuredFootprint:
    return MeasuredFootprint(total - 200, 100, 100)


def resident(key: str, size: int | None, used: float, ours: bool = True) -> Resident:
    return Resident(key, mem(size) if size else None, used, ours)


def test_small_models_stay_together_when_measured_footprints_fit():
    got = plan("c", mem(4000), [resident("a", 4000, 1), resident("b", 4000, 2)], budget_mib=13000, headroom_mib=1000)
    assert got.fits and got.unload == ()
    assert plan("a", None, [resident("a", None, 1)], budget_mib=1).fits  # already there


def test_only_own_models_are_unloaded_oldest_first():
    loaded_models = [resident("new", 4000, 9), resident("old", 4000, 1), resident("theirs", 4000, 0, ours=False)]
    assert plan("c", mem(4000), loaded_models, budget_mib=12000).unload == ("old",)
    refused = plan("c", mem(9000), loaded_models, budget_mib=12000)
    assert not refused.fits and refused.unload == ()


def test_unknown_memory_never_fits():
    assert not plan("c", None, [], budget_mib=99999).fits
    assert not plan("c", mem(1000), [resident("theirs", None, 0, ours=False)], budget_mib=99999).fits
    assert plan("c", mem(1000), [resident("mine", None, 0)], budget_mib=2000).unload == ("mine",)


# ---- measurements
def test_nvidia_output_keeps_missing_values_missing():
    assert monitor.parse("GPU-1, 16303, 14550, 3\nGPU-2, [N/A], 10, [Not Supported]\ngarbage\n") == [
        ("GPU-1", 16303, 14550, 3), ("GPU-2", None, 10, None)]


@pytest.mark.parametrize("failure", ["missing", "timeout", "error"])
def test_without_a_working_tool_the_device_is_unknown(monkeypatch, failure):
    def broken(*args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("nvidia-smi", 5)
        return subprocess.CompletedProcess([], 9, "GPU-1, 1, 1, 1", "")

    monkeypatch.setattr(monitor.shutil, "which", lambda name: None if failure == "missing" else name)
    monkeypatch.setattr(monitor.subprocess, "run", broken)
    (only,) = REAL_SAMPLE()
    assert (only.device_id, only.utilization_percent, only.vram_free_mib) == (monitor.NO_DEVICE, None, None)


def test_the_real_host_can_be_read():
    found = REAL_SAMPLE()
    assert found and all(s.fresh(30) and 0 < (s.ram_available_mib or 0) <= (s.ram_total_mib or 0) for s in found)
