"""Loads and unloads models on a server the operator lets System Factory manage (D71).

Every step happens while the caller holds the device slot, so nothing generates during a change. The rules:

- Only a model that System Factory loaded in this run of the server is unloaded. A server that holds one model ends the
  old one by itself when another is loaded, so a foreign model there refuses the load before anything is sent.
- Memory is measured, never assumed: a load needs a measured footprint or a configured floor, and enough free VRAM.
- The server's answer decides what is loaded. Without an answer the change stays recorded as unfinished, and the next
  managed call follows it to its end before it does anything else."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from ... import llm
from ..config.schema import Resources, Target
from ..providers.ports import Capabilities, Inventory, Lifecycle
from . import monitor
from .admission import shortage
from .model_activity import ModelActivity, State
from .ports import Sampler, Snapshot
from .register import Action, Register, RegisterDamaged, Server
from .residency import Resident, alone
from .watch import Watch, watch_load

log = logging.getLogger("systemfactory")

DISCOVERY_SECONDS = 5.0
POLL_SECONDS = 1.0
QUIET_LOOKS = 2          # in a row, before an unfinished change counts as over: the server may not have begun it yet
BUSY_SECONDS = 30.0      # how long another client may keep our model in use before the switch is given up
SETTLE_SECONDS = 10.0    # memory of a model that just ended can take a moment to come back
RAM_LEFT_MIB = 2048      # beside a model whose RAM use was measured: the system and the test containers need some
ADOPT_LOADS = 2          # an interrupted load counts as ours for this many load limits after it was begun
SOURCE = "Basalt, asked by System Factory"

Verify = Callable[[Inventory], Capabilities]


@dataclass(frozen=True)
class Clock:
    """The caller's patience: a limit in seconds and its own reasons to stop."""
    timeout: float
    should_stop: Callable[[], None]
    started: float = field(default_factory=time.monotonic)

    @property
    def left(self) -> float:
        return self.timeout - (time.monotonic() - self.started)

    def check(self, what: str) -> None:
        self.should_stop()
        if self.left <= 0:
            raise llm.InferenceTimeout(f"{what} took longer than {self.timeout:.0f}s; no request was sent", sent=False)

    def pause(self, what: str) -> None:
        self.check(what)
        time.sleep(min(POLL_SECONDS, max(self.left, 0.0)))


@dataclass(frozen=True)
class ModelManager:
    server: Lifecycle
    register: Register
    limits: Resources = field(default_factory=Resources)
    models: ModelActivity | None = None
    sampler: Sampler | None = None

    @property
    def key(self) -> str:
        return self.server.base_url

    # ---- what callers ask for
    def make_ready(self, target: Target, verify: Verify, *, timeout: float,
                   should_stop: Callable[[], None]) -> dict[str, Any]:
        """Have `target` loaded and confirmed, or raise with nothing sent to a model. Returns what was done."""
        clock = Clock(min(timeout, self.server.endpoint.load_timeout_seconds), should_stop)
        found, known = self._settled(clock, verify)
        seen, where = verify(found), target.label
        if seen.residency == "loaded":
            return self._keep(known, seen)
        self._refuse_unclear(where, known, seen)
        need, basis = self._need(target)
        ram = self._need_ram(target)
        unload = self._others(found, known, target, need)
        begun = time.monotonic()
        for model in unload:
            known = self._unload(known, model, clock)
        freed = round(time.monotonic() - begun, 3) if unload else 0.0
        self._await_room(where, need, ram, clock, patient=bool(unload))
        found = self._discover()  # somebody else may have used the server in the meantime
        seen = verify(found)
        if seen.residency == "loaded":
            return self._keep(known, seen)
        self._refuse_unclear(where, known, seen)
        if self._others(found, known, target, need) or any(m.residency == "loading" for m in found.models):
            raise llm.ProviderUnavailable(f"{where}: another program is changing the models there; nothing was sent",
                                          sent=False)
        before, begun = self._free(), time.monotonic()
        self._load(known, seen, clock)
        seconds = round(time.monotonic() - begun, 3)
        if verify(self._discover()).residency != "loaded":
            raise llm.ProviderUnavailable(f"{where}: the server reported the load as done but does not list the model "
                                          "as loaded; nothing was sent", sent=False)
        return {"action": "loaded", "ours": True, "unloaded": list(unload), "unload_seconds": freed,
                "load_seconds": seconds, "needed_vram_mib": need, "needed_vram_source": basis, "needed_ram_mib": ram,
                "free_vram_before_mib": before, "free_vram_after_mib": self._free()}

    def _keep(self, known: Server, seen: Capabilities) -> dict[str, Any]:
        model = seen.model.model_id
        self._write(known.used(model))
        self._report(model, "loaded", source="Basalt model list")
        return {"action": "kept", "ours": known.owns(model, seen.server_run)}

    @staticmethod
    def _refuse_unclear(where: str, known: Server, seen: Capabilities) -> None:
        if seen.asleep and not known.owns(seen.model.model_id, seen.server_run):
            raise llm.ProviderUnavailable(f"{where}: somebody else loaded it and it is asleep; wake or unload it in the "
                                          "server first", sent=False)
        if seen.residency == "unknown":
            raise llm.ProviderUnavailable(f"{where}: the server does not say whether the model is loaded", sent=False)

    def unfinished(self) -> bool:
        return self._known().pending is not None

    def release(self, *, idle_seconds: float = 0.0, timeout: float, should_stop: Callable[[], None]) -> list[str]:
        """Unload what is ours and has not been used for `idle_seconds`."""
        clock = Clock(timeout, should_stop)
        found, known = self._settled(clock, None)
        if found.status != "ready":
            raise llm.ProviderUnavailable(f"provider {found.provider_id}: {found.status}: {found.safe_detail}", sent=False)
        now = time.time()
        due = [m for m, o in known.owned.items() if now - o.last_used >= idle_seconds]
        for model in due:
            known = self._unload(known, model, clock)
        return due

    def used(self, model: str) -> None:
        """A call to `model` just ended: idle time counts from here."""
        try:
            self.register.write(self.key, self.register.server(self.key).used(model))
        except (OSError, RegisterDamaged) as e:
            log.warning("the use of a managed model could not be recorded: %s", e)

    # ---- where things stand
    def _discover(self) -> Inventory:
        return self.server.discover(timeout=DISCOVERY_SECONDS)

    def _settled(self, clock: Clock, verify: Verify | None) -> tuple[Inventory, Server]:
        """Wait until the server changes nothing any more, then bring the register in line with what it reports."""
        known = self._known()
        quiet = 0
        while True:
            clock.check("waiting for the model server")
            found = self._discover()
            moving = [m for m in found.models if m.residency == "loading"]
            for m in moving:
                self._report(m.model.model_id, "loading", source="Basalt model list")
            if found.status not in ("ready", "loading"):
                if known.pending:
                    raise unsettled(found)
                if verify is not None:
                    verify(found)  # says what is wrong
                return found, known
            quiet = 0 if moving or found.status == "loading" else quiet + 1
            if quiet >= (QUIET_LOOKS if known.pending else 1):
                return found, self._reconcile(found, known)
            clock.pause("waiting for the model server")

    def _reconcile(self, found: Inventory, known: Server) -> Server:
        rows = {m.model.model_id: m for m in found.models}
        p, state = known.pending, known.settled()
        if p is not None:
            row = rows.get(p.model)
            here = row is not None and _resident(row)
            # Basalt does not say who loaded a model. Long after our request it may have been somebody else.
            recent = time.time() - p.since <= ADOPT_LOADS * self.server.endpoint.load_timeout_seconds
            if p.action == "load" and recent and row is not None and here and p.run and p.run == row.server_run:
                state = state.with_model(p.model, row.server_run)  # our load ended well after we stopped looking
            if row is not None:
                self._report(p.model, row.residency, source="Basalt model list, after an interrupted change")
        for model in list(state.owned):
            row = rows.get(model)
            if row is None or not _resident(row) or not state.owns(model, row.server_run):
                state = state.without(model)  # unloaded, or from an earlier run of the server
        return state if state == known else self._write(state)

    def _others(self, found: Inventory, known: Server, target: Target, need: int) -> tuple[str, ...]:
        """The models that must go first. Decided completely before the first of them is touched."""
        residents = [Resident(m.model.model_id, None, known.owned[m.model.model_id].last_used
                              if m.model.model_id in known.owned else 0.0, known.owns(m.model.model_id, m.server_run))
                     for m in found.models if m.model.model_id != target.model_id
                     and (_resident(m) or m.residency == "unknown")]
        total = max((s.vram_total_mib for s in self._fresh() if s.vram_total_mib is not None), default=None)
        plan = alone(need, residents, total_mib=total)
        if not plan.fits:
            raise llm.ProviderUnavailable(f"{target.label}: not loaded: {plan.reason}; nothing was changed", sent=False)
        return plan.unload

    def _need_ram(self, target: Target) -> int | None:
        """Available RAM to ask for, or None when nothing is configured. More than the machine has is refused here,
        before another model is unloaded for it."""
        floor = self.limits.min_available_ram_mib
        if target.load_ram_mib is None:
            return floor
        need = max(target.load_ram_mib + RAM_LEFT_MIB, floor or 0)
        total = max((s.ram_total_mib for s in self._fresh() if s.ram_total_mib is not None), default=None)
        if total is not None and need > total:
            raise llm.ProviderUnavailable(f"{target.label}: not loaded: needs {need} MiB of RAM and this machine has "
                                          f"{total} MiB; nothing was changed", sent=False)
        return need

    def _need(self, target: Target) -> tuple[int, str]:
        measured = target.footprint.measured(target.context_limit, target.quantization).total_mib \
            if target.footprint else None
        floor = self.limits.min_free_vram_mib
        if measured is None and not floor:
            raise llm.UnsupportedRequest(f"{target.label}: not loaded: its memory use is unknown. Configure a measured "
                                         "footprint for it, or resources.min_free_vram_mib", sent=False)
        if measured is not None and measured >= (floor or 0):
            return measured, f"measured footprint ({target.footprint.source})" if target.footprint else ""
        return floor or 0, "configured floor"

    def _fresh(self) -> list[Snapshot]:
        return [s for s in (self.sampler or monitor.sample)() if s.fresh(self.limits.max_snapshot_age_seconds)]

    def _free(self) -> int | None:
        return max((s.vram_free_mib for s in self._fresh() if s.vram_free_mib is not None), default=None)

    def _await_room(self, where: str, need: int, ram: int | None, clock: Clock, *, patient: bool) -> None:
        limits = self.limits.model_copy(update={"min_free_vram_mib": need, "min_available_ram_mib": ram})
        give_up = time.monotonic() + (SETTLE_SECONDS if patient else 0.0)
        while (problem := shortage(limits, self.sampler or monitor.sample, loaded=False)) is not None:
            if time.monotonic() >= give_up:
                raise llm.ProviderUnavailable(f"{where}: not loaded: {problem}", sent=False)
            clock.pause(f"{where}: waiting for free memory")

    # ---- the two changes
    def _load(self, known: Server, seen: Capabilities, clock: Clock) -> None:
        model = seen.model.model_id
        clock.check(f"loading {model}")  # no request without time to see its end
        known = self._write(known.begin("load", model, seen.server_run))
        self._report(model, "requested", source="load requested by System Factory")
        with self._sending("load", model, known), self._watch(model):
            reply = self.server.load(model, timeout=clock.left, should_stop=clock.should_stop)
        if reply.outcome == "done":
            self._write(known.settled().with_model(model, seen.server_run))
            self._report(model, "loaded", source=SOURCE)
            return
        self._write(known.settled())  # the server answered: this load is over
        self._report(model, "failed", source=SOURCE, detail=reply.detail)
        raise llm.ProviderUnavailable(f"{model} did not load: {reply.detail}; nothing was sent to it", sent=False)

    def _unload(self, known: Server, model: str, clock: Clock) -> Server:
        clock.check(f"unloading {model}")
        known = self._write(known.begin("unload", model, known.owned[model].run))
        self._report(model, "unloading", source="unload requested by System Factory")
        give_up = time.monotonic() + BUSY_SECONDS
        while True:
            with self._sending("unload", model, known):
                reply = self.server.unload(model, timeout=max(clock.left, 0.05), should_stop=clock.should_stop)
            if reply.outcome == "done":
                known = self._write(known.settled().without(model))
                self._report(model, "unloaded", source=SOURCE)
                return known
            if reply.outcome != "busy" or time.monotonic() >= give_up:
                self._write(known.settled())
                self._report(model, "loaded", source=SOURCE, detail="the server did not unload it")
                raise llm.ProviderUnavailable(f"{model} was not unloaded: {reply.detail}; nothing was sent", sent=False)
            with self._sending("unload", model, known, asked=False):
                clock.pause(f"unloading {model}")

    @contextmanager
    def _sending(self, action: Action, model: str, known: Server, *, asked: bool = True) -> Iterator[None]:
        """An end without the server's answer. The record of an unfinished change stays unless nothing was sent."""
        try:
            yield
        except BaseException as e:
            if not asked or getattr(e, "sent", True) is False:
                self._write(known.settled())
                self._report(model, "loaded" if action == "unload" else "unloaded", source="System Factory",
                             detail=f"the {action} was not started")
                raise
            failed = isinstance(e, llm.ProviderError)
            self._report(model, "unknown" if failed else "cancelled", source="System Factory",
                         detail=f"no answer to the {action}; the server may still finish it")
            if isinstance(e, llm.InferenceTimeout):
                raise llm.InferenceTimeout(f"the {action} of {model} did not finish in time; it is followed up by the "
                                           "next call to this server", sent=False) from e
            if failed:
                raise llm.ChangeUnfinished(f"the connection was lost during the {action} of {model}: {e}",
                                           sent=False) from e
            raise

    # ---- records
    def _known(self) -> Server:
        try:
            return self.register.server(self.key)
        except RegisterDamaged as e:
            raise llm.CapacityUncertain(f"{e}; nothing was sent", sent=False) from e

    def _write(self, state: Server) -> Server:
        try:
            return self.register.write(self.key, state)
        except (OSError, RegisterDamaged) as e:
            raise llm.CapacityUncertain(f"the model register cannot be written: {e}; nothing was sent to a model",
                                        sent=False) from e

    def _report(self, model: str, state: State, *, source: str, detail: str | None = None) -> None:
        if self.models is not None:
            self.models.observe(self.server.endpoint.id, model, state, source=source, detail=detail)

    def _watch(self, model: str) -> Watch:
        return watch_load(self.server, model, self.models)


def unsettled(found: Inventory) -> llm.ChangeUnfinished:
    return llm.ChangeUnfinished(f"provider {found.provider_id}: a model change there was interrupted and the server is "
                                f"{found.status}: {found.safe_detail}", sent=False)


def _resident(row: Capabilities) -> bool:
    return row.residency == "loaded" or row.asleep
