"""Reads a Basalt server's own figures while one of our requests runs there, and passes them to the activity view.

Display only: a figure that cannot be read is simply missing, and nothing here can fail or delay the request. No
polling happens between requests. The readers pick numbers by field name, so no text of a reply is passed on."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote

from ..providers.basalt_telemetry import expert_cells, load_percent, slot_progress
from .model_activity import ModelActivity

log = logging.getLogger("systemfactory")

LOAD_SECONDS, SLOT_SECONDS, CELL_SECONDS = 1.0, 0.5, 2.0
READ_SECONDS = 2.0
MAX_FAILURES = 3
PERCENT_STEP = 5
Look = Callable[[], None]


@runtime_checkable
class Readable(Protocol):
    @property
    def provider_id(self) -> str: ...

    def read(self, path: str, *, timeout: float) -> Any: ...


class Watch:
    """Runs `looks`, each at its own interval, for as long as the block lasts."""

    def __init__(self, looks: tuple[tuple[float, Look], ...]):
        self._looks = looks
        self._over = threading.Event()

    def __enter__(self) -> Watch:
        if self._looks:
            threading.Thread(target=self._run, name="sf-watch", daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._over.set()  # a read under way ends by itself; `running` keeps its result out

    @property
    def running(self) -> bool:
        return not self._over.is_set()

    def _run(self) -> None:
        due = {i: time.monotonic() + every for i, (every, _) in enumerate(self._looks)}
        failures = dict.fromkeys(due, 0)
        while due and not self._over.wait(max(min(due.values()) - time.monotonic(), 0.0)):
            i = min(due, key=lambda k: due[k])
            every, look = self._looks[i]
            try:
                look()
                failures[i] = 0
            except Exception as e:  # noqa: BLE001  display figures must never disturb the request they describe
                failures[i] += 1
                log.debug("a status reading failed: %s", type(e).__name__)
            if failures[i] >= MAX_FAILURES:
                del due[i]
            else:
                due[i] = time.monotonic() + every


def watch_load(server: object, model: str, models: ModelActivity | None) -> Watch:
    if models is None or not isinstance(server, Readable):
        return Watch(())

    def look() -> None:
        health = server.read("/health", timeout=READ_SECONDS)
        if not isinstance(health, dict) or health.get("loading") is not True or health.get("model") != model:
            return
        percent = load_percent(health)
        if watch.running:
            models.observe(server.provider_id, model, "loading", source="Basalt /health",
                           percent=None if percent is None else float(percent // PERCENT_STEP * PERCENT_STEP))

    watch = Watch(((LOAD_SECONDS, look),))
    return watch


def watch_request(server: object, model: str, models: ModelActivity | None) -> Watch:
    if models is None or not isinstance(server, Readable):
        return Watch(())
    provider, name = server.provider_id, quote(model, safe="")

    def slots() -> None:
        seen = slot_progress(server.read("/slots", timeout=READ_SECONDS), provider=provider, model=model, at=time.time())
        if seen is not None and watch.running:
            models.progress(seen)

    def experts() -> None:
        seen = expert_cells(server.read(f"/metrics?model={name}", timeout=READ_SECONDS), provider=provider, model=model,
                            at=time.time())
        if seen is not None and watch.running:
            models.cells(seen)

    watch = Watch(((SLOT_SECONDS, slots), (CELL_SECONDS, experts)))
    return watch
