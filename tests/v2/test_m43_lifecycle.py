"""M4.3: loading, unloading and switching on a managed Basalt server, against `FakeBasalt`. Nothing here was measured
on a real server: the fake follows the server's source, and no model is loaded."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from systemfactory import cli, llm
from systemfactory.inference import target_session
from systemfactory.sandbox import Cancelled
from systemfactory.statemachine import WF
from systemfactory.v2.activation import activate, load_allowance
from systemfactory.v2.api.chat import Chat
from systemfactory.v2.api.conversations import Conversations
from systemfactory.v2.api.runs import _call_span, _sent_seconds
from systemfactory.v2.config.edit import ConfigStore
from systemfactory.v2.config.load import ConfigError, parse, snapshot
from systemfactory.v2.config.schema import WorkflowConfig
from systemfactory.v2.providers.service import connect, manager_for, verifier
from systemfactory.v2.resources import device, idle, lifecycle, monitor, watch
from systemfactory.v2.resources.device import DeviceSlot, DeviceUncertain
from systemfactory.v2.resources.model_activity import ModelActivity
from systemfactory.v2.resources.register import Owned, Pending, Server
from systemfactory.v2.resources.residency import Resident, alone

from ..conftest import needs_docker, run_all, submit_sample
from .fake_basalt import MODELS, FakeBasalt
from .fake_ollama import FakeOllama
from .m3 import context, loaded as plain_config
from .test_m23_accounting import FIX
from .test_m3_roles import REVIEW

CODER, ONE, TWO = MODELS
SCHEMA = {"type": "object"}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(lifecycle, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(lifecycle, "SETTLE_SECONDS", 0.1)
    monkeypatch.setattr(lifecycle, "BUSY_SECONDS", 0.2)
    monkeypatch.setattr(idle, "SLOT_SECONDS", 1.0)
    monkeypatch.setattr(watch, "LOAD_SECONDS", 0.03)
    monkeypatch.setattr(watch, "SLOT_SECONDS", 0.03)
    monkeypatch.setattr(watch, "CELL_SECONDS", 0.05)


@pytest.fixture
def basalt(monkeypatch):
    with FakeBasalt() as fake:
        monkeypatch.setattr(monitor, "sample", fake.sample)
        yield fake


def config(url: str, *, provider: dict | None = None, floor: int | None = 9000, **overrides) -> WorkflowConfig:
    def role(name: str, model: str) -> dict:
        return {"role": name, "primary": {"provider_id": "basalt", "model_id": model, "context_limit": 32768,
                                          "max_output_tokens": 1024, **overrides.get(name, {})}}
    return parse(json.dumps({
        "schema_version": 2, "mode": "real", "data": {"source_to": ["basalt"]},
        "providers": [{"id": "basalt", "kind": "basalt", "locality": "local", "origin": url, "api_prefix": "/v1",
                       "manage_models": True, **(provider or {})}],
        "assignments": [role("coder", CODER), role("reviewer_a", ONE), role("reviewer_b", TWO)],
        "resources": {} if floor is None else {"min_free_vram_mib": floor}}))


class Desk:
    """One manager with its own clock and stop signal, holding no slot (single-threaded tests)."""

    def __init__(self, fake: FakeBasalt, **options):
        self.config, self.models = config(fake.url, **options), ModelActivity()
        self.adapter = connect(self.config.providers[0])
        self.manager = manager_for(self.adapter, self.config.resources, self.models)
        self.key = self.adapter.base_url

    def ready(self, role: str, *, timeout: float = 10, stop=lambda: None) -> dict:
        target = next(a.primary for a in self.config.assignments if a.role == role)
        return self.manager.make_ready(target, verifier(target, needs_schema=True), timeout=timeout, should_stop=stop)

    @property
    def server(self) -> Server:
        return DeviceSlot().models.server(self.key)

    def states(self) -> list[tuple[str, str]]:
        return [(o["model"], o["state"]) for o in self.models.history()]


# ---- permission
def test_lifecycle_control_needs_permission_basalt_and_this_machine(basalt):
    assert activate(config(basalt.url), {}).runtime == "v2"
    with pytest.raises(ConfigError, match="Basalt only"):
        activate(plain_config(providers=[{"id": "local", "kind": "ollama", "locality": "local",
                                          "origin": "http://127.0.0.1:9", "manage_models": True}]), {})
    with pytest.raises(ConfigError, match="this machine"):
        config("http://192.168.1.5:8080")
    with pytest.raises(ConfigError, match="needs manage_models"):
        config(basalt.url, provider={"manage_models": False, "unload_idle_seconds": 60})
    unmanaged = connect(config(basalt.url, provider={"manage_models": False}).providers[0])
    for change in (unmanaged.load, unmanaged.unload):
        with pytest.raises(llm.AccessRefused, match="manage_models is off"):
            change(CODER, timeout=1, should_stop=None)
    with pytest.raises(llm.AccessRefused):
        manager_for(unmanaged, config(basalt.url).resources, None)
    assert basalt.log == []


# ---- loading, keeping and switching
def test_a_switch_unloads_our_model_first_and_the_server_confirms_each_step(basalt):
    desk = Desk(basalt)
    first, again, second = desk.ready("coder"), desk.ready("coder"), desk.ready("reviewer_a")
    assert (first["action"], first["unloaded"], again) == ("loaded", [], {"action": "kept", "ours": True})
    assert second["unloaded"] == [CODER] and second["needed_vram_source"] == "configured floor"
    assert (second["free_vram_before_mib"], second["free_vram_after_mib"]) == (15000, 3000)
    assert basalt.log == [f"load {CODER}", f"unload {CODER}", f"load {ONE}"]
    assert set(desk.server.owned) == {ONE} and desk.server.pending is None
    assert desk.states() == [(CODER, "requested"), (CODER, "loaded"), (CODER, "unloading"), (CODER, "unloaded"),
                             (ONE, "requested"), (ONE, "loaded")]


def test_a_model_somebody_else_loaded_is_used_but_never_unloaded(basalt):
    basalt.loaded = CODER
    desk = Desk(basalt)
    assert desk.ready("coder") == {"action": "kept", "ours": False}
    with pytest.raises(llm.ProviderUnavailable, match="was not loaded by System Factory"):
        desk.ready("reviewer_a")
    assert desk.manager.release(timeout=5, should_stop=lambda: None) == []
    assert basalt.log == [] and basalt.loaded == CODER


def test_a_foreign_model_asleep_on_the_server_is_left_alone(basalt):
    basalt.asleep = {TWO}  # its process is still there and a load would end it
    with pytest.raises(llm.ProviderUnavailable, match=TWO):
        Desk(basalt).ready("coder")
    assert basalt.log == []


def test_a_foreign_sleeping_model_is_not_woken_and_claimed(basalt):
    basalt.asleep = {CODER}
    desk = Desk(basalt)
    with pytest.raises(llm.ProviderUnavailable, match="somebody else loaded it"):
        desk.ready("coder")
    assert basalt.log == [] and desk.server == Server()


@pytest.mark.parametrize("newcomer", [CODER, TWO])
def test_a_model_loaded_by_somebody_else_while_we_make_room_is_respected(basalt, monkeypatch, newcomer):
    desk = Desk(basalt)
    desk.ready("reviewer_a")
    unload = basalt._unload

    def then_somebody_loads(body: dict) -> tuple:
        answer = unload(body)
        basalt.loaded = newcomer
        return answer

    monkeypatch.setattr(basalt, "_unload", then_somebody_loads)
    monkeypatch.setattr(monitor, "sample", FakeBasalt().sample)  # plenty of memory
    if newcomer == CODER:
        assert desk.ready("coder") == {"action": "kept", "ours": False}
    else:
        with pytest.raises(llm.ProviderUnavailable, match="was not loaded by System Factory"):
            desk.ready("coder")
    assert basalt.loaded == newcomer and desk.server.owned == {} and f"load {CODER}" not in basalt.log


def test_an_old_interrupted_load_does_not_claim_what_a_person_loaded_later(basalt):
    desk = Desk(basalt)
    DeviceSlot().models.write(desk.key, Server({}, Pending("load", CODER, str(basalt.started), time.time() - 86_400)))
    basalt.loaded = CODER
    assert desk.ready("coder") == {"action": "kept", "ours": False}


def test_nothing_is_sent_when_the_time_is_over(basalt, monkeypatch):
    desk = Desk(basalt)
    monkeypatch.setattr(lifecycle.ModelManager, "_await_room", lambda *a, **k: time.sleep(0.6))
    with pytest.raises(llm.InferenceTimeout, match="no request was sent"):
        desk.ready("coder", timeout=0.5)
    assert basalt.log == [] and desk.server == Server()


def test_ownership_ends_with_the_run_of_the_server(basalt):
    desk = Desk(basalt)
    desk.ready("coder")
    basalt.restart(loaded=CODER)  # the same name is loaded, but not by us
    with pytest.raises(llm.ProviderUnavailable, match="was not loaded by System Factory"):
        desk.ready("reviewer_a")
    assert desk.server.owned == {}


def test_our_model_in_use_by_another_client_is_waited_for_then_left(basalt):
    desk = Desk(basalt)
    desk.ready("coder")
    basalt.busy_for = 2
    assert desk.ready("reviewer_a")["unloaded"] == [CODER]
    basalt.busy_for = 10_000
    with pytest.raises(llm.ProviderUnavailable, match="was not unloaded"):
        desk.ready("coder")
    assert basalt.loaded == ONE and set(desk.server.owned) == {ONE} and desk.server.pending is None
    assert desk.states()[-1] == (ONE, "loaded")


# ---- memory
def test_an_unknown_memory_need_never_loads(basalt):
    with pytest.raises(llm.UnsupportedRequest, match="memory use is unknown"):
        Desk(basalt, floor=None).ready("coder")
    assert basalt.log == []


def test_a_model_that_cannot_fit_does_not_cost_the_loaded_one(basalt):
    size = {"weights_mib": 15000, "kv_cache_mib": 2000, "runtime_overhead_mib": 500, "source": "fixture"}
    desk = Desk(basalt, reviewer_a={"footprint": size})
    desk.ready("coder")
    with pytest.raises(llm.ProviderUnavailable, match="needs 17500 MiB and the GPU has 16000 MiB"):
        desk.ready("reviewer_a")
    assert basalt.log == [f"load {CODER}"] and basalt.loaded == CODER


def test_memory_taken_by_other_programs_stops_the_load(basalt, monkeypatch):
    desk = Desk(basalt, floor=15500)  # 15000 are free
    with pytest.raises(llm.ProviderUnavailable, match="below the configured floor"):
        desk.ready("coder")
    monkeypatch.setattr(monitor, "sample", lambda: ())
    with pytest.raises(llm.ProviderUnavailable, match="cannot be read"):
        desk.ready("coder")
    assert basalt.log == []


def test_the_larger_of_footprint_and_floor_counts(basalt):
    size = {"weights_mib": 10000, "kv_cache_mib": 1000, "runtime_overhead_mib": 200, "source": "trial 1"}
    done = Desk(basalt, coder={"footprint": size}).ready("coder")
    assert (done["needed_vram_mib"], done["needed_vram_source"]) == (11200, "measured footprint (trial 1)")


def test_the_measured_ram_of_a_load_is_asked_for_before_it_begins(basalt):
    # the machine has 32000 MiB and 20000 are available
    done = Desk(basalt, coder={"load_ram_mib": 10000}).ready("coder")
    assert done["needed_ram_mib"] == 10000 + lifecycle.RAM_LEFT_MIB
    desk = Desk(basalt, reviewer_a={"load_ram_mib": 18500}, reviewer_b={"load_ram_mib": 31000})
    basalt.log.clear()
    with pytest.raises(llm.ProviderUnavailable, match="needs 33048 MiB of RAM and this machine has 32000"):
        desk.ready("reviewer_b")
    assert basalt.log == [] and basalt.loaded == CODER  # refused before the loaded model was given up
    with pytest.raises(llm.ProviderUnavailable, match="available RAM is 20000 MiB, below .* 20548 MiB") as e:
        desk.ready("reviewer_a")
    assert e.value.sent is False and basalt.log == [f"unload {CODER}"]


def test_the_ram_floor_still_counts_when_it_is_the_larger_one(basalt):
    desk = Desk(basalt, coder={"load_ram_mib": 1000})
    limits = desk.config.resources.model_copy(update={"min_available_ram_mib": 25000})
    desk.manager = manager_for(desk.adapter, limits, desk.models)
    with pytest.raises(llm.ProviderUnavailable, match="below the configured floor of 25000"):
        desk.ready("coder")
    assert basalt.log == []


def test_the_router_learns_what_is_loaded_only_for_a_managed_server(basalt, orch):
    desk = Desk(basalt)
    desk.ready("coder")
    assert target_session(desk.config, "coder", None)._loaded() == {("basalt", CODER)}
    unmanaged = config(basalt.url, provider={"manage_models": False})
    assert target_session(unmanaged, "coder", None)._loaded() is None
    DeviceSlot().models.path.write_text("{", encoding="utf-8")
    assert target_session(desk.config, "coder", None)._loaded() is None


def test_the_plan_for_a_server_with_one_model_is_complete_before_anything_changes():
    ours, theirs = Resident("a", None, 2.0, True), Resident("b", None, 1.0, False)
    assert alone(10, [ours], total_mib=100).unload == ("a",)
    assert alone(10, [ours, theirs], total_mib=100) == alone(10, [theirs, ours], total_mib=100)
    assert not alone(10, [ours, theirs], total_mib=100).fits
    assert not alone(10, [], total_mib=None).fits and not alone(101, [], total_mib=100).fits


# ---- failures and interruptions
def test_a_failed_load_is_reported_and_the_next_model_still_loads(basalt):
    basalt.broken = {ONE}
    desk = Desk(basalt)
    desk.ready("coder")
    with pytest.raises(llm.ProviderUnavailable, match="did not load.*out of memory") as e:
        desk.ready("reviewer_a")
    assert e.value.sent is False and desk.server == Server()
    failed = desk.models.history()[-1]
    assert (failed["state"], "out of memory" in failed["detail"]) == ("failed", True)
    assert desk.ready("reviewer_b")["action"] == "loaded"
    basalt.broken = set()
    assert desk.ready("reviewer_a")["action"] == "loaded"  # a failure is not remembered against the model


@pytest.mark.parametrize("reason", ["cancelled", "stopped", "timeout"])
def test_an_interrupted_load_is_followed_to_its_end_by_the_next_call(basalt, reason):
    basalt.load_seconds = 4.0  # longer than an abandoned sender is waited for
    desk = Desk(basalt)
    began = time.monotonic()

    def stop() -> None:
        if reason == "cancelled" and time.monotonic() - began > 0.3:
            raise Cancelled("stop")
        if reason == "stopped" and time.monotonic() - began > 0.3:  # as chat and the idle unloader stop
            raise llm.ProviderError("stopped while waiting", sent=False)

    with pytest.raises((Cancelled, llm.ProviderError)):
        desk.ready("coder", timeout=0.3 if reason == "timeout" else 10, stop=stop)
    assert desk.server.pending is not None and desk.server.pending.action == "load"
    assert desk.states()[-1] == (CODER, "cancelled" if reason == "cancelled" else "unknown")
    assert basalt.loading == CODER  # the server does not care that we left
    assert desk.ready("coder") == {"action": "kept", "ours": True}  # waited for it, and knows that it is ours
    assert basalt.log == [f"load {CODER}"] and desk.server.pending is None


def test_a_lost_connection_during_a_load_leaves_the_end_open(basalt):
    basalt.drop_answer = True
    desk = Desk(basalt)
    with pytest.raises(llm.ChangeUnfinished, match="connection was lost") as e:
        desk.ready("coder")
    assert e.value.sent is False and desk.server.pending is not None
    basalt.drop_answer = False
    assert desk.ready("reviewer_a")["unloaded"] == [CODER]


def test_a_restart_during_a_load_ends_the_open_change(basalt):
    desk = Desk(basalt)
    DeviceSlot().models.write(desk.key, Server({}, Pending("load", CODER, str(basalt.started), time.time())))
    basalt.restart(loaded=CODER)
    assert desk.ready("coder") == {"action": "kept", "ours": False}
    assert desk.server == Server()


def test_a_server_that_is_gone_keeps_the_open_change(basalt):
    desk = Desk(basalt)
    pending = Pending("unload", CODER, "1", time.time())
    DeviceSlot().models.write(desk.key, Server({}, pending))
    basalt.server.shutdown()
    basalt.server.server_close()
    with pytest.raises(llm.ChangeUnfinished):
        desk.ready("coder")
    assert desk.server.pending == pending


def test_a_change_that_never_left_this_machine_is_not_open(basalt, monkeypatch):
    desk = Desk(basalt)

    def refused(*args, **kw):
        raise llm.ProviderUnavailable("refused", sent=False)

    monkeypatch.setattr(type(desk.adapter), "load", refused)
    with pytest.raises(llm.ProviderUnavailable, match="refused"):
        desk.ready("coder")
    assert desk.server == Server() and desk.states()[-1] == (CODER, "unloaded")


def test_an_unfinished_change_blocks_every_other_use_of_the_gpu(tmp_path):
    slot, call = DeviceSlot(), {"call_id": "c", "model": "m"}
    slot.models.write("http://a/v1", Server({"other": Owned("1", 0.0)}, Pending("load", "big", "1", 0.0)))
    with pytest.raises(DeviceUncertain, match="load of big at http://a/v1 was interrupted"):
        slot.acquire(call, timeout=1, check=lambda: None)
    assert not slot.held()
    slot.acquire(call, timeout=1, check=lambda: None, settles="http://a/v1").release(completion_known=True)
    cleared = slot.release_by_operator("dana", "server stopped")
    assert cleared is not None and cleared["models"]["http://a/v1"]["model"] == "big"
    slot.acquire(call, timeout=1, check=lambda: None).release(completion_known=True)
    assert set(slot.models.server("http://a/v1").owned) == {"other"}


def test_a_damaged_register_stops_every_call_until_a_person_clears_it():
    slot = DeviceSlot()
    slot.directory.mkdir(parents=True, exist_ok=True)
    for text in ("{", "[]", '{"a": {"owned": 3}}'):
        slot.models.path.write_text(text, encoding="utf-8")
        with pytest.raises(DeviceUncertain, match="cannot be read"):
            slot.acquire({"call_id": "c"}, timeout=1, check=lambda: None)
        assert slot.release_by_operator("dana", "checked") is not None
        slot.acquire({"call_id": "c"}, timeout=1, check=lambda: None).release(completion_known=True)


CRASH = """
import os, sys, threading
from systemfactory.v2.config.load import parse
from systemfactory.v2.providers.service import connect, manager_for, verifier
from systemfactory.v2.resources import monitor
from systemfactory.v2.resources.device import DeviceSlot
from tests.v2.fake_basalt import FakeBasalt
monitor.sample = FakeBasalt().sample
config = parse(sys.stdin.read())
adapter = connect(config.providers[0])
target = config.assignments[0].primary
DeviceSlot().acquire({"call_id": "dying", "model": target.model_id}, timeout=5, check=lambda: None, settles=adapter.base_url)
threading.Timer(1.0, lambda: os._exit(1)).start()
manager_for(adapter, config.resources, None).make_ready(target, verifier(target, needs_schema=False), timeout=60, should_stop=lambda: None)
"""


def test_a_process_that_dies_during_a_load_is_recovered_from(basalt, orch):
    basalt.load_seconds = 3.0
    settings = config(basalt.url)
    died = subprocess.run([sys.executable, "-B", "-c", CRASH], input=settings.model_dump_json(), text=True,
                          capture_output=True, cwd=Path(__file__).parents[2], timeout=60)
    assert died.returncode == 1 and basalt.loading == CODER, died.stderr
    res, _ = ask(settings, orch, "coder")
    assert res.content == basalt.reply and basalt.log == [f"load {CODER}", f"chat {CODER}"]


# ---- through the recorded call path
def ask(settings: WorkflowConfig, orch, role: str, models: ModelActivity | None = None):
    wf = orch.submit("t", "b", config=settings)
    recorder = context(orch, wf).recorder(1, role)
    recorder.models = models
    return target_session(settings, role, recorder).ask([{"role": "user", "content": "hi"}], schema=SCHEMA, purpose="t")


def test_coder_and_reviewers_take_turns_and_the_record_says_what_it_cost(basalt, orch):
    settings = config(basalt.url)
    basalt.load_seconds = 0.1
    calls = [ask(settings, orch, role)[1] for role in ("coder", "coder", "reviewer_a", "reviewer_b", "coder")]
    assert basalt.log == [f"load {CODER}", f"chat {CODER}", f"chat {CODER}", f"unload {CODER}", f"load {ONE}",
                          f"chat {ONE}", f"unload {ONE}", f"load {TWO}", f"chat {TWO}", f"unload {TWO}",
                          f"load {CODER}", f"chat {CODER}"]
    changes = [c["model_details"]["lifecycle"] for c in calls]
    assert [c["action"] for c in changes] == ["loaded", "kept", "loaded", "loaded", "loaded"]
    assert calls[0]["load_seconds"] >= 0.1 and calls[1]["load_seconds"] == 0.0
    for c in calls:
        shown = _call_span(c)["detail"]
        spent = c["model_details"]["lifecycle"].get("load_seconds", 0) + c["model_details"]["lifecycle"].get("unload_seconds", 0)
        assert shown["managed"] and not shown["unsent"] and spent <= shown["sent_seconds"] <= c["finished_at"] - c["started_at"]


def test_the_time_of_sending_is_derived_for_older_managed_records_only():
    row = {"started_at": 100.0, "finished_at": 130.0, "runtime_seconds": 5.0}
    assert _sent_seconds(row, {"lifecycle": {}}) == 25.0
    assert _sent_seconds(row, {"lifecycle": {}, "sent_at": 120.0}) == 20.0
    assert _sent_seconds(row, {}) is None and _sent_seconds(row, {"lifecycle": {}, "sent_at": None}) is None
    assert _sent_seconds({**row, "runtime_seconds": None}, {"lifecycle": {}}) is None


def test_two_workflows_share_the_gpu_one_request_and_one_model_at_a_time(basalt, orch):
    basalt.load_seconds, basalt.chat_seconds = 0.05, 0.05
    settings, failures = config(basalt.url), []

    def work(role: str) -> None:
        try:
            for _ in range(3):
                ask(settings, orch, role)
        except Exception as e:  # noqa: BLE001
            failures.append(e)

    threads = [threading.Thread(target=work, args=(r,)) for r in ("coder", "reviewer_a")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert failures == [] and basalt.most_at_once == 1
    assert len([x for x in basalt.log if x.startswith("chat")]) == 6 and not any("NOT LOADED" in x for x in basalt.log)


def test_a_failed_load_sends_and_charges_nothing(basalt, orch):
    basalt.broken = {CODER}
    settings = config(basalt.url)
    with pytest.raises(llm.ProviderUnavailable, match="did not load"):
        ask(settings, orch, "coder")
    with orch.store._conn() as c:
        assert [r[0] for r in c.execute("SELECT status FROM ledger")] == ["unsent"]
        details = json.loads(c.execute("SELECT model_details FROM llm_calls").fetchone()[0])
    assert details["sent_at"] is None
    assert basalt.log == [f"load {CODER}"] and DeviceSlot().note() is None


def test_an_interrupted_load_stops_calls_to_other_servers(basalt, orch):
    adapter = connect(config(basalt.url).providers[0])
    DeviceSlot().models.write(adapter.base_url, Server({}, Pending("load", CODER, "1", time.time())))
    with FakeOllama([]) as ollama, pytest.raises(llm.CapacityUncertain, match="was interrupted"):
        other = plain_config(ollama.url)
        wf = orch.submit("t", "b", config=other)
        target_session(other, "coder", context(orch, wf).recorder(1, "coder")).ask(
            [{"role": "user", "content": "hi"}], schema=SCHEMA, purpose="t")


def test_a_crash_during_a_load_is_retried_here_and_not_sent_elsewhere(basalt, orch):
    basalt.drop_answer = True
    with FakeOllama([]) as ollama:
        raw = config(basalt.url).model_dump(mode="json")
        raw["providers"].append({**plain_config(ollama.url).providers[0].model_dump(mode="json"), "id": "other"})
        raw["data"]["source_to"].append("other")
        raw["assignments"][0]["alternatives"] = [{"reasons": ["unavailable"], "target": {
            **raw["assignments"][0]["primary"], "provider_id": "other"}}]
        settings = parse(json.dumps(raw))
        with pytest.raises(llm.ChangeUnfinished, match="connection was lost"):
            ask(settings, orch, "coder")
        basalt.server.shutdown()
        basalt.server.server_close()
        with pytest.raises(llm.ChangeUnfinished, match="interrupted") as e:  # still down: still not a person's problem
            ask(settings, orch, "coder")
        assert not isinstance(e.value, llm.NEEDS_HUMAN) and ollama.chat_requests == []


def test_an_unmanaged_server_is_never_changed(basalt, orch):
    with pytest.raises(llm.ProviderUnavailable, match="does not load models"):
        ask(config(basalt.url, provider={"manage_models": False}), orch, "coder")
    assert basalt.log == []


def test_steps_get_time_for_the_loads_they_may_need(basalt):
    options = {"v2": snapshot(config(basalt.url, provider={"load_timeout_seconds": 200}))}
    assert [load_allowance(options, s) for s in ("coding", "review", "testing")] == [200, 400, 0]
    assert load_allowance({}, "coding") == 0
    assert load_allowance({"v2": snapshot(config(basalt.url, provider={"manage_models": False}))}, "coding") == 0


@needs_docker
def test_a_workflow_with_three_models_switches_between_coder_and_reviewers(basalt, orch):
    basalt.replies = {CODER: json.dumps(FIX), ONE: REVIEW, TWO: REVIEW}
    wf = submit_sample(orch, "shipping", config=config(basalt.url))
    run_all(orch)
    # both models approved without checking anything: the evidence rules, not their verdict, stop the workflow
    assert orch.store.workflow(wf)["state"] == WF.BLOCKED
    assert {c["role"]: c["model"] for c in orch.store.get_llm_calls(wf)} == {
        "coding": CODER, "reviewer-a": ONE, "reviewer-b": TWO}
    assert basalt.log[:8] == [f"load {CODER}", f"chat {CODER}", f"unload {CODER}", f"load {ONE}", f"chat {ONE}",
                              f"unload {ONE}", f"load {TWO}", f"chat {TWO}"]
    assert basalt.most_at_once == 1 and not any("NOT LOADED" in x for x in basalt.log)
    assert (TWO, "loaded") in [(o["model"], o["state"]) for o in orch.models.history()]


# ---- chat
def test_chat_loads_its_model_and_a_stop_during_the_load_is_followed_up(basalt, tmp_path):
    models = ModelActivity()
    chat = Chat(Conversations(tmp_path / "chat.db"), ConfigStore(config(basalt.url)), models)
    ident = chat.conversations.create("t", None)["id"]
    basalt.load_seconds = 4.0
    parts = chat.send(ident, "hi", "coder", ())
    while basalt.loading is None:
        time.sleep(0.02)
    assert chat.stop(ident)
    assert list(parts)[-1]["status"] == "stopped" and basalt.loading == CODER
    pending = DeviceSlot().models.server(f"{basalt.url}/v1").pending
    assert pending is not None and pending.model == CODER
    done = list(chat.send(ident, "again", "coder", ()))
    assert done[-1]["status"] == "complete" and basalt.log == [f"load {CODER}", f"chat {CODER}"]
    assert DeviceSlot().models.server(f"{basalt.url}/v1").owned and models.history()[-1]["state"] == "loaded"


# ---- idle time and the operator's commands
def test_an_idle_model_of_ours_is_unloaded_and_a_busy_slot_is_left_alone(basalt):
    desk = Desk(basalt, provider={"unload_idle_seconds": 60})
    assert idle.unload_idle(desk.config, None) == [] and basalt.reads == []  # nothing of ours: no contact
    desk.ready("coder")
    assert idle.unload_idle(desk.config, None) == [] and basalt.loaded == CODER
    known = desk.server
    DeviceSlot().models.write(desk.key, Server({CODER: Owned(known.owned[CODER].run, time.time() - 61)}))
    grant = DeviceSlot().acquire({"call_id": "x"}, timeout=1, check=lambda: None)
    assert idle.unload_idle(desk.config, None) == [] and basalt.loaded == CODER
    grant.release(completion_known=True)
    assert idle.unload_idle(desk.config, desk.models) == [CODER]
    assert basalt.loaded is None and desk.states()[-1] == (CODER, "unloaded")


def test_the_view_learns_what_another_process_loaded_and_unloaded(basalt):
    desk, here = Desk(basalt), ModelActivity()  # `desk` reports to its own view, as another process does
    ours = idle.follow_register(desk.config, here, None)
    desk.ready("coder")
    ours = idle.follow_register(desk.config, here, ours)
    slot = DeviceSlot()
    slot.models.write(desk.key, slot.models.server(desk.key).begin("unload", CODER, str(basalt.started)))
    assert idle.follow_register(desk.config, here, ours) == ours  # not known yet how it ends
    slot.models.write(desk.key, Server())
    idle.follow_register(desk.config, here, ours)
    assert [(o["model"], o["state"], o["source"]) for o in here.history()] == [
        (CODER, "loaded", idle.REGISTER_SOURCE), (CODER, "unloaded", idle.REGISTER_SOURCE)]


def test_a_cut_off_call_does_not_keep_an_idle_model_loaded(basalt):
    desk = Desk(basalt, provider={"unload_idle_seconds": 1})
    desk.ready("coder")
    DeviceSlot().models.write(desk.key, Server({CODER: Owned(str(basalt.started), time.time() - 60)}))
    DeviceSlot().acquire({"call_id": "x"}, timeout=1, check=lambda: None).release(completion_known=False)
    assert idle.unload_idle(desk.config, None) == [CODER]


def test_the_idle_unloader_runs_only_when_configured_and_survives_failures(basalt, monkeypatch):
    monkeypatch.setattr(idle, "LOOK_SECONDS", 0.02)
    looks = []

    def fail(*args, **kw):
        looks.append(1)
        raise OSError("disk")

    monkeypatch.setattr(idle, "unload_idle", fail)
    for settings, expected in ((None, False), (config(basalt.url), False),
                               (config(basalt.url, provider={"unload_idle_seconds": 1}), True)):
        looks.clear()
        unloader = idle.IdleUnloader(settings, ModelActivity())
        unloader.start()
        time.sleep(0.2)
        unloader.stop()
        assert (len(looks) > 1) is expected


def test_the_models_command_follows_the_same_rules(basalt, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path / "data"))
    file = tmp_path / "config.json"
    file.write_text(config(basalt.url).model_dump_json(), encoding="utf-8")

    def run(*args: str) -> tuple[int, str, str]:
        with pytest.raises(SystemExit) as done:
            cli.main(["models", *args, "--config", str(file)])
        return (done.value.code, *capsys.readouterr())

    assert run("load")[0] == 1 and run("load", "--role", "coder")[0] == 0
    (row,) = json.loads(run("status")[1])
    assert [m["loaded_by_system_factory"] for m in row["models"]] == [True, False, False] and row["managed"]
    assert json.loads(run("unload")[1]) == {"basalt": {"unloaded": [CODER]}} and basalt.loaded is None
    basalt.loaded = TWO
    code, _, said = run("load", "--role", "coder")
    assert code == 1 and "was not loaded by System Factory" in said and DeviceSlot().note() is None


# ---- telemetry
def test_figures_are_read_only_while_a_request_runs_and_carry_no_text(basalt, orch):
    basalt.load_seconds = basalt.chat_seconds = 0.4
    models = ModelActivity()
    ask(config(basalt.url), orch, "coder", models)
    seen = models.history()
    assert [(o["state"], o["percent"]) for o in seen] == [("requested", None), ("loading", 40.0), ("loaded", None)]
    kinds = dict(models.after(0)[1])
    assert (kinds["progress"]["stage"], kinds["progress"]["tokens_per_second"]) == ("generating", 31.5)
    assert kinds["cells"]["activity"] == (0.0, 3.0, 1.0)
    assert "PRIVATE" not in json.dumps([models.history(), kinds])
    time.sleep(0.2)
    before = len(basalt.reads)
    time.sleep(0.3)
    assert len(basalt.reads) == before
    assert not any(r.startswith(("/status", "/api")) for r in basalt.reads)


def test_unreadable_figures_never_disturb_the_request(basalt, orch, monkeypatch):
    tries = []

    def broken() -> tuple[int, object]:
        tries.append(1)
        return 200, "not the expected shape"

    monkeypatch.setattr(basalt, "_slots", broken)
    monkeypatch.setattr(basalt, "_metrics", lambda: (500, {}))
    basalt.chat_seconds = 0.4
    models = ModelActivity()
    assert ask(config(basalt.url), orch, "coder", models)[0].content == basalt.reply
    assert tries and all(kind == "model" for kind, _ in models.after(0)[1])


def test_a_failing_look_is_given_up_after_three_tries():
    tries = []

    def look() -> None:
        tries.append(1)
        raise OSError("gone")

    with watch.Watch(((0.01, look),)):
        time.sleep(0.3)
    assert len(tries) == watch.MAX_FAILURES


def test_the_worker_reports_into_the_view_of_its_process(orch):
    from systemfactory.api import create_app
    app = create_app(orch.settings, start_worker=False)
    assert app.state.models is app.state.orch.models
    assert app.state.worker.concurrency == orch.settings.concurrency
    managed = create_app(orch.settings, start_worker=False, config=config("http://127.0.0.1:9"))
    assert managed.state.worker.concurrency == 1  # two workflows would swap at every turn
    assert device.default_dir() == DeviceSlot().models.path.parent
