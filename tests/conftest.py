from datetime import datetime, timezone

import pytest

from systemfactory.config import Settings
from systemfactory.execution import DockerExecutionBackend
from systemfactory.demo import SAMPLES, init_demo_repo
from systemfactory.orchestrator import Orchestrator, Worker
from systemfactory.v2.config import keys
from systemfactory.v2.resources import device, monitor
from systemfactory.v2.resources.ports import Snapshot


DOCKER_OK, DOCKER_WHY = DockerExecutionBackend().available()
# Model roles (including scripted test doubles behind them) always execute in the container since M1.6.
needs_docker = pytest.mark.skipif(not DOCKER_OK, reason=f"docker sandbox unavailable: {DOCKER_WHY}")


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch, tmp_path_factory):
    """Tests never depend on the developer's runtime configuration, keys or a running Ollama."""
    for var in ("SF_RUNTIME", "SF_REVIEWERS", "SF_DATA_DIR", "SF_CODER_MODEL", "SF_REVIEWER_A_MODEL",
                "SF_REVIEWER_B_MODEL", "ANTHROPIC_API_KEY", "SF_ALLOW_PAID_INFERENCE"):
        monkeypatch.delenv(var, raising=False)
    # a slot of its own and a quiet synthetic GPU: tests never wait for, or mark, the developer's real device
    monkeypatch.setenv("SF_DEVICE_DIR", str(tmp_path_factory.mktemp("device")))
    monkeypatch.setattr(monitor, "sample", lambda: (Snapshot(datetime.now(timezone.utc), "fixture-gpu", 16000, 12000,
                                                             32000, 16000, "fixture", 0),))
    monkeypatch.setattr(device, "IDLE_POLL_SECONDS", 0.01)
    monkeypatch.setattr(keys, "_store", keys.MemoryKeyStore())  # never the developer's saved API keys
    monkeypatch.setenv("SF_OLLAMA_URL", "http://127.0.0.1:9")  # closed port: provider is unreachable


@pytest.fixture
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "data")
    init_demo_repo(s)
    return s


@pytest.fixture
def orch(settings):
    return Orchestrator(settings)


def submit_sample(orch, key, **kw):
    s = SAMPLES[key]
    return orch.submit(s["title"], s["body"], source=f"sample:{key}", **kw)


def run_all(orch):
    return Worker(orch, concurrency=1).run_until_idle()
