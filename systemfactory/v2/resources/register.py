"""Which models System Factory loaded, and which change of a model server it began and has not seen the end of (D71).

One file beside the device note, per user and machine like the slot, and written only while holding the slot. The
intent is written before a load or unload is sent, so a crash, a timeout or a cancellation in between leaves a record.
Ownership is bound to one run of the server: after a restart nothing that is loaded there is ours."""
from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from ..files import patiently

Action = Literal["load", "unload"]


class RegisterDamaged(RuntimeError):
    """What was loaded, or begun, cannot be read. Nothing may be assumed."""


@dataclass(frozen=True, slots=True)
class Owned:
    run: str                 # the server run in which we loaded it
    last_used: float
    load_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class Pending:
    action: Action
    model: str
    run: str | None
    since: float


@dataclass(frozen=True, slots=True)
class Server:
    """What is known of one endpoint."""
    owned: Mapping[str, Owned] = field(default_factory=dict)
    pending: Pending | None = None

    def begin(self, action: Action, model: str, run: str | None) -> Server:
        return replace(self, pending=Pending(action, model, run, time.time()))

    def settled(self) -> Server:
        return replace(self, pending=None)

    def with_model(self, model: str, run: str | None, *, load_seconds: float | None = None) -> Server:
        """Loaded by us. A server that does not identify its run gives no proof of ownership to rely on later."""
        if run is None:
            return self.without(model)
        return replace(self, owned={**self.owned, model: Owned(run, time.time(), load_seconds)})

    def used(self, model: str) -> Server:
        mine = self.owned.get(model)
        return self if mine is None else replace(self, owned={**self.owned, model: replace(mine, last_used=time.time())})

    def without(self, model: str) -> Server:
        return replace(self, owned={k: v for k, v in self.owned.items() if k != model})

    def owns(self, model: str, run: str | None) -> bool:
        mine = self.owned.get(model)
        return mine is not None and run is not None and mine.run == run


class Register:
    def __init__(self, directory: Path):
        self.path = directory / "models.json"

    def server(self, endpoint: str) -> Server:
        return self._read().get(endpoint, Server())

    def write(self, endpoint: str, server: Server) -> Server:
        """Durable before it returns: the record must exist before the request it describes. Raises OSError."""
        everything = {**self._read(), endpoint: server}
        kept = {k: asdict(v) for k, v in everything.items() if v.owned or v.pending}
        part = self.path.with_suffix(".part")
        with open(part, "w", encoding="utf-8") as f:
            f.write(json.dumps(kept))
            f.flush()
            os.fsync(f.fileno())
        patiently(lambda: os.replace(part, self.path))
        return server

    def unfinished(self) -> dict[str, Pending]:
        return {k: v.pending for k, v in self._read().items() if v.pending}

    def clear_unfinished(self) -> dict[str, Any] | None:
        """On an operator's word (the slot's `release`). The models concerned are no longer ours: a person dealt with
        them. A damaged file is replaced, which gives up every ownership. Returns what was cleared."""
        try:
            found = self._read()
        except RegisterDamaged:
            patiently(lambda: self.path.unlink(missing_ok=True))
            return {"state": "unreadable"}
        open_ = {k: asdict(v.pending) for k, v in found.items() if v.pending}
        for endpoint, server in found.items():
            if server.pending:
                self.write(endpoint, server.without(server.pending.model).settled())
        return open_ or None

    def _read(self) -> dict[str, Server]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return {k: Server({m: Owned(**o) for m, o in v["owned"].items()},
                              Pending(**v["pending"]) if v["pending"] else None) for k, v in raw.items()}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as e:
            raise RegisterDamaged(f"the model register {self.path.name} cannot be read ({type(e).__name__})") from e
