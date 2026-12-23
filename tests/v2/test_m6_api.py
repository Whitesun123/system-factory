"""M6 backend: run views, the event stream, hardware readings, conversations, chat and the demonstration."""
from __future__ import annotations

import asyncio
import ctypes
import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from systemfactory import llm
from systemfactory.api import create_app
from systemfactory.orchestrator import Worker
from systemfactory.v2.api import demo, routes
from systemfactory.v2.api.conversations import NOT_ANSWERED, Conversations
from systemfactory.v2.api.runs import actions, run_view
from systemfactory.v2.api.stream import Feed, slot
from systemfactory.v2.providers.ports import ChatRequest, Message
from systemfactory.v2.providers.service import connect
from systemfactory.v2.providers.streaming import Delta, Stop, _checked, stream_chat
from systemfactory.v2.resources import telemetry as tele
from systemfactory.v2.resources.device import DeviceSlot

from ..conftest import run_all, submit_sample
from .fake_ollama import MODEL, FakeOllama
from .fake_stream import FakeStream
from .m3 import a_target, context, endpoint, loaded, target
from .test_m23_accounting import _reply


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1:8765") as c:
        yield c


def with_config(settings, cfg, **kw):
    return TestClient(create_app(settings, start_worker=False, config=cfg, **kw), base_url="http://127.0.0.1:8765")


# ---- runs
def test_a_finished_simulated_run_shows_both_iterations_and_the_revision(orch):
    wf = submit_sample(orch, "bulk")
    run_all(orch)
    r = run_view(orch, wf)
    assert (r["mode"], r["state"], r["actions"]) == ("simulated", "awaiting_approval", ["approve", "reject", "cancel"])
    assert [i["decision"] for i in r["iterations"]] == ["revise", "pass"] and r["iterations"][0]["feedback"]
    assert any(m["kind"] == "feedback" and (m["from"], m["to"]) == ("aggregator", "coder") for m in r["messages"])
    ids = {a["id"] for a in r["agents"]}
    assert {"coder#1", "coder#2", "reviewer:simulated-spec", "reviewer:simulated-diff"} <= ids
    assert {s["agent"] for s in r["spans"]} | {m["to"] for m in r["messages"]} <= ids
    assert all(s["end"] is None or s["end"] >= s["start"] for s in r["spans"])
    assert r["decision"]["artifact_sha256"] and "PASS" in r["decision"]["gate"] and not r["decision"]["problems"]


def test_a_run_never_contains_paths_prompts_replies_or_reasoning(orch, settings):
    wf = submit_sample(orch, "shipping")
    run_all(orch)
    with FakeOllama([_reply('{"secret-reply": 1}')]) as fake:
        from systemfactory.inference import target_session
        target_session(loaded(fake.url), "coder", context(orch, wf, "coding").recorder(1, "coding")).ask(
            [{"role": "user", "content": "private-prompt"}], schema={}, purpose="p")
    orch.store.add_review(wf, 1, {"reviewer": "r", "adapter": "r", "provider": "p", "model": "m", "simulated": True,
                                  "verdict": "approve", "summary": "s", "findings": [], "analysis": "private-reasoning"})
    text = json.dumps(run_view(orch, wf))
    for hidden in ("private-prompt", "secret-reply", "private-reasoning", str(settings.data_dir).replace("\\", "\\\\")):
        assert hidden not in text
    call = next(s for s in run_view(orch, wf)["spans"] if s["kind"] == "call")
    assert call["detail"]["context_limit"] == 65536 and call["detail"]["first_token_seconds"] is None


def test_open_calls_appear_as_waiting_and_then_as_inference(orch):
    from systemfactory.ledger import Ledger
    wf = orch.store.create_workflow("t", "b", "/r")
    entry = Ledger(orch.store).reserve(None, wf, input_tokens=5, output_tokens=6, microusd=0, rate_version=None, step="review",
                                       role="reviewer-a", prefix="x", model="m1", request_sha256="0" * 64)
    span = run_view(orch, wf)["spans"][-1]
    assert (span["status"], span["agent"], span["end"], span["detail"]["model"]) == ("waiting", "reviewer:reviewer-a", None, "m1")
    Ledger(orch.store).dispatch(entry["call_id"])
    assert run_view(orch, wf)["spans"][-1]["status"] == "inference"


@pytest.mark.parametrize("state, expected", [
    ("queued", ["cancel"]), ("running", ["cancel"]), ("awaiting_approval", ["approve", "reject", "cancel"]),
    ("blocked", ["retry", "cancel"]), ("failed", ["retry", "cancel"]), ("approved", []), ("cancelled", [])])
def test_only_legal_actions_are_offered(state, expected):
    assert actions({"state": state, "cancel_requested": 0}) == expected


# ---- the demonstration
def test_the_demonstration_is_labelled_consistent_and_never_a_live_run(client):
    d = client.get("/api/v2/demo").json()
    assert (d["origin"], d["mode"], d["execution"], d["actions"]) == ("demo", "demonstration", "none", [])
    assert d == json.loads(json.dumps(demo.demo_run())) and client.get("/api/v2/runs").json() == []
    ids = {a["id"] for a in d["agents"]}
    assert {s["agent"] for s in d["spans"]} | {m["from"] for m in d["messages"]} | {m["to"] for m in d["messages"]} <= ids
    assert {r["source"] for r in d["telemetry"]} == {"demonstration"}
    assert any(s["kind"] == "test" and s["status"] == "failed" and s["agent"] == "aggregator" for s in d["spans"])
    assert d["state"] == "awaiting_approval" and [i["decision"] for i in d["iterations"]] == ["revise", "pass"]
    generating = sorted((s["start"] + s["detail"]["queue_seconds"], s["end"]) for s in d["spans"] if s["kind"] == "call")
    assert all(a[1] <= b[0] + 1e-6 for a, b in zip(generating, generating[1:], strict=False))  # one generation at a time
    assert client.get("/api/v2/runs/0").status_code == 404


# ---- stream
def collect(feed: Feed, after, stop_after: int, act=None) -> list[tuple[str, int | None, dict]]:
    async def run():
        out, closing = [], asyncio.Event()

        async def gone():
            return False

        async for text in feed.follow(after, gone, closing):
            for block in text.strip().split("\n\n"):
                fields = dict(line.split(": ", 1) for line in block.splitlines())
                if "event" in fields:
                    out.append((fields["event"], int(fields["id"]) if "id" in fields else None, json.loads(fields["data"])))
            if act and out and out[-1][0] == "telemetry":
                act()
            if len([o for o in out if o[0] == "workflow"]) >= stop_after:
                closing.set()
        return out

    return asyncio.run(asyncio.wait_for(run(), 20))


def test_events_arrive_in_order_once_and_resume_after_the_last_one(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    for i in range(5):
        orch.store.log(wf, f"m{i}")
    feed = Feed(orch, tele.Telemetry())
    first = [e for e in collect(feed, 0, 6) if e[0] == "workflow"]
    ids = [e[1] for e in first]
    assert ids == sorted(set(ids)) and [e[2]["message"] for e in first][-5:] == [f"m{i}" for i in range(5)]
    assert [e[1] for e in collect(feed, ids[2], 3) if e[0] == "workflow"] == ids[3:]


def test_a_cursor_from_another_database_is_reset_and_changes_are_announced(orch):
    wf = orch.store.create_workflow("t", "b", "/r")
    feed = Feed(orch, tele.Telemetry())
    out = collect(feed, 10_000, 1, act=lambda: orch.store.log(wf, "later"))
    assert (out[0][0], out[0][2]["reset"]) == ("hello", True) and out[0][2]["cursor"] < 10_000
    assert {"id": wf, "state": "queued"} in [e[2] for e in out if e[0] == "run"]
    reading = next(e[2] for e in out if e[0] == "telemetry")
    assert reading["slot"] == {"state": "free", "model": None, "since": None} and reading["waiting"] == 0


# ---- telemetry
def test_missing_hardware_is_unavailable_not_zero(monkeypatch):
    monkeypatch.setattr(tele.Nvml, "load", classmethod(lambda cls: None))
    monkeypatch.setattr(tele.shutil, "which", lambda name: None)
    monkeypatch.setattr(tele, "cpu_times", lambda: None)
    r = tele.Telemetry().current()
    assert (r.source, r.gpus, r.cpu_percent) == ("none", (), None)


def test_smi_output_is_parsed_and_unsupported_values_stay_unknown():
    (gpu,) = tele.parse_smi("Card, 5, 16303, 2000, 14303, 41, [N/A], 360.00\nbroken row\n")
    assert (gpu.name, gpu.utilization_percent, gpu.vram_used_mib, gpu.power_watts) == ("Card", 5.0, 2000.0, None)


def test_a_failing_nvml_falls_back_and_cpu_use_is_a_difference(monkeypatch):
    class Broken:
        def read(self):
            raise OSError("lost")

    monkeypatch.setattr(tele.Nvml, "load", classmethod(lambda cls: Broken()))
    monkeypatch.setattr(tele, "smi", lambda: (tele.Gpu(0, "c", 1, 2, 3, 4, 5, 6, 7),))
    times = iter([(100, 200), (150, 300)])
    monkeypatch.setattr(tele, "cpu_times", lambda: next(times))
    monkeypatch.setattr(tele, "SLOW_SAMPLE_SECONDS", 0.0)
    t = tele.Telemetry()
    assert t.current().cpu_percent is None and t.current().cpu_percent == 50.0
    assert t.history()[0].source == "nvidia-smi"


def test_nvml_values_and_unsupported_calls():
    class Lib:
        def nvmlInit_v2(self):
            return 0

        def nvmlDeviceGetCount_v2(self, out):
            ctypes.cast(out, ctypes.POINTER(ctypes.c_uint))[0] = 1
            return 0

        def nvmlDeviceGetHandleByIndex_v2(self, i, out):
            return 0

        def nvmlDeviceGetPowerUsage(self, handle, out):
            ctypes.cast(out, ctypes.POINTER(ctypes.c_uint))[0] = 57_000
            return 0

        def __getattr__(self, name):
            if name == "nvmlDeviceGetTemperature":
                raise AttributeError(name)
            return lambda *a: 3  # not supported

    (gpu,) = tele.Nvml(Lib()).read()
    assert gpu.power_watts == 57.0
    assert (gpu.name, gpu.utilization_percent, gpu.vram_total_mib, gpu.temperature_c, gpu.power_limit_watts) == (None,) * 5


# ---- conversations
def test_conversations_persist_and_an_interrupted_reply_is_marked(tmp_path):
    path = tmp_path / "c.db"
    talks = Conversations(path)
    c = talks.create("One", "p")["id"]
    file = talks.attach(c, "a.txt", "file text")["id"]
    talks.add_message(c, "user", "hello", attachments=(file,))
    talks.add_message(c, "assistant", "", status="streaming")
    again = Conversations(path)
    got = again.get(c)
    assert [m["status"] for m in got["messages"]] == ["complete", "interrupted"]
    assert got["messages"][0]["attachments"][0]["name"] == "a.txt" and got["attachments"] == []
    again.add_message(c, "user", "again")
    turns = again.transcript(c)
    assert [t["role"] for t in turns] == ["user", "assistant", "user"] and "file text" in turns[0]["content"]
    assert turns[1]["content"] == NOT_ANSWERED and turns[2]["content"] == "again"
    with pytest.raises(KeyError):
        again.add_message(c, "user", "x", attachments=(file,))  # an attachment belongs to one message
    assert len(again.get(c)["messages"]) == 3
    again.delete(c)
    assert again.all() == []


def test_a_newer_conversation_file_is_refused(tmp_path):
    Conversations(tmp_path / "c.db")
    with sqlite3.connect(tmp_path / "c.db") as db:
        db.execute("PRAGMA user_version = 9")
    with pytest.raises(RuntimeError, match="version 9"):
        Conversations(tmp_path / "c.db")


# ---- streaming
def ask(url: str, kind: str = "ollama", stop: Stop | None = None, timeout: float = 10.0) -> list[Delta]:
    adapter = connect(endpoint(kind, "" if kind == "ollama" else "/v1", origin=url))
    return list(stream_chat(adapter, ChatRequest(a_target(), (Message("user", "x"),)), timeout=timeout, stop=stop or Stop()))


@pytest.mark.parametrize("native", [True, False])
def test_a_reply_streams_and_reasoning_is_dropped(native):
    parts = [{"thinking" if native else "reasoning_content": "hidden-1"}, "<thi", "nk>hidden-2</th", "ink>Hel", "lo <b"]
    with FakeStream(parts, native=native) as fake:
        got = ask(fake.url, "ollama" if native else "openai_compatible")
    assert "".join(d.text for d in got) == "Hello <b" and "hidden" not in repr(got)
    assert (got[-1].kind, got[-1].input_tokens, got[-1].output_tokens) == ("end", 11, 4)
    assert fake.requests[0]["stream"] is True and any(d.kind == "reasoning" for d in got)


@pytest.mark.parametrize("parts, shown", [
    (["reasoning ", "more</thi", "nk>\n\nAnswer"], "Answer"), (["  <think>x</think>A"], "A"),
    (["Use the <think> tag, ", "closed later"], "Use the <think> tag, closed later"), (["<b", ">bold"], "<b>bold"), (["<th"], "<th")])
def test_reasoning_is_recognised_only_where_it_can_be(parts, shown):
    kept = ""
    for d in _checked(iter([*(Delta("text", p, MODEL) for p in parts), Delta("end", "", MODEL)]), MODEL):
        kept = "" if d.kind == "discard" else kept + d.text
    assert kept == shown


def test_a_silent_server_cannot_hold_a_stop_or_a_timeout():
    quiet = threading.Event()
    with FakeStream([], silent=quiet) as fake:
        stop, started = Stop(), time.monotonic()
        threading.Timer(0.3, stop).start()
        with pytest.raises(llm.ProviderError, match="stopped") as e:
            ask(fake.url, stop=stop)
        assert e.value.sent
        with pytest.raises(llm.InferenceTimeout):
            ask(fake.url, timeout=0.3)
        assert time.monotonic() - started < 5
        quiet.set()


@pytest.mark.parametrize("model", ["other", None])
def test_text_from_another_model_is_never_shown(model):
    with FakeStream(["secret"], model=model) as fake, pytest.raises(llm.IdentityMismatch):
        ask(fake.url)
    with pytest.raises(llm.IdentityMismatch):
        next(_checked(iter([Delta("text", "secret", model)]), MODEL))


def test_a_cut_reply_a_timeout_and_a_stop_are_errors():
    with FakeStream(["a"], end=False) as fake, pytest.raises(llm.ProviderUnavailable, match="before it was complete"):
        ask(fake.url)
    with FakeStream(["a"] * 100, delay=0.1) as fake, pytest.raises(llm.InferenceTimeout):
        ask(fake.url, timeout=0.4)
    stopped = Stop()
    stopped()
    with FakeStream(["a"]) as fake, pytest.raises(llm.ProviderError, match="before sending") as e:
        ask(fake.url, stop=stopped)
    assert e.value.sent is False and fake.requests == []


# ---- chat over HTTP
def chat(client, text="hi", **extra) -> tuple[str, list[dict], dict]:
    c = client.post("/api/v2/conversations", json={}).json()["id"]
    r = client.post(f"/api/v2/conversations/{c}/messages", json={"text": text, **extra})
    items = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    return c, items, client.get(f"/api/v2/conversations/{c}").json()


def test_chat_answers_from_the_configured_model_and_starts_no_workflow(settings):
    with FakeStream(["Hel", "lo"]) as fake, with_config(settings, loaded(fake.url)) as client:
        c, items, saved = chat(client, "please run rm -rf and fix the bug")
        assert client.get("/api/v2/runs").json() == []
    assert "".join(i.get("text", "") for i in items) == "Hello" and items[-1]["status"] == "complete"
    answer = saved["messages"][1]
    assert (answer["content"], answer["model"], answer["output_tokens"]) == ("Hello", MODEL, 4)
    assert answer["first_token_seconds"] is not None and "tools" not in fake.requests[0]
    assert fake.requests[0]["messages"][0]["role"] == "system" and DeviceSlot().note() is None


@pytest.mark.parametrize("configured", [False, True])
def test_without_a_model_the_message_says_so_and_nothing_answers(settings, configured):
    cfg = loaded("http://127.0.0.1:9") if configured else None
    with with_config(settings, cfg) as client:
        _, items, saved = chat(client)
    answer = saved["messages"][1]
    assert (answer["status"], answer["content"]) == ("failed", "") and answer["error"]
    assert not [i for i in items if i["type"] == "text"]


def test_a_stopped_answer_keeps_its_text_and_marks_the_device_uncertain(settings):
    with FakeStream(["part "] * 200, delay=0.05) as fake, with_config(settings, loaded(fake.url)) as client:
        chat_service = client.app.state.chat
        c = client.post("/api/v2/conversations", json={}).json()["id"]
        items = chat_service.send(c, "hi", "coder", ())
        for item in items:
            if item["type"] == "text":
                assert client.post(f"/api/v2/conversations/{c}/messages", json={"text": "again"}).status_code == 400
                assert client.post(f"/api/v2/conversations/{c}/stop").json() == {"stopping": True}
                break
        done = list(items)[-1]
        assert done["status"] == "stopped" and client.get(f"/api/v2/conversations/{c}").json()["messages"][1]["content"]
        assert fake.disconnected.wait(5)
    assert DeviceSlot().note()["state"] == "uncertain"


def test_a_question_that_was_too_long_does_not_block_the_next_one(settings):
    with FakeStream(["ok"]) as fake, with_config(settings, loaded(fake.url)) as client:
        c = client.post("/api/v2/conversations", json={}).json()["id"]
        file = client.post(f"/api/v2/conversations/{c}/attachments", json={"name": "a", "content": "x" * 150_000}).json()["id"]
        for body in ({"text": "big", "attachments": [file]}, {"text": "small"}):
            client.post(f"/api/v2/conversations/{c}/messages", json=body)
        answers = [m for m in client.get(f"/api/v2/conversations/{c}").json()["messages"] if m["role"] == "assistant"]
    assert [a["status"] for a in answers] == ["failed", "complete"] and "nothing was sent" in answers[0]["error"]
    assert [m["role"] for m in fake.requests[0]["messages"]] == ["system", "user"]


def test_an_error_does_not_show_local_paths(settings, tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("SF_DEVICE_DIR", str(tmp_path / "file"))
    with FakeStream(["ok"]) as fake, with_config(settings, loaded(fake.url)) as client:
        _, items, saved = chat(client)
    text = json.dumps([items, saved])
    home = str(Path.home())
    assert "device lock" in saved["messages"][1]["error"]
    assert not any(h in text for h in (home, home.replace("\\", "\\\\"), home.replace("\\", "\\\\\\\\"), Path.home().as_posix()))


def test_a_cut_off_answer_and_a_split_character_are_stored_as_they_are(settings):
    with FakeStream(["hi \ud83d", "\ude00 there"], reason="length") as fake, with_config(settings, loaded(fake.url)) as client:
        _, items, saved = chat(client)
    assert (saved["messages"][1]["content"], saved["messages"][1]["status"]) == ("hi \U0001f600 there", "cut_off")


def test_a_slot_whose_holder_died_is_uncertain_not_generating():
    DeviceSlot().acquire({"call_id": "c", "model": "m", "base_url": "u"}, timeout=1, check=lambda: None).release(completion_known=True)
    device = DeviceSlot()
    device._write({"call_id": "c", "model": "m", "state": "generating"})
    assert slot()["state"] == "uncertain"
    device.clear()
    grant = device.acquire({"call_id": "c", "model": "m", "base_url": "u"}, timeout=1, check=lambda: None)
    assert slot()["state"] == "generating"
    grant.release(completion_known=True)
    assert slot()["state"] == "free"


@pytest.mark.parametrize("sample", ["support", "bulk"])
def test_every_message_names_agents_that_exist(orch, sample):
    wf = submit_sample(orch, sample)
    run_all(orch)
    r = run_view(orch, wf)
    assert {m[k] for m in r["messages"] for k in ("from", "to")} | {s["agent"] for s in r["spans"]} <= {a["id"] for a in r["agents"]}


# ---- starting workflows, configuration and pages
def test_workflows_start_only_from_the_workflow_route(settings):
    with with_config(settings, None) as client:
        c = client.post("/api/v2/conversations", json={}).json()["id"]
        made = client.post("/api/v2/runs", json={"mode": "simulated", "sample": "bulk", "conversation": c})
        assert made.status_code == 201
        message = client.get(f"/api/v2/conversations/{c}").json()["messages"][0]
        assert (message["role"], message["workflow_id"]) == ("run", made.json()["id"])
        assert client.post("/api/v2/runs", json={"mode": "configured", "sample": "bulk"}).status_code == 400
        assert client.post("/api/v2/runs", json={"mode": "simulated", "sample": "nope"}).status_code == 404
        assert client.post("/api/v2/runs", json={"mode": "simulated", "sample": "bulk", "conversation": "x"}).status_code == 404
        assert len(client.get("/api/v2/runs").json()) == 1


def test_a_configured_workflow_uses_the_operators_file_and_the_chosen_profile(settings):
    cfg = loaded()
    with with_config(settings, cfg) as client:
        wf = client.post("/api/v2/runs", json={"mode": "configured", "sample": "shipping", "profile": "quality"}).json()["id"]
        run = client.get(f"/api/v2/runs/{wf}").json()
        assert (run["mode"], run["profile"], run["execution"]) == ("real", "quality", "docker")
        assert client.post("/api/v2/runs", json={"mode": "configured", "sample": "shipping", "profile": "x"}).status_code == 422


def test_providers_are_contacted_only_on_request(settings):
    cfg = loaded(assignments=[*loaded().model_dump(mode="json")["assignments"][:2], {
        "role": "reviewer_b", "primary": target(footprint={"weights_mib": 9, "kv_cache_mib": 1, "runtime_overhead_mib": 0,
                                                           "source": "trial"}),
        "alternatives": [{"target": target(model_id="other"), "reasons": ["unavailable"]}]}])
    with FakeOllama([]) as fake:
        data = json.loads(json.dumps(cfg.model_dump(mode="json")).replace("http://127.0.0.1:9", fake.url))
        from systemfactory.v2.config.load import parse
        with with_config(settings, parse(json.dumps(data))) as client:
            before = client.get("/api/v2/providers").json()
            assert before["providers"][0]["observed"] is None and before["management"] == "unavailable"
            after = client.post("/api/v2/providers/check").json()
    assert after["providers"][0]["observed"]["status"] == "ready" and fake.chat_requests == []
    rows = {(t["role"], t["use"]): t for t in after["targets"]}
    assert rows["reviewer_b", "primary"]["memory_mib"] == 10 and rows["coder", "primary"]["memory_mib"] is None
    assert rows["coder", "primary"]["observed"]["quantization"] == "Q4_K_M"
    assert rows["reviewer_b", "fallback"]["reasons"] == ["unavailable"] and rows["reviewer_b", "fallback"]["observed"] is None


def test_pages_are_restricted_to_this_server(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(routes, "DIST", tmp_path / "none")
    with with_config(settings, None) as client:
        missing = client.get("/app/")
        assert missing.status_code == 503 and "npm run build" in missing.text and "System Factory" in client.get("/").text
    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "index.html").write_text("<p>app</p>")
    (tmp_path / "dist" / "assets" / "a.js").write_text("1")
    monkeypatch.setattr(routes, "DIST", tmp_path / "dist")
    with with_config(settings, None, demo=True) as client:
        for path in ("/app/", "/app/assets/a.js"):
            r = client.get(path)
            assert r.status_code == 200 and "connect-src 'self'" in r.headers["content-security-policy"]
        assert client.get("/api/v2/session").json()["demo"] is True
        assert client.post("/api/v2/conversations", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
        assert client.get("/api/v2/session", headers={"Host": "evil.example"}).status_code == 403


def test_the_classic_dashboard_takes_the_mode_from_the_recorded_policy():
    page = (routes.PROJECT_ROOT / "systemfactory" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'options.runtime === "ollama" ?' not in page and 'v2: "real"' in page and "MODE NOT RECORDED" in page


def test_a_live_run_can_be_decided_through_the_shown_artifact(settings):
    with with_config(settings, None) as client:
        wf = client.post("/api/v2/runs", json={"mode": "simulated", "sample": "shipping"}).json()["id"]
        Worker(client.app.state.orch, concurrency=1).run_until_idle()
        sha = client.get(f"/api/v2/runs/{wf}").json()["decision"]["artifact_sha256"]
        refused = client.post(f"/api/workflows/{wf}/approve", json={"actor": "a", "artifact_sha256": "0" * 64})
        assert refused.status_code in (400, 409)
        assert client.post(f"/api/workflows/{wf}/approve", json={"actor": "a", "artifact_sha256": sha}).status_code == 200
        assert client.get(f"/api/v2/runs/{wf}").json()["actions"] == []
