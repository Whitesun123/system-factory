"""`python -m systemfactory device status|release`: read the devices and the slot, or clear an uncertain call."""
from __future__ import annotations

import json
import sys
from dataclasses import asdict

from .device import DeviceError, DeviceSlot


def run(action: str, by: str | None, reason: str | None) -> int:
    slot = DeviceSlot()
    try:
        if action == "release":
            cleared = slot.release_by_operator(by or "", reason or "")
            print(json.dumps({"cleared": cleared}, indent=2))
            return 0
        held = slot.held()
        note = slot.note()
        print(json.dumps({"slot": "in use" if held else "uncertain" if note else "free", "call": note,
                          "devices": [asdict(s) for s in slot.sampler()]}, indent=2, default=str))
        return 0
    except DeviceError as e:
        print(e, file=sys.stderr)
        return 1
