"""Which models may stay loaded together (D19). A pure decision: it loads and unloads nothing. `lifecycle`
acts on it, with the operator's permission and only on models that System Factory loaded."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ..contracts import MeasuredFootprint


@dataclass(frozen=True, slots=True)
class Resident:
    key: str
    footprint: MeasuredFootprint | None
    last_used: float
    ours: bool  # loaded by System Factory; anything else is never unloaded


@dataclass(frozen=True, slots=True)
class ResidencyPlan:
    fits: bool
    unload: tuple[str, ...]  # least recently used first; empty when it does not fit anyway
    reason: str


def plan(key: str, footprint: MeasuredFootprint | None, resident: Iterable[Resident], *, budget_mib: int,
         headroom_mib: int = 0) -> ResidencyPlan:
    """Make room for one model within `budget_mib` minus `headroom_mib`. Unknown memory never fits."""
    loaded = list(resident)
    if any(r.key == key for r in loaded):
        return ResidencyPlan(True, (), "already resident")
    need = footprint.total_mib if footprint else None
    if need is None:
        return ResidencyPlan(False, (), "the footprint of this model has not been measured")
    kept = {r.key: r.footprint.total_mib if r.footprint else None for r in loaded}
    if any(kept[r.key] is None for r in loaded if not r.ours):
        return ResidencyPlan(False, (), "a model that another program loaded has an unknown footprint")
    room = budget_mib - headroom_mib
    unload: list[str] = []
    candidates = sorted((r for r in loaded if r.ours), key=lambda r: r.last_used)
    while any(v is None for v in kept.values()) or need + sum(v or 0 for v in kept.values()) > room:
        if not candidates:
            return ResidencyPlan(False, (), f"needs {need} MiB; models that may not be unloaded leave too little of "
                                            f"{room} MiB")
        oldest = candidates.pop(0)
        del kept[oldest.key]
        unload.append(oldest.key)
    return ResidencyPlan(True, tuple(unload), "fits after unloading" if unload else "fits beside the resident models")


def alone(need_mib: int, resident: Iterable[Resident], *, total_mib: int | None) -> ResidencyPlan:
    """Room for one model on a server that keeps only one: every other model there goes, or nothing happens."""
    others = list(resident)
    if total_mib is None:
        return ResidencyPlan(False, (), "the size of the GPU's memory cannot be read")
    if need_mib > total_mib:
        return ResidencyPlan(False, (), f"needs {need_mib} MiB and the GPU has {total_mib} MiB")
    foreign = [r.key for r in others if not r.ours]
    if foreign:
        return ResidencyPlan(False, (), f"{', '.join(foreign)} is loaded there and was not loaded by System Factory; "
                                        "unload it in the server first")
    return ResidencyPlan(True, tuple(r.key for r in sorted(others, key=lambda r: r.last_used)),
                         "fits after unloading" if others else "nothing else is loaded")
