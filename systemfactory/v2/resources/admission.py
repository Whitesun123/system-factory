"""Memory floors, checked while holding the device slot and before the call may be sent."""
from __future__ import annotations

from ..config.schema import Resources
from .ports import Sampler


def shortage(limits: Resources, sampler: Sampler, *, loaded: bool) -> str | None:
    """Why the call must not start now, or None. A floor that cannot be checked is not met: an unknown or stale
    reading never counts as enough memory. A model that is already resident needs no further VRAM."""
    vram, ram = None if loaded else limits.min_free_vram_mib, limits.min_available_ram_mib
    if vram is None and ram is None:
        return None
    current = [s for s in sampler() if s.fresh(limits.max_snapshot_age_seconds)]
    for floor, readings, what in ((vram, [s.vram_free_mib for s in current], "free VRAM"),
                                  (ram, [s.ram_available_mib for s in current], "available RAM")):
        if floor is None:
            continue
        known = [r for r in readings if r is not None]
        if not known:
            return f"{what} cannot be read, and the configuration requires {floor} MiB"
        if max(known) < floor:
            return f"{what} is {max(known)} MiB, below the configured floor of {floor} MiB"
    return None
