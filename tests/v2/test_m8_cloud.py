"""M8.1: cloud providers with consent, limits and keys. Every reply here is scripted; nothing is sent to a provider."""
from __future__ import annotations

import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from systemfactory import llm
from systemfactory.api import create_app
from systemfactory.inference import parse_reply, target_session
from systemfactory.ledger import BudgetRefused, Ledger, PaidTerms
from systemfactory.reviewers import OLLAMA_REVIEW_SCHEMA
from systemfactory.v2.activation import activate
from systemfactory.v2.api import cloud as cloud_api
from systemfactory.v2.config import keys
from systemfactory.v2.config.cloud import vendors
from systemfactory.v2.config.edit import CloudEdit, ConfigEdit, RoleEdit, apply, catalog_targets, changes, target_id
from systemfactory.v2.config.load import ConfigError, credential, digest, load
from systemfactory.v2.config.schema import Price
from systemfactory.v2.providers import service
from systemfactory.v2.providers.cloud import strict
from systemfactory.v2.providers.ports import ChatRequest, Message
from systemfactory.v2.providers.transport import Response
from systemfactory.v2.routing.router import TaskFacts, assess, select

from .m3 import a_target, config, configured, context, loaded, target

HOST = "http://127.0.0.1:8765"
KEY = "sk-test-0123456789abcdef"
PRICE = {"input_microusd": 4_000_000, "output_microusd": 20_000_000, "source": "a test", "checked_on": "2026-12-24"}
SCHEMA = {"type": "object", "properties": {"action": {"type": "string"}, "path": {"type": "string"}}, "required": ["action"]}


def paid(vendor: str = "anthropic", **extra) -> dict:
    v = vendors()[vendor]
    ask = target(provider_id=vendor, model_id=v.models[0].model_id, price=PRICE)
    return config(**{
        "providers": [{"id": vendor, "kind": "cloud", "vendor": vendor, "locality": "cloud", "origin": v.origin,
                       "api_prefix": v.api_prefix}],
        "assignments": [{"role": r, "primary": ask} for r in ("coder", "reviewer_a", "reviewer_b")],
        "data": {"source_to": [vendor]}, "allow_cloud": True, "allow_paid": True,
        "limits": {"max_cost_microusd": 1_000_000, "max_month_cost_microusd": 5_000_000}, **extra})


def paid_config(vendor: str = "anthropic", **extra):
    from systemfactory.v2.config.load import parse
    return parse(json.dumps(paid(vendor, **extra)))


class Wire:
    """A scripted provider: a model list, and one answer or failure for each request."""

    def __init__(self, vendor: str, *answers):
        self.v, self.answers = vendors()[vendor], list(answers)
        self.posts: list[tuple[str, dict, dict]] = []

    def get(self, url, *, headers, timeout):
        assert url.startswith(self.v.origin)
        prefix = "models/" if self.v.id == "google" else ""
        return Response(200, json.dumps({"data": [{"id": prefix + m.model_id} for m in self.v.models]}))

    def post(self, url, body, *, headers, timeout, should_stop):
        assert url.startswith(self.v.origin)
        self.posts.append((url, body, dict(headers)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Response) else Response(200, json.dumps(answer))


def message(model: str = "claude-fable-5-2", tokens=(1000, 100), stop: str = "end_turn", **usage) -> dict:
    return {"model": model, "stop_reason": stop, "content": [{"type": "thinking", "thinking": "hidden"},
                                                             {"type": "text", "text": '{"action": "list_files"}'}],
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], **usage}}


def completion(model: str, usage: dict | None, finish: str = "stop") -> dict:
    return {"model": model, "choices": [{"message": {"content": "{}"}, "finish_reason": finish}],
            **({"usage": usage} if usage else {})}


def request(vendor: str) -> ChatRequest:
    return ChatRequest(a_target(provider_id=vendor, model_id=vendors()[vendor].models[0].model_id, price=PRICE),
                       (Message("system", "rules"), Message("user", "question")), SCHEMA)


def adapter(vendor: str, wire: Wire):
    keys.current().write(vendor, KEY)
    return service.connect(paid_config(vendor).providers[0], transport=wire)


@pytest.fixture
def wired(monkeypatch):
    """Every adapter that a workflow builds talks to the scripted provider."""
    keys.current().write("anthropic", KEY)

    def use(wire: Wire) -> Wire:
        monkeypatch.setattr(service, "HttpTransport", lambda: wire)
        return wire
    return use


def ask(orch, wf: int, conf=None, role: str = "coder", step: str = "coding"):
    recorder = context(orch, wf, step, role).recorder(1, role)
    return target_session(conf or paid_config(), role, recorder).ask(
        [{"role": "user", "content": "question"}], schema=SCHEMA, purpose="test")


def submitted(orch, **extra) -> int:
    from ..conftest import submit_sample
    return submit_sample(orch, "shipping", config=paid_config(**extra))


# ---- the catalog, the schema and the key
def test_every_catalog_provider_has_an_address_prices_and_an_adapter():
    for v in vendors().values():
        assert v.origin.startswith("https://") and v.id in service.CLOUD_ADAPTERS and v.models
        assert all(m.input_microusd > 0 and m.output_microusd > 0 and m.max_output_tokens < m.context_limit for m in v.models)


@pytest.mark.parametrize("change, match", [
    ({"providers": [{**paid()["providers"][0], "origin": "https://evil.example"}]}, "never sent anywhere else"),
    ({"providers": [{**paid()["providers"][0], "vendor": "openai"}]}, "never sent anywhere else"),
    ({"allow_cloud": False}, "require permission"),
    ({"providers": [{**paid()["providers"][0], "locality": "local"}]}, "cloud adapter requires cloud locality|public address"),
    ({"limits": {"max_cost_microusd": 5}}, "for a month"),
    ({"limits": {"max_month_cost_microusd": 5}}, "for one workflow"),
    ({"data": {"source_to": []}}, "receive source"),
    ({"models": [target(provider_id="anthropic", model_id="other")]}, "needs its price"),
    ({"models": [target(provider_id="nobody", model_id="other")]}, "unknown provider"),
])
def test_a_cloud_configuration_needs_consent_limits_and_prices(change, match):
    with pytest.raises(ConfigError, match=match):
        paid_config(**change)
    with pytest.raises(ConfigError, match="local model has no price"):
        loaded(roles={"coder": {"price": PRICE}})


def test_a_configuration_without_its_key_or_without_paid_access_is_not_activated():
    with pytest.raises(ConfigError, match="no API key for Anthropic is saved"):
        activate(paid_config(), {})
    keys.current().write("anthropic", KEY)
    done = activate(paid_config(), {})
    assert done.cloud_roles == {"coder", "reviewer_a", "reviewer_b"}
    assert done.budget["max_cost_usd"] == 1.0 and done.budget["max_month_cost_usd"] == 5.0
    assert KEY not in json.dumps(done.defaults)
    with pytest.raises(ConfigError, match="allow_paid"):
        activate(paid_config(allow_paid=False), {})
    named = paid_config(providers=[{**paid()["providers"][0], "credential_env": "MY_KEY"}])
    assert credential(named.providers[0], {"MY_KEY": "from-environment"}) == "from-environment"


@pytest.mark.parametrize("bad", ["", "short", "with space inside", "line\nbreak-in-key", "schlüssel-12345", "x" * 600])
def test_a_text_that_is_no_key_is_not_saved(bad):
    with pytest.raises(keys.KeyStoreError) as e:
        keys.current().write("openai", bad)
    assert not bad or bad not in str(e.value)
    assert keys.current().read("openai") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager")
def test_windows_keeps_replaces_and_removes_a_key(monkeypatch):
    store = keys.WindowsKeyStore(f"SystemFactoryTest{time.time_ns()}")
    try:
        assert store.read("openai") is None
        store.write("openai", f"  {KEY}\n")
        assert store.read("openai") == KEY
        store.write("openai", KEY + "2")
        assert store.read("openai") == KEY + "2"
    finally:
        store.delete("openai")
    assert store.read("openai") is None
    monkeypatch.setattr(keys, "usable", lambda key: key)
    try:
        store.write("openai", "written by another\nprogram")
        monkeypatch.undo()
        with pytest.raises(keys.KeyStoreError, match="Save it again"):
            store.read("openai")
    finally:
        store.delete("openai")
    store.delete("openai")  # removing what is not there is no error


def test_without_a_system_store_a_key_is_refused_with_a_way_out():
    store = keys.NoKeyStore()
    assert store.read("openai") is None and "credential_env" in store.unavailable
    for act in (lambda: store.write("openai", KEY), lambda: store.delete("openai")):
        with pytest.raises(keys.KeyStoreError, match="environment variable"):
            act()


# ---- requests and replies
def test_the_strict_schema_requires_every_key_and_allows_null_for_an_optional_one():
    s = strict(SCHEMA)
    assert s["required"] == ["action", "path"] and s["additionalProperties"] is False
    assert s["properties"]["path"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    item = strict(OLLAMA_REVIEW_SCHEMA)["properties"]["findings"]["items"]
    assert item["additionalProperties"] is False and SCHEMA["required"] == ["action"]


def test_anthropic_gets_its_own_format_and_answers_with_text_only():
    wire = Wire("anthropic", message(cache_read_input_tokens=50))
    reply = adapter("anthropic", wire).chat(request("anthropic"), timeout=5)
    url, body, headers = wire.posts[0]
    assert url == "https://api.anthropic.com/v1/messages" and headers["x-api-key"] == KEY and headers["anthropic-version"]
    assert body["system"] == "rules" and [m["role"] for m in body["messages"]] == ["user"]
    assert body["output_config"]["format"]["type"] == "json_schema" and not {"temperature", "seed"} & set(body)
    assert (reply.content, reply.input_tokens, reply.output_tokens) == ('{"action": "list_files"}', 1050, 100)
    assert "hidden" not in repr(reply)


@pytest.mark.parametrize("vendor, limit", [("openai", "max_completion_tokens"), ("google", "max_tokens"), ("mistral", "max_tokens")])
def test_the_shared_format_names_the_output_limit_as_the_provider_does(vendor, limit):
    model = vendors()[vendor].models[0].model_id
    wire = Wire(vendor, completion(f"models/{model}" if vendor == "google" else model,
                                   {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 40}))
    reply = adapter(vendor, wire).chat(request(vendor), timeout=5)
    url, body, headers = wire.posts[0]
    assert url.endswith("/chat/completions") and headers["Authorization"] == f"Bearer {KEY}"
    assert body[limit] == 1024 and body["response_format"]["json_schema"]["strict"] is True
    assert not {"temperature", "seed"} & set(body)
    assert reply.model == model and reply.output_tokens == 30, "hidden reasoning is charged, so it is counted"


@pytest.mark.parametrize("served, accepted", [
    ("gpt-6.3-astra", True), ("gpt-6.3-astra-2026-11-01", True), ("gpt-6.3-astra-mini", False), ("gpt-6-luna", False)])
def test_a_dated_release_is_the_same_model_and_another_name_is_not(served, accepted):
    reply = adapter("openai", Wire("openai", completion(served, None))).chat(request("openai"), timeout=5)
    assert (llm.served_problem("gpt-6.3-astra", reply.model) is None) is accepted
    assert reply.raw_meta.get("release", served) == served


@pytest.mark.parametrize("status, kind, sent", [
    (401, llm.AccessRefused, False), (402, llm.AccessRefused, False), (429, llm.RateLimited, False),
    (529, llm.RateLimited, False), (400, llm.UnsupportedRequest, True), (500, llm.ProviderError, True),
    (503, llm.ProviderUnavailable, True)])
def test_a_refusal_says_whether_it_may_have_cost_something_and_never_shows_the_key(status, kind, sent):
    wire = Wire("anthropic", Response(status, f"bad key {KEY}"))
    with pytest.raises(kind) as e:
        adapter("anthropic", wire).chat(request("anthropic"), timeout=5)
    assert e.value.sent is sent and KEY not in str(e.value)


@pytest.mark.parametrize("stop", ["refusal", "schema_enforcement_failed", "max_tokens"])
def test_a_reply_that_was_declined_or_cut_off_is_never_used(stop):
    reply = adapter("anthropic", Wire("anthropic", message(stop=stop))).chat(request("anthropic"), timeout=5)
    with pytest.raises(llm.InvalidModelOutput):
        parse_reply(reply)


# ---- money
def test_a_price_is_rounded_up_once():
    p = Price(**PRICE)
    assert (p.cost(1000, 100), p.cost(0, 0), p.cost(1, 0)) == (6000, 0, 4)
    cheap = Price(**{**PRICE, "input_microusd": 100_000, "output_microusd": 500_000})
    assert cheap.cost(1, 1) == 1


def test_a_paid_call_is_reserved_at_its_highest_price_and_settled_at_the_real_one(orch, wired):
    wf = submitted(orch)
    wire = wired(Wire("anthropic", message("claude-fable-5-2-20261109")))
    reply, call = ask(orch, wf)
    entry = Ledger(orch.store).entries(wf)[0]
    assert entry["reserved_microusd"] == Price(**PRICE).cost(entry["reserved_input_tokens"], 1024)
    assert (entry["status"], entry["cost_microusd"], call["cost_microusd"]) == ("settled", 6000, 6000)
    assert "real-cloud:2026-12-24:4000000/20000000" in entry["rate_version"]
    stored = orch.store.get_llm_calls(wf)[0]
    assert stored["execution"] == "real-cloud" and stored["served_model"] == "claude-fable-5-2-20261109"
    assert stored["provider"] == "anthropic" and len(wire.posts) == 1
    assert orch.store.workflow(wf)["usage"]["cost_usd"] == pytest.approx(0.006)
    everything = json.dumps([orch.store.get_llm_calls(wf, with_text=True), orch.store.workflow(wf)], default=str)
    assert KEY not in everything


def test_a_call_that_could_exceed_a_limit_is_not_sent(orch, wired):
    wire = wired(Wire("anthropic"))
    wf = submitted(orch, limits={"max_cost_microusd": 100, "max_month_cost_microusd": 5_000_000})
    with pytest.raises(BudgetRefused, match="cost_usd"):
        ask(orch, wf)
    assert wire.posts == [] and Ledger(orch.store).entries(wf) == []


def test_the_monthly_limit_counts_all_workflows(orch, wired, monkeypatch):
    limits = {"max_cost_microusd": 1_000_000, "max_month_cost_microusd": 25_000}
    wire = wired(Wire("anthropic", message(), message()))
    ask(orch, submitted(orch, limits=limits))
    second = submitted(orch, limits=limits)
    assert Ledger(orch.store).month_microusd() == 6000
    with pytest.raises(BudgetRefused, match="monthly limit"):
        ask(orch, second)
    assert len(wire.posts) == 1
    real, month = time.time, 32 * 86_400
    monkeypatch.setattr("systemfactory.ledger.time.time", lambda: real() + month)
    assert Ledger(orch.store).month_microusd() == 0


@pytest.mark.parametrize("failure", [llm.InferenceTimeout("too late"), Response(500, "broken")])
def test_a_call_that_may_have_been_billed_is_never_repeated(orch, wired, failure):
    wire = wired(Wire("anthropic", failure, message()))
    wf = submitted(orch)
    with pytest.raises(llm.ProviderError):
        ask(orch, wf)
    entry = Ledger(orch.store).entries(wf)[0]
    assert entry["status"] == "uncertain" and Ledger(orch.store).committed(wf).microusd == entry["reserved_microusd"]
    with pytest.raises(llm.BillingUncertain, match="ledger-resolve"):
        ask(orch, wf)
    assert len(wire.posts) == 1 and llm.BillingUncertain in llm.NEEDS_HUMAN
    Ledger(orch.store).resolve(entry["call_id"], actor="dana", reason="usage page", evidence="shows none", outcome="unsent")
    ask(orch, wf)
    assert len(wire.posts) == 2


def test_a_reply_without_token_counts_keeps_its_whole_reservation(orch, wired):
    answer = {k: v for k, v in message().items() if k != "usage"}
    wired(Wire("anthropic", answer))
    wf = submitted(orch)
    _, call = ask(orch, wf)
    entry = Ledger(orch.store).entries(wf)[0]
    assert call["cost_microusd"] is None and entry["cost_microusd"] is None
    assert Ledger(orch.store).committed(wf).microusd == entry["reserved_microusd"] > 0


def test_a_paid_model_is_not_asked_where_no_limit_applies(orch, wired):
    wire = wired(Wire("anthropic", message()))

    class Log:
        def add_llm_call(self, rec):
            return 1
    with pytest.raises(llm.AccessRefused, match="spending limit"):
        target_session(paid_config(), "coder", llm.Recorder(Log(), 0, 1, "review", "coder")).ask(
            [{"role": "user", "content": "q"}], schema=SCHEMA, purpose="t")
    assert wire.posts == []


def test_cloud_roles_are_labelled_as_such(orch, wired):
    policy = orch.store.workflow(submitted(orch))["options"]["policy"]
    assert {policy["coder"]["execution"], *(r["execution"] for r in policy["reviewers"])} == {"real-cloud"}
    assert "cloud:coder" in policy["labels"] and policy["execution"] == {"backend": "docker", "require_isolation": True}
    local = orch.store.workflow(configured(orch))["options"]["policy"]
    assert local["coder"]["execution"] == "real-local" and not any(x.startswith("cloud:") for x in local["labels"])


def test_economy_prefers_the_cheaper_of_two_paid_models():
    cheap = {**PRICE, "input_microusd": 100_000, "output_microusd": 500_000}
    first, second = (target(provider_id="anthropic", model_id=m, price=p) for m, p in (("dear", PRICE), ("cheap", cheap)))
    coder = {"role": "coder", "primary": first, "shortlist": [second]}
    a = paid_config(assignments=[coder, *paid()["assignments"][1:]]).assignments[0]
    facts = assess(TaskFacts(1, False, True))
    assert select(a, "economy", facts, lambda t: None).target.model_id == "cheap"
    assert select(a, "quality", facts, lambda t: None).target.model_id == "dear"


# ---- the Configuration page
@pytest.fixture
def file(tmp_path):
    content = config()
    content["assignments"][0]["shortlist"] = [target(model_id="small:1b")]
    path = tmp_path / "operator.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


@pytest.fixture
def client(settings, file):
    with TestClient(create_app(settings, start_worker=False, config=load(file), config_path=file), base_url=HOST) as c:
        yield c


def shown(client) -> dict:
    return client.get("/api/v2/configuration").json()["config"]


def edit(c: dict, *, cloud=None, primary: dict | None = None) -> dict:
    return {"base_sha256": c["sha256"], "profile": c["profile"], "limits": {}, "cloud": cloud, "roles": [
        {"role": r["role"], "primary": (primary or {}).get(r["role"], r["primary"]), "fallbacks": []} for r in c["roles"]]}


TERMS = {"vendors": ["anthropic"], "share_source": True, "max_cost_microusd": 2_000_000, "max_month_cost_microusd": 20_000_000}


def model_of(c: dict, vendor: str, k: int = 0) -> str:
    return next(v for v in c["cloud"]["vendors"] if v["id"] == vendor)["models"][k]["id"]


def test_a_key_goes_in_and_never_comes_out(client, file, settings):
    url = "/api/v2/configuration/keys/anthropic"
    assert client.put(url, json={"key": f" {KEY} "}).status_code == 204
    assert keys.current().read("anthropic") == KEY
    pages = [client.get(p).text for p in ("/api/v2/configuration", "/api/v2/providers", "/api/v2/session")]
    assert KEY not in "".join(pages) and KEY[:8] not in "".join(pages) and '"key":"saved"' in pages[0]
    assert KEY not in file.read_text() and not any(
        KEY.encode() in f.read_bytes() for f in settings.data_dir.rglob("*") if f.is_file())
    refused = client.put(url, json={"key": "bad key with spaces"})
    assert refused.status_code == 400 and "bad key" not in refused.text
    assert client.put("/api/v2/configuration/keys/evil", json={"key": KEY}).status_code == 422
    assert client.put(url, json={"key": KEY}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.delete(url).status_code == 204 and keys.current().read("anthropic") is None


def test_switching_a_provider_on_needs_a_key_consent_and_limits(client, file):
    c = shown(client)
    before = file.read_text()

    def said(**change) -> str:
        answer = client.put("/api/v2/configuration", json=edit(c, cloud={**TERMS, **change}))
        assert answer.status_code == 400 and file.read_text() == before
        return answer.json()["detail"]
    assert "consent" in said(share_source=False)
    assert "spending limit" in said(max_month_cost_microusd=0)
    assert "no API key" in said()


def test_a_cloud_model_is_chosen_and_given_up_again_without_losing_a_local_one(client, file):
    keys.current().write("anthropic", KEY)
    c = shown(client)
    cloudy = edit(c, cloud=TERMS, primary={"coder": model_of(c, "anthropic", 1)})
    fields = {x["field"]: x["after"] for x in client.post("/api/v2/configuration/check", json=cloudy).json()["changes"]}
    assert fields["Cloud providers that receive source code"] == "Anthropic"
    assert fields["Spending limit for one workflow"] == "$2.00" and fields["coder: other starting models"] == "none"
    after = client.put("/api/v2/configuration", json=cloudy).json()["config"]
    saved = load(file)
    assert saved.assignments[0].primary.model_id == "claude-opus-5-6" and saved.assignments[0].primary.price
    assert saved.allow_paid and saved.data.source_to == ("local", "anthropic")
    assert {t.model_id for t in saved.models} >= {"small:1b"}, "local models stay available"
    early = client.put("/api/v2/configuration", json=edit(after, cloud={**TERMS, "vendors": []}))
    assert early.status_code == 400 and "choose another model" in early.json()["detail"]
    home = edit(after, cloud={**TERMS, "vendors": []}, primary={"coder": c["roles"][0]["primary"]})
    assert client.put("/api/v2/configuration", json=home).status_code == 200
    back = load(file)
    assert not (back.allow_cloud or back.allow_paid) and [p.id for p in back.providers] == ["local"]
    assert back.assignments[0].primary.model_id == saved.assignments[1].primary.model_id
    assert {t["model"] for t in shown(client)["targets"]} == {t["model"] for t in c["targets"]}


def test_an_edit_without_a_cloud_part_leaves_the_terms_alone(client, file):
    keys.current().write("anthropic", KEY)
    client.put("/api/v2/configuration", json=edit(shown(client), cloud=TERMS))
    c = shown(client)
    assert client.put("/api/v2/configuration", json={**edit(c), "profile": "quality"}).status_code == 200
    now = load(file)
    assert now.allow_paid and now.limits.max_cost_microusd == 2_000_000 and now.profile == "quality"


def test_testing_a_key_reads_the_model_list_only(client, monkeypatch):
    keys.current().write("anthropic", KEY)
    wire = Wire("anthropic")
    monkeypatch.setattr(service, "HttpTransport", lambda: wire)
    url = "/api/v2/configuration/keys/anthropic/test"
    assert client.post(url).json() == {"ok": True, "detail": None, "missing": []} and wire.posts == []
    monkeypatch.setattr(wire, "get", lambda *a, **k: Response(401, f"invalid {KEY}"))
    answer = client.post(url)
    assert answer.json()["ok"] is False and "401" in answer.json()["detail"] and KEY not in answer.text
    keys.current().delete("anthropic")
    assert client.post(url).status_code == 400


def test_a_refused_key_request_does_not_repeat_the_key(client):
    for body in ({"apikey": KEY}, {"key": [KEY]}, KEY):
        answer = client.put("/api/v2/configuration/keys/openai", json=body)
        assert answer.status_code == 422 and KEY not in answer.text and answer.json()["detail"][0]["msg"]


def test_a_key_in_use_is_not_removed(client):
    keys.current().write("anthropic", KEY)
    client.put("/api/v2/configuration", json=edit(shown(client), cloud=TERMS))
    refused = client.delete("/api/v2/configuration/keys/anthropic")
    assert refused.status_code == 400 and "switch it off" in refused.json()["detail"]
    assert keys.current().read("anthropic") == KEY


def saved(content: dict):
    from systemfactory.v2.config.load import parse
    return parse(json.dumps(content))


def applied(before, primary: str | None = None, cloud: CloudEdit | None = None):
    return apply(before, ConfigEdit(base_sha256=digest(before), profile=before.profile, cloud=cloud, roles=[
        RoleEdit(role=a.role, primary=primary if primary and a.role == "coder" else target_id(a.primary))
        for a in before.assignments]))


def catalog_model(before, vendor: str, name: str) -> tuple[str, dict]:
    ident, t = next((k, t) for k, t in catalog_targets(before, vendor).items() if t.model_id == name)
    return ident, t.model_dump(mode="json", exclude_unset=True)


def test_a_promoted_model_of_another_provider_survives_switching_the_first_one_off():
    plain = paid_config()
    _, dear = catalog_model(plain, "openai", "gpt-6.3-astra")
    ident, mine = catalog_model(plain, "anthropic", "claude-opus-5-6")
    both = [*paid("openai")["providers"], *paid()["providers"]]
    before = saved({**paid(), "providers": both, "data": {"source_to": ["openai", "anthropic"]}, "assignments": [
        {"role": "coder", "primary": dear, "shortlist": [mine]}, *paid()["assignments"][1:]]})
    after = applied(before, ident, CloudEdit(vendors=["anthropic"], share_source=True, max_cost_microusd=1,
                                             max_month_cost_microusd=1))
    assert after.assignments[0].primary.model_id == "claude-opus-5-6" and after.assignments[0].shortlist == ()


def test_limits_written_by_hand_for_a_catalog_model_are_kept():
    _, mine = catalog_model(paid_config(), "anthropic", "claude-haiku-5-5")
    small = {**mine, "context_limit": 20_000, "max_output_tokens": 2_000}
    before = paid_config(models=[small])
    assert [t.max_output_tokens for t in applied(before).models] == [2_000] and changes(before, applied(before)) == []


def test_an_edit_takes_over_the_catalogs_present_price_and_says_so():
    ident, mine = catalog_model(paid_config(), "anthropic", "claude-sonnet-5-6")
    old = {**mine, "price": {**PRICE, "input_microusd": 1}}
    _, first = catalog_model(paid_config(), "anthropic", "claude-fable-5-2")
    before = paid_config(assignments=[{"role": "coder", "primary": first, "shortlist": [old]},
                                      *({"role": r, "primary": old} for r in ("reviewer_a", "reviewer_b"))])
    after = applied(before, ident)
    assert after.assignments[0].primary.price == after.assignments[1].primary.price
    assert after.assignments[1].primary.price.input_microusd == 2_000_000
    assert any(c["field"].startswith("price of") and c["after"].startswith("$2.00 in") for c in changes(before, after))


def test_small_changes_of_a_limit_and_lost_settings_are_shown():
    own = paid_config(providers=[{**paid()["providers"][0], "credential_env": "MY_KEY"}])
    more = applied(own, cloud=CloudEdit(vendors=["anthropic"], share_source=True, max_cost_microusd=1_004_000,
                                        max_month_cost_microusd=5_000_000))
    assert {"field": "Spending limit for one workflow", "before": "$1.00", "after": "$1.004"} in changes(own, more)
    local = saved(config(models=[], providers=[*config()["providers"], own.providers[0].model_dump(mode="json",
                  exclude_unset=True)], allow_cloud=True, allow_paid=True, data={"source_to": ["local", "anthropic"]},
                  limits=paid()["limits"]))
    off = applied(local, cloud=CloudEdit(vendors=[], max_cost_microusd=0, max_month_cost_microusd=0))
    assert any("MY_KEY" in c["before"] for c in changes(local, off))


@pytest.mark.parametrize("now, match", [
    (PaidTerms(frozenset(), 10**9, 10**9), "switched off"), (PaidTerms(frozenset({"anthropic"}), 10, 10**9), "cost_usd"),
    (PaidTerms(frozenset({"anthropic"}), 10**9, 10), "monthly limit")])
def test_the_present_terms_also_bind_workflows_started_earlier(orch, wired, now, match):
    wire = wired(Wire("anthropic", message()))
    wf = submitted(orch)
    orch.store.paid_terms = lambda: now
    with pytest.raises((BudgetRefused, llm.AccessRefused), match=match):
        ask(orch, wf)
    assert wire.posts == []
    orch.store.paid_terms = lambda: PaidTerms(frozenset({"anthropic"}), 10**9, 10**9)
    ask(orch, wf)


def test_the_server_applies_the_terms_of_its_present_configuration(settings, file):
    keys.current().write("anthropic", KEY)
    app = create_app(settings, start_worker=False, config=load(file), config_path=file)
    with TestClient(app, base_url=HOST) as c:
        terms = app.state.orch.store.paid_terms
        assert terms() == PaidTerms(frozenset(), 0, 0)
        c.put("/api/v2/configuration", json=edit(shown(c), cloud=TERMS))
        assert terms() == PaidTerms(frozenset({"anthropic"}), 2_000_000, 20_000_000)


def test_a_reply_in_parts_is_read_without_its_reasoning():
    parts = completion("mistral-large-4-0", None)
    parts["choices"][0]["message"]["content"] = [{"type": "thinking", "thinking": [{"type": "text", "text": "hidden"}]},
                                                 {"type": "text", "text": "{}"}]
    assert adapter("mistral", Wire("mistral", parts)).chat(request("mistral"), timeout=5).content == "{}"


def test_the_reservation_covers_the_schema_as_it_is_sent(orch, wired):
    wire = wired(Wire("anthropic", message()))
    wf = submitted(orch)
    ask(orch, wf)
    sent = json.dumps(wire.posts[0][1]["output_config"]["format"]["schema"])
    assert Ledger(orch.store).entries(wf)[0]["reserved_input_tokens"] >= len(sent) + len("question")


def test_a_store_that_cannot_be_read_is_reported_beside_its_provider(client, monkeypatch):
    def broken(vendor):
        raise keys.KeyStoreError("The key could not be read")
    monkeypatch.setattr(keys.current(), "read", broken)
    assert {v["problem"] for v in shown(client)["cloud"]["vendors"]} == {"The key could not be read"}


def test_chat_does_not_use_a_paid_model(client, monkeypatch):
    keys.current().write("anthropic", KEY)
    wire = Wire("anthropic")
    monkeypatch.setattr(service, "HttpTransport", lambda: wire)
    c = shown(client)
    client.put("/api/v2/configuration", json=edit(c, cloud=TERMS, primary={"coder": model_of(c, "anthropic")}))
    talk = client.post("/api/v2/conversations", json={}).json()["id"]
    answer = client.post(f"/api/v2/conversations/{talk}/messages", json={"text": "hello"}).text
    assert "local models only" in answer and wire.posts == []


def test_the_view_names_the_provider_that_cloud_api_would_contact(client):
    listed = {v["id"]: v["endpoint"] for v in shown(client)["cloud"]["vendors"]}
    assert listed == {v.id: v.origin + v.api_prefix for v in vendors().values()} and cloud_api.CHECK_SECONDS <= 10
