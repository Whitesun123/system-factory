"""Small file helpers shared by the records kept beside the device lock."""
from __future__ import annotations

import time
from collections.abc import Callable


def patiently(change: Callable[[], None]) -> None:
    """Windows refuses to replace or delete a file while another process reads it, which takes an instant."""
    for _ in range(10):
        try:
            return change()
        except PermissionError:
            time.sleep(0.02)
    change()
