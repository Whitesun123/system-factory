"""Model facts, observations and engine figures for the activity view. Synthetic files and replies; no model."""
from __future__ import annotations

import asyncio
import hashlib
import json
import struct

import pytest
from fastapi.testclient import TestClient

from systemfactory.api import create_app
from systemfactory.v2.api.demo import CALLS, demo_run
from systemfactory.v2.api.stream import Feed
from systemfactory.v2.config.edit import ConfigStore
from systemfactory.v2.providers.basalt_telemetry import expert_cells, load_percent, slot_progress
from systemfactory.v2.resources import model_facts
from systemfactory.v2.resources.model_activity import MAX_CELLS, Cells, ModelActivity, Progress
from systemfactory.v2.resources.model_facts import ENTRY, HEADER, HEADER_BYTES, FactsError, read_basalt

from .fake_ollama import MODEL
from .fake_stream import FakeStream
from .m3 import loaded

META = {"name": "Synthetic", "arch": "syn", "gguf_kv": {"syn.block_count": 12, "syn.embedding_length": 64,
        "syn.attention.head_count": 8, "syn.attention.head_count_kv": [2, 2]},
        "tensors": {"a": {"type": "F32", "bytes": 10}, "b": {"type": "Q4_K", "bytes": 900}}}


def pack(path, meta=META, *, magic=b"BASALTMF", version=2, damage=False, part=0):
    raw = json.dumps(meta).encode()
    sections = [("gguf", HEADER_BYTES + 4096, 16, b"\1" * 32), ("meta", HEADER_BYTES, len(raw), hashlib.sha256(raw).digest())]
    head = HEADER.pack(magic, version, len(sections), 0, part, 0, b"\0" * 6, b"\0" * 32)
    head += b"".join(ENTRY.pack(n.encode(), o, s, d, part, b"\0" * 15) for n, o, s, d in sections)
    path.write_bytes(head.ljust(HEADER_BYTES, b"\0") + (raw[:-1] + b"!" if damage else raw))
    return path


def test_facts_come_from_the_header_and_absent_ones_stay_absent(tmp_path):
    facts = read_basalt(pack(tmp_path / "x.basalt"), "alias")
    assert (facts.layers, facts.embedding, facts.heads, facts.quantization, facts.architecture) == (12, 64, 8, "Q4_K", "syn")
    assert facts.kv_heads is None and facts.experts is None and facts.parameters is None
    renamed = read_basalt(pack(tmp_path / "other.basalt"), "alias")
    assert renamed.identity == facts.identity
    changed = read_basalt(pack(tmp_path / "z.basalt", {**META, "name": "Another"}), "alias")
    assert changed.identity != facts.identity


def test_the_architecture_is_found_where_either_kind_of_file_states_it(tmp_path):
    meta = {k: v for k, v in META.items() if k != "arch"}
    meta["gguf_kv"] = {**META["gguf_kv"], "general.architecture": "syn", "syn.expert_count": 16}
    facts = read_basalt(pack(tmp_path / "x.basalt", meta), "m")
    assert (facts.architecture, facts.layers, facts.experts, facts.quantization) == ("syn", 12, 16, None)


def test_a_model_with_experts_does_not_claim_a_format(tmp_path):
    meta = {**META, "gguf_kv": {**META["gguf_kv"], "syn.expert_count": 16, "syn.expert_used_count": 2}}
    facts = read_basalt(pack(tmp_path / "x.basalt", meta), "m")
    assert (facts.experts, facts.experts_used, facts.quantization) == (16, 2, None)


@pytest.mark.parametrize("options", [{"magic": b"NOTAPACK"}, {"version": 9}, {"damage": True}, {"part": 1}, {"meta": [1]}])
def test_an_unusable_file_is_refused_without_its_path(tmp_path, options):
    with pytest.raises(FactsError) as e:
        read_basalt(pack(tmp_path / "x.basalt", **options), "m")
    assert str(tmp_path) not in str(e.value)


def test_a_missing_or_short_file_is_refused(tmp_path):
    (tmp_path / "short").write_bytes(b"BASALTMF" + struct.pack("<I", 2))
    for name in ("absent", "short"):
        with pytest.raises(FactsError):
            read_basalt(tmp_path / name, "m")


def test_stored_facts_hold_no_path_and_damaged_ones_are_named(tmp_path):
    source = pack(tmp_path / "x.basalt")
    stored = model_facts.save(read_basalt(source, "org/model:tag"), tmp_path)
    assert "x.basalt" not in stored.read_text(encoding="utf-8")
    (stored.parent / "bad.json").write_text('{"model": "m", "layers": "many"}', encoding="utf-8")
    found, refused = model_facts.load(tmp_path)
    assert list(found) == [(None, "org/model:tag")] and refused == ["bad.json"]


def test_the_command_stores_facts(tmp_path, monkeypatch, capsys):
    from systemfactory.cli import main
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path / "data"))
    main(["model-facts", str(pack(tmp_path / "x.basalt")), "--model", "m"])
    assert '"layers": 12' in capsys.readouterr().out
    with pytest.raises(SystemExit, match="not stored"):
        main(["model-facts", str(tmp_path / "none"), "--model", "m"])


def test_an_observation_is_recorded_once_and_followed_in_order():
    log = ModelActivity()
    log.observe("p", "m", "loading", source="s", percent=10, at=1)
    log.observe("p", "m", "loading", source="s", percent=10, at=2)
    log.observe("p", "m", "loaded", source="s", at=3)
    assert [(o["state"], o["at"]) for o in log.history()] == [("loading", 1), ("loaded", 3)]
    seq, news = log.after(0)
    assert [k for k, _ in news] == ["model", "model"] and log.after(seq) == (seq, [])
    for done in (1, 2):
        log.progress(Progress(at=done, provider="p", model="m", stage="reading", source="s", prompt_done=done))
    seq, news = log.after(seq)
    assert [i["prompt_done"] for _, i in news] == [2]
    assert log.newest() == seq
    with pytest.raises(ValueError):
        log.observe("p", "m", "ready", source="s")  # type: ignore[arg-type]


def test_a_model_that_is_used_again_is_confirmed_again():
    log = ModelActivity()
    for model in ("a", "b", "a", "a"):
        log.observe("p", model, "requested", source="s")
        log.observe("p", model, "loaded", source="s")
    assert [(o["model"], o["state"]) for o in log.history()] == [
        (m, s) for m in ("a", "b", "a") for s in ("requested", "loaded")]


def test_many_percentages_never_push_a_loaded_model_out_of_the_history():
    log = ModelActivity()
    log.observe("p", "a", "loaded", source="s")
    for n in range(500):
        log.observe("p", "b", "loading", source="s", percent=n / 5)
    assert [o["model"] for o in log.history()][:2] == ["a", "b"]


@pytest.mark.parametrize("bad", [{"activity": ()}, {"activity": (float("nan"),)}, {"activity": (-1.0,)}, {"kind": "neurons"},
                                 {"activity": (1.0,) * (MAX_CELLS + 1)}, {"placement": (1, 2)}])
def test_engine_figures_of_another_shape_are_refused(bad):
    good = {"at": 1.0, "provider": "p", "model": "m", "kind": "experts", "source": "s", "activity": (1.0,)}
    Cells(**good)
    with pytest.raises(ValueError):
        Cells(**{**good, **bad})


def test_basalt_figures_are_read_by_name_and_never_carry_text():
    secret = "private prompt"
    slots = [{"state": "idle", "n_ctx": 10}, {"state": "decoding", "prompt_tokens": 9, "prefill_done": 9, "generated": 4,
              "tok_s": 51.5, "ctx_used": 13, "n_ctx": 100, "prompt": secret, "tail": secret}]
    p = slot_progress(slots, provider="b", model="m", at=1)
    assert p and (p.stage, p.generated, p.tokens_per_second, p.context_limit) == ("generating", 4, 51.5, 100)
    metrics = {"experts_map": {"kind": "experts", "total": 3072, "tier": [0, 2], "routed": [1, 0], "recent": [3.5, 0]},
               "requests": [{"text": secret}]}
    c = expert_cells(metrics, provider="b", model="m", at=1)
    assert c and c.activity == (3.5, 0.0) and c.placement == (0, 2) and c.total == 3072
    assert secret not in repr((p, c))


def test_missing_or_malformed_basalt_figures_are_unavailable():
    for body in (None, [], {}, [{"state": "new"}], [{"state": ["decoding"]}]):
        assert slot_progress(body, provider="b", model="m", at=1) is None
    p = slot_progress([{"state": "prefill", "generated": "4", "tok_s": float("nan")}], provider="b", model="m", at=1)
    assert p and p.generated is None and p.tokens_per_second is None
    for found in (None, {"kind": "layers", "recent": [1]}, {"kind": ["experts"], "recent": [1]},
                  {"kind": "experts", "recent": []}, {"kind": "experts", "recent": [None]}):
        assert expert_cells({"experts_map": found}, provider="b", model="m", at=1) is None
    assert load_percent({"loading": True, "percent": 40}) == 40
    assert load_percent({"loading": False, "percent": 40}) is None and load_percent({"loading": True, "percent": 400}) is None


def client(settings, config=None):
    app = create_app(settings, start_worker=False, config=config)
    return app, TestClient(app, base_url="http://127.0.0.1", headers={"origin": "http://127.0.0.1"})


def test_a_check_reports_each_configured_model_and_an_unreachable_server(settings):
    with FakeStream(["hi"]) as fake:
        app, http = client(settings, loaded(fake.url))
        assert app.state.models.history() == []  # nothing is contacted or claimed before a person asks
        http.post("/api/v2/providers/check")
        assert [(o["model"], o["state"]) for o in app.state.models.history()] == [(MODEL, "loaded")]
    http.post("/api/v2/providers/check")
    assert app.state.models.history()[-1]["state"] == "unavailable"


def test_facts_name_their_source(settings, tmp_path):
    model_facts.save(read_basalt(pack(tmp_path / "x.basalt"), MODEL), settings.data_dir)
    with FakeStream(["hi"]) as fake:
        _, http = client(settings, loaded(fake.url))
        http.post("/api/v2/providers/check")
        facts = http.get("/api/v2/models/facts").json()["models"][0]["facts"]
    assert facts["layers"] == {"value": 12, "source": "model file header"}
    assert facts["quantization"]["source"] == "model file header"
    assert "parameters" not in facts


def test_a_name_served_twice_takes_no_facts_that_name_no_provider(settings, tmp_path):
    from types import SimpleNamespace

    from systemfactory.v2.api.routes import _Providers
    target = lambda p: SimpleNamespace(provider_id=p, model_id="m", digest=None, quantization=None)  # noqa: E731
    role = SimpleNamespace(primary=target("one"), shortlist=(target("two"),), alternatives=(), escalation=None)
    view = _Providers(ConfigStore(SimpleNamespace(assignments=(role,))), ModelActivity(), tmp_path)  # type: ignore[arg-type]
    model_facts.save(read_basalt(pack(tmp_path / "x.basalt"), "m"), tmp_path)
    assert [(e["provider"], e["facts"]) for e in view.facts()["models"]] == [("one", {}), ("two", {})]
    model_facts.save(read_basalt(tmp_path / "x.basalt", "m", "two"), tmp_path)
    found = {e["provider"]: e["facts"] for e in view.facts()["models"]}
    assert found["one"] == {} and found["two"]["layers"]["value"] == 12


def test_a_chat_model_counts_as_loaded_only_once_it_answers(settings, monkeypatch, tmp_path):
    monkeypatch.setenv("SF_DEVICE_DIR", str(tmp_path / "device"))
    with FakeStream([], end=False) as silent:
        app, http = client(settings, loaded(silent.url))
        ident = http.post("/api/v2/conversations", json={}).json()["id"]
        http.post(f"/api/v2/conversations/{ident}/messages", json={"text": "hello"})
        states = lambda: [o["state"] for o in app.state.models.history()]  # noqa: E731
        assert states() and "loaded" not in states()
    app.state.chat.stop_all()
    assert states() == ["requested", "unknown"]
    with FakeStream(["hi"]) as fake:
        app, http = client(settings, loaded(fake.url))
        ident = http.post("/api/v2/conversations", json={}).json()["id"]
        http.post(f"/api/v2/conversations/{ident}/messages", json={"text": "hello"})
        assert states() == ["requested", "loaded"]


def test_the_stream_sends_the_history_then_each_change(orch):
    models = ModelActivity()
    models.observe("p", "m", "loading", source="s")
    feed = Feed(orch, type("T", (), {"interval": 60, "current": lambda self: type("R", (), {"as_dict": lambda self: {}})()})(), models)

    async def read() -> list[str]:
        closing, out = asyncio.Event(), []

        async def gone() -> bool:
            return False
        async for item in feed.follow(None, gone, closing):
            out.append(item)
            if "event: models" in item:
                models.observe("p", "m", "loaded", source="s")
                models.cells(Cells(at=1, provider="p", model="m", kind="experts", source="s", activity=(1.0,)))
            if "event: cells" in item:
                closing.set()
        return out

    kinds = [i.split("event: ")[1].split("\n")[0] for i in asyncio.run(asyncio.wait_for(read(), 10)) if "event: " in i]
    assert kinds[:2] == ["hello", "models"] and kinds.index("model") < kinds.index("cells")


def test_the_demonstration_loads_one_model_at_a_time_and_agrees_with_its_calls():
    run = demo_run()
    held: set[str] = set()
    for e in run["models"]:
        held = held | {e["model"]} if e["state"] in ("loading", "loaded") else held - {e["model"]} if e["state"] == "unloaded" else held
        assert len(held) <= 1 and e["percent"] is None and e["source"] == "demonstration"
    for c in CALLS:
        mine = [p for p in run["progress"] if p["model"] == c[1] and c[3] <= p["at"] <= c[4]]
        assert mine and all(p["generated"] <= c[7] and p["prompt_done"] <= c[6] for p in mine)
        assert c[4] - c[3] - c[9] - c[10] >= c[7] / c[8]
        ready = [e["at"] for e in run["models"] if e["model"] == c[1] and e["state"] == "loaded" and e["at"] <= mine[0]["at"] + 0.01]
        assert ready
