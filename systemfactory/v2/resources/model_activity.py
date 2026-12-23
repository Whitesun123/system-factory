"""What this process has observed of its models: lifecycle, generation progress and, if ever supplied, engine figures.

This is the one place where such observations enter the dashboard. Whoever calls a method states what a provider really
answered; nothing here polls, predicts or fills in. It is a display record: it is kept in memory, it never admits a
call and it is not the residency planner's input.

The lifecycle manager calls `observe` when a provider confirms a step; `watch` reads the provider's status routes
during a request and calls `progress` and `cells` (see `providers/basalt_telemetry.py`)."""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Literal, get_args

State = Literal["requested", "loading", "loaded", "unloading", "unloaded", "failed", "cancelled", "unavailable", "unknown"]
Stage = Literal["queued", "reading", "generating", "idle"]
CellKind = Literal["experts", "weights"]
HISTORY = 200
MAX_CELLS = 4096


@dataclass(frozen=True, slots=True)
class Observation:
    seq: int
    at: float
    provider: str
    model: str
    state: State
    source: str               # who said so, in words for a person
    percent: float | None = None  # only a figure the provider reported
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class Progress:
    """Counters of the running request, as the provider reports them. None is not reported."""
    at: float
    provider: str
    model: str
    stage: Stage
    source: str
    prompt_tokens: int | None = None
    prompt_done: int | None = None
    generated: int | None = None
    tokens_per_second: float | None = None
    context_used: int | None = None
    context_limit: int | None = None


@dataclass(frozen=True, slots=True)
class Cells:
    """Measured activity inside the engine: one value per slice of the model's (layer, expert) pairs, in layer order.
    `kind` "weights" is a dense model's placement and carries no activity."""
    at: float
    provider: str
    model: str
    kind: CellKind
    source: str
    activity: tuple[float, ...]
    placement: tuple[int, ...] = ()
    total: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in get_args(CellKind) or not 0 < len(self.activity) <= MAX_CELLS:
            raise ValueError("the engine figures do not have a supported shape")
        if self.placement and len(self.placement) != len(self.activity):
            raise ValueError("placement and activity describe different cells")
        if any(not 0 <= v < float("inf") for v in self.activity):
            raise ValueError("activity must be finite and not negative")


class ModelActivity:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._log: deque[Observation] = deque(maxlen=HISTORY)
        self._last: dict[tuple[str, str], Observation] = {}
        self._progress: tuple[int, Progress] | None = None
        self._cells: tuple[int, Cells] | None = None

    def observe(self, provider: str, model: str, state: State, *, source: str, at: float | None = None,
                percent: float | None = None, detail: str | None = None) -> None:
        """Record a change. Repeating what is already known adds nothing, nor does a request to the model that
        answered last: that one is loaded as far as anybody knows."""
        if state not in get_args(State):
            raise ValueError(f"unknown model state {state!r}")
        with self._lock:
            last = self._last.get((provider, model))
            if last and (last.state, last.percent, last.detail) == (state, percent, detail):
                return
            if state == "requested" and last and last.state == "loaded" and self._log[-1] is last:
                return
            seen = Observation(next(self._seq), time.time() if at is None else at, provider, model, state, source,
                               percent, detail)
            self._log.append(seen)
            self._last[(provider, model)] = seen

    def progress(self, item: Progress) -> None:
        with self._lock:
            self._progress = (next(self._seq), item)

    def cells(self, item: Cells) -> None:
        with self._lock:
            self._cells = (next(self._seq), item)

    def newest(self) -> int:
        with self._lock:
            return max([self._log[-1].seq if self._log else 0, *(x[0] for x in (self._progress, self._cells) if x)])

    def history(self) -> list[dict[str, Any]]:
        """The recent changes and, however long ago, the last one of every model."""
        with self._lock:
            kept = {o.seq: o for o in (*self._last.values(), *self._log)}
        return [asdict(kept[seq]) for seq in sorted(kept)]

    def after(self, seq: int) -> tuple[int, list[tuple[str, dict[str, Any]]]]:
        """What is new since `seq`, oldest first. Of progress and cells only the latest: a missed one is a gap."""
        with self._lock:
            found: list[tuple[int, str, Any]] = [(o.seq, "model", o) for o in self._log if o.seq > seq]
            for kind, item in (("progress", self._progress), ("cells", self._cells)):
                if item and item[0] > seq:
                    found.append((item[0], kind, item[1]))
        found.sort(key=lambda x: x[0])
        return (found[-1][0] if found else seq), [(kind, asdict(item)) for _, kind, item in found]
