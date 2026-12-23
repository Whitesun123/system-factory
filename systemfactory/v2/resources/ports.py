"""Values shared by the monitor, the device slot and the residency planner. None always means unknown."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One observation of one accelerator and of the host it sits in."""
    observed_at: datetime
    device_id: str
    vram_total_mib: int | None
    vram_free_mib: int | None
    ram_total_mib: int | None
    ram_available_mib: int | None
    source: str
    utilization_percent: int | None = None

    def fresh(self, max_age_seconds: float, *, now: datetime | None = None) -> bool:
        """A reading from the future is as useless as an old one: the clock moved."""
        age = ((now or datetime.now(timezone.utc)) - self.observed_at).total_seconds()
        return 0 <= age <= max_age_seconds


Sampler = Callable[[], tuple[Snapshot, ...]]
