"""Reads the figures a Basalt server reports about its running work. Pure functions: nothing here sends a request.

Written from the documentation and server source of Basalt 0.10.0 and confirmed against a live server on 2026-12-23
(docs/v2/FIRST_REAL_SESSION.md). Every field is picked by name, because the same replies can also carry
prompt or answer text (`/status`, `/api/logs` and the request lists), which must never enter telemetry.

What the server offers: load progress (`/health`), per-slot prompt and generation counters (`/slots`), and for a model
with experts the lookups of evenly sampled (layer, expert) pairs (`/metrics`, `experts_map`). It offers no per-layer
timing and no neuron activations; those would need changes in the engine (docs/v2/MODEL_TELEMETRY.md)."""
from __future__ import annotations

import math
from typing import Any, get_args

from ..resources.model_activity import MAX_CELLS, CellKind, Cells, Progress, Stage

SLOT_STAGES: dict[str, Stage] = {"prefill": "reading", "decoding": "generating", "preempted": "queued", "idle": "idle"}


def load_percent(health: Any) -> float | None:
    """The share of weights already placed, only while the server says that it is loading."""
    if not isinstance(health, dict) or health.get("loading") is not True:
        return None
    value = _number(health.get("percent"))
    return value if value is not None and value <= 100 else None


def slot_progress(slots: Any, *, provider: str, model: str, at: float) -> Progress | None:
    """The busiest slot of `/slots`. System Factory sends one request at a time, so there is one that matters."""
    rows = [s for s in slots if isinstance(s, dict) and isinstance(s.get("state"), str) and s["state"] in SLOT_STAGES] \
        if isinstance(slots, list) else []
    if not rows:
        return None
    order = ("decoding", "prefill", "preempted", "idle")
    s = min(rows, key=lambda r: order.index(r["state"]))
    return Progress(at=at, provider=provider, model=model, stage=SLOT_STAGES[s["state"]], source="Basalt /slots",
                    prompt_tokens=_count(s.get("prompt_tokens")), prompt_done=_count(s.get("prefill_done")),
                    generated=_count(s.get("generated")), tokens_per_second=_number(s.get("tok_s")),
                    context_used=_count(s.get("ctx_used")), context_limit=_count(s.get("n_ctx")))


def expert_cells(metrics: Any, *, provider: str, model: str, at: float) -> Cells | None:
    """The sampled expert lookups of `/metrics`. A dense model reports where its weights are and no activity."""
    found = metrics.get("experts_map") if isinstance(metrics, dict) else None
    if not isinstance(found, dict) or not any(found.get("kind") == k for k in get_args(CellKind)):
        return None
    recent, tier = found.get("recent"), found.get("tier")
    if not isinstance(recent, list) or not 0 < len(recent) <= MAX_CELLS:
        return None
    activity = [_number(v) for v in recent]
    if any(v is None for v in activity):
        return None
    homes = [_count(t) for t in tier] if isinstance(tier, list) and len(tier) == len(recent) else []
    return Cells(at=at, provider=provider, model=model, kind=found["kind"], source="Basalt /metrics experts_map",
                 activity=tuple(v for v in activity if v is not None), placement=tuple(h for h in homes if h is not None) if None not in homes else (),
                 total=_count(found.get("total")))


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) \
        and value >= 0 else None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
