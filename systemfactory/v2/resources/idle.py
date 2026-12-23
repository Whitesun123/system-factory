"""Unloads our own models after the configured idle time, so that an unused model does not keep the GPU's memory, and
tells this process's view what other processes of System Factory loaded or unloaded (the register is shared)."""
from __future__ import annotations

import logging
import os
import threading
import time

from ... import llm
from ..config.load import ConfigError
from ..config.schema import WorkflowConfig
from ..providers.service import connect, manager_for
from .device import DeviceBusy, DeviceError, DeviceSlot
from .model_activity import ModelActivity
from .register import RegisterDamaged

log = logging.getLogger("systemfactory")

LOOK_SECONDS = 15.0
REGISTER_SECONDS = 2.0  # reads one small local file
REGISTER_SOURCE = "System Factory's register"
UNLOAD_SECONDS = 60.0
SLOT_SECONDS = 10.0  # long enough to see that the device is idle after a call that was cut off


def unload_idle(config: WorkflowConfig, models: ModelActivity | None, *, stop: threading.Event | None = None) -> list[str]:
    """One look at every managed provider with an idle time. A slot in use means that somebody works: not now."""
    done: list[str] = []
    for endpoint in config.providers:
        if not endpoint.manage_models or endpoint.unload_idle_seconds is None:
            continue
        adapter, slot = connect(endpoint, environ=os.environ), DeviceSlot()
        if not slot.models.server(adapter.base_url).owned:
            continue  # nothing of ours: the server is not even contacted
        manager = manager_for(adapter, config.resources, models)

        def check() -> None:
            if stop is not None and stop.is_set():
                raise llm.ProviderError("stopping", sent=False)

        try:
            grant = slot.acquire({"call_id": "idle-unload", "model": None, "base_url": adapter.base_url}, timeout=SLOT_SECONDS,
                                 check=check, settles=adapter.base_url)
        except DeviceBusy:
            continue
        try:
            done += manager.release(idle_seconds=endpoint.unload_idle_seconds, timeout=UNLOAD_SECONDS, should_stop=check)
        finally:
            grant.release(completion_known=True)  # no generation ran; an open change has its own record
    return done


Ours = frozenset[tuple[str, str]]


def follow_register(config: WorkflowConfig, models: ModelActivity, before: Ours | None) -> Ours:
    """Report what changed in the register since `before`. An unfinished change is reported by whoever settles it."""
    now: set[tuple[str, str]] = set()
    register = DeviceSlot().models
    for endpoint in config.providers:
        if not endpoint.manage_models:
            continue
        known = register.server(connect(endpoint, environ=os.environ).base_url)
        if known.pending is not None:
            now |= {x for x in before or () if x[0] == endpoint.id}
            continue
        now |= {(endpoint.id, model) for model in known.owned}
    if before is not None:  # what was there at the start may be from an earlier run of the server
        for provider, model in before - now:
            models.observe(provider, model, "unloaded", source=REGISTER_SOURCE)
        for provider, model in now - before:
            models.observe(provider, model, "loaded", source=REGISTER_SOURCE)
    return frozenset(now)


class IdleUnloader:
    """Looks now and then while the server runs. Failures are logged and tried again at the next look."""

    def __init__(self, config: WorkflowConfig | None, models: ModelActivity):
        self._config, self._models = config, models
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._config is None or not any(p.manage_models for p in self._config.providers):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sf-idle-models", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        assert self._config is not None
        ours: Ours | None = None
        due = time.monotonic() + LOOK_SECONDS
        while not self._stop.wait(min(REGISTER_SECONDS, LOOK_SECONDS)):
            try:
                ours = follow_register(self._config, self._models, ours)
                if time.monotonic() < due or not any(p.unload_idle_seconds for p in self._config.providers):
                    continue
                due = time.monotonic() + LOOK_SECONDS
                for model in unload_idle(self._config, self._models, stop=self._stop):
                    log.info("unloaded %s after its idle time", model)
            except (llm.ProviderError, DeviceError, ConfigError, RegisterDamaged, OSError) as e:
                log.warning("idle unloading: %s: %s", type(e).__name__, llm.redact(str(e)))
