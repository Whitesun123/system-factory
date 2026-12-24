"""M3.0 and M3.1: small-model configuration, trusted loading, legacy preview and activation. Nothing is contacted."""
from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from systemfactory import cli
from systemfactory.config import Settings
from systemfactory.v2.activation import activate
from systemfactory.v2.config import load as load_mod
from systemfactory.v2.config.__main__ import SCHEMA_PATH
from systemfactory.v2.config.legacy import preview
from systemfactory.v2.config.load import ConfigError, credential, digest, from_snapshot, load, parse, snapshot, summary
from systemfactory.v2.contracts import MeasuredFootprint, fits_together

from .m3 import a_target, config, endpoint, loaded, target


def refused(match: str, **overrides) -> None:
    with pytest.raises(ConfigError, match=match):
        parse(json.dumps(config(**overrides)))


def assign(**extra) -> list[dict]:
    roles = config()["assignments"]
    return [{**roles[0], **extra}, *roles[1:]]


# ---- M3.0: targets, fallback, escalation, router, footprint
def test_each_target_carries_its_own_limits_and_identity():
    cfg = loaded(assignments=[
        *assign(alternatives=[{"target": target(quantization="Q8_0", context_limit=8192), "reasons": ["unavailable"]}],
                escalation={"targets": [target(model_id="big", context_limit=131072)], "triggers": ["stalled"]}),
        {"role": "router", "primary": target(model_id="tiny:2b", context_limit=4096, max_output_tokens=64)}])
    coder = cfg.assignments[0]
    assert [t.context_limit for t in coder.targets] == [65536, 8192, 131072]
    assert cfg.assignments[1].escalation is None  # off unless configured
    assert cfg.assignments[1].primary.key == cfg.assignments[2].primary.key  # two reviewer roles may share a model


def test_ladders_reject_the_same_target_twice_but_may_overlap():
    same = target()
    refused("duplicate", assignments=assign(alternatives=[{"target": same, "reasons": ["unavailable"]}]))
    refused("duplicate", assignments=assign(escalation={"targets": [same], "triggers": ["stalled"]}))
    big = target(model_id="big")
    loaded(assignments=assign(alternatives=[{"target": big, "reasons": ["unavailable"]}],
                              escalation={"targets": [big], "triggers": ["stalled"]}))


@pytest.mark.parametrize("trigger", ["unavailable", "timeout"])
def test_a_provider_failure_is_not_an_escalation_trigger(trigger):
    refused("escalation", assignments=assign(escalation={"targets": [target(model_id="b")], "triggers": [trigger]}))


def test_escalation_cannot_leave_the_machine():
    cloud = {"id": "remote", "kind": "cloud", "vendor": "mistral", "locality": "cloud", "origin": "https://api.mistral.ai",
             "api_prefix": "/v1"}
    refused("change of locality", allow_cloud=True, providers=[*config()["providers"], cloud],
            data={"source_to": ["local", "remote"]},
            assignments=assign(escalation={"targets": [target(provider_id="remote")], "triggers": ["stalled"]}))


def test_unknown_footprint_never_authorizes_co_residency():
    known = MeasuredFootprint(4000, 800, 200)
    assert known.total_mib == 5000 and fits_together([known, known], 10_000)
    assert not fits_together([known, known], 9_999)
    assert not fits_together([known, None], 100_000)
    assert not fits_together([known, MeasuredFootprint(4000, None, 200)], 100_000)


# ---- M3.1: endpoints and data policy
@pytest.mark.parametrize("origin, extra, match", [
    ("http://192.168.1.20:11434", {}, "allow_private_network"),
    ("http://8.8.8.8", {}, "must be this machine"),
    ("http://ollama.example.invalid", {}, "must be this machine"),
    ("http://0.0.0.0:11434", {}, "must be this machine"),
    ("http://169.254.169.254", {}, "must be this machine"),  # cloud metadata address
    ("http://[2002:808:808::1]", {"data": {"source_to": ["local"], "allow_private_network": True}}, "must be this machine"),
    ("http://127.0.0.1:99999", {}, "port"),
    ("http://user:secret@127.0.0.1", {}, "origin"),
])
def test_a_local_endpoint_must_be_local(origin, extra, match):
    refused(match, origin=origin, **extra)


def test_private_network_needs_consent_and_a_credential_needs_https():
    private = "http://192.168.1.20:11434"
    data = {"source_to": ["local"], "allow_private_network": True}
    assert loaded(private, data=data).providers[0].scope == "private"
    with_key = [{**config(private)["providers"][0], "credential_env": "LOCAL_KEY"}]
    refused("credential", origin=private, data=data, providers=with_key)


def test_source_goes_only_to_providers_the_operator_named():
    refused("does not allow it to receive source", data={"source_to": []})
    refused("unknown provider", data={"source_to": ["local", "typo"]})
    refused("same endpoint", providers=[*config()["providers"], {**config()["providers"][0], "id": "twin"}])


@pytest.mark.parametrize("kind, prefix", [("ollama", "/api"), ("basalt", ""), ("basalt", "/v1/v1"),
                                          ("openai_compatible", "/v1/chat/completions")])
def test_route_prefixes_that_would_double_or_miss_a_segment(kind, prefix):
    with pytest.raises(ValidationError):
        endpoint(kind, prefix)


# ---- M3.1: loading, snapshots, secrets
def test_errors_name_the_field_and_never_the_value(tmp_path):
    path = tmp_path / "c.json"
    for bad in ({**config(), "api_key": "sk-SECRET"}, config("http://u:sk-SECRET@127.0.0.1"),
                config(roles={"coder": {"context_limit": "sk-SECRET"}})):
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ConfigError) as err:
            load(path)
        assert "SECRET" not in str(err.value) and err.value.__suppress_context__


def test_unusable_files_are_refused(tmp_path, monkeypatch):
    path = tmp_path / "c.json"
    with pytest.raises(ConfigError, match="cannot read"):
        load(path)
    path.write_text('{"mode": "real", "mode": "simulated"}', encoding="utf-8")
    with pytest.raises(ConfigError, match="repeats a key"):
        load(path)
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError, match="UTF-8"):
        load(path)
    monkeypatch.setattr(load_mod, "MAX_CONFIG_BYTES", 2)
    with pytest.raises(ConfigError, match="larger"):
        load(path)


def test_snapshot_round_trips_and_detects_edits():
    cfg = loaded()
    record = json.loads(json.dumps(snapshot(cfg)))
    assert from_snapshot(record) == cfg and record["sha256"] == digest(cfg)
    record["config"]["limits"]["max_tokens"] += 1
    with pytest.raises(ConfigError, match="does not match"):
        from_snapshot(record)


def test_credentials_are_references_resolved_at_use():
    p = endpoint("basalt", "/v1", credential_env="LOCAL_KEY")
    assert credential(p, {"LOCAL_KEY": "abc"}) == "abc"
    for env in ({}, {"LOCAL_KEY": ""}, {"LOCAL_KEY": "abc\r\nX-Evil: 1"}):
        with pytest.raises(ConfigError, match="LOCAL_KEY") as err:
            credential(p, env)
        assert "Evil" not in str(err.value)
    shown = json.dumps(summary(loaded(providers=[{**config()["providers"][0], "credential_env": "LOCAL_KEY"}])))
    assert "from LOCAL_KEY" in shown


# ---- M3.1: activation
@pytest.mark.parametrize("overrides, match", [
    ({"providers": [{**config()["providers"][0], "manage_models": True}]}, "lifecycle"),
    ({"allow_cloud": True}, "allow_cloud"),
    ({"allow_paid": True, "limits": {"max_cost_microusd": 1, "max_month_cost_microusd": 1}}, "allow_paid"),
    ({"resources": {"device_slots": 2}}, "one generation"),
    ({"roles": {"coder": {"model_id": "gpt-oss:120b-cloud"}}}, "ollama.com"),
    ({"roles": {"reviewer_b": {"model_id": "big:cloud"}}}, "ollama.com"),
    ({"providers": [*config()["providers"], {"id": "r", "kind": "openai_compatible", "locality": "cloud",
                                             "origin": "https://api.example.invalid"}], "allow_cloud": True}, "one of the catalog"),
    ({"providers": [{**config()["providers"][0], "credential_env": "UNSET_KEY"}]}, "UNSET_KEY"),
])
def test_what_is_not_implemented_cannot_be_activated(overrides, match):
    with pytest.raises(ConfigError, match=match):
        activate(loaded(**overrides), {})


def test_routing_preferences_not_acted_on_are_named():
    cfg = loaded(assignments=[
        *assign(alternatives=[{"target": target(model_id="b"), "reasons": ["unavailable"]}],
                escalation={"targets": [target(model_id="c")], "triggers": ["stalled"]}),
        {"role": "router", "primary": target(model_id="tiny")}])
    assert set(activate(cfg, {}).inactive) == {"inactive:coder-escalation", "inactive:router-model"}


def test_the_local_example_is_valid_and_names_no_real_model():
    cfg = load(SCHEMA_PATH.with_name("local.example.json"))
    assert activate(cfg, {}).inactive == ()
    assert all(a.primary.model_id.startswith("REPLACE-") for a in cfg.assignments)


# ---- M3.1: legacy preview
def test_legacy_settings_map_exactly_or_are_reported(tmp_path):
    s = Settings(data_dir=tmp_path, runtime="ollama", ollama_url="http://127.0.0.1:11434/", coder_model="c:1",
                 reviewer_a_model="a:1", reviewer_b_model="b:1", coder_max_turns=9)
    missing = preview(s, environ={})
    assert missing.config is None and "max_output_tokens" in missing.unresolved[0]
    got = preview(s, max_output_tokens=2048, environ={"SF_OLLAMA_NUM_CTX": "16384", "SF_OLLAMA_KEEP_ALIVE": "5m",
                                                      "SF_OLLAMA_TIMEOUT": "120"})
    cfg = got.config
    assert cfg is not None and got.unresolved == ()
    assert [(a.role, a.primary.model_id, a.primary.context_limit, a.primary.keep_alive) for a in cfg.assignments] == [
        ("coder", "c:1", 16384, "5m"), ("reviewer_a", "a:1", 16384, "5m"), ("reviewer_b", "b:1", 16384, "5m")]
    assert cfg.providers[0].timeout_seconds == 120 and cfg.limits.max_coder_turns == 9
    assert cfg.limits.max_cost_microusd == 0 and all(not a.alternatives for a in cfg.assignments)
    activate(cfg, {})


@pytest.mark.parametrize("changes, env, words", [
    ({"ollama_url": "http://u:p@127.0.0.1:1"}, {}, "credentials"),
    ({"ollama_url": "http://gpu.example.invalid"}, {}, "must be this machine"),
    ({"reviewers": ["claude"]}, {"SF_REVIEWERS": "claude"}, "SF_REVIEWERS"),
    ({}, {"SF_OLLAMA_NUM_CTX": "many"}, "whole numbers"),
    ({"runtime": "other"}, {}, "not a known runtime"),
])
def test_legacy_settings_without_an_exact_mapping_stay_unresolved(tmp_path, changes, env, words):
    s = Settings(**{"data_dir": tmp_path, "runtime": "ollama", "ollama_url": "http://127.0.0.1:1", **changes})
    got = preview(s, max_output_tokens=512, environ=env)
    assert got.config is None and any(words in u for u in got.unresolved)
    assert ":p@" not in str(got.unresolved)


def test_config_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path / "data"))
    path = tmp_path / "c.json"
    path.write_text(json.dumps(config()), encoding="utf-8")

    def run(*args: str) -> int:
        with pytest.raises(SystemExit) as done:
            cli.main(["config", *args])
        return done.value.code  # type: ignore[return-value]

    assert run("check", str(path)) == 0
    assert json.loads(capsys.readouterr().out)["roles"]["coder"]["context_limit"] == 65536
    assert run("discover", str(path)) == 1  # a closed port
    assert json.loads(capsys.readouterr().out)["status"] == "unavailable"
    assert run("check") == run("check", str(tmp_path / "none.json")) == 1
    assert run("legacy") == 0
    assert a_target().label == f"local/{a_target().model_id}"
