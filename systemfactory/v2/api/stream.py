"""Server-sent events: durable workflow events in order, change notices, and hardware readings.

`workflow` messages carry the durable event id, so a client resumes after its last one and ignores what it has seen.
`model`, `progress` and `cells` messages carry what this process observed of its models (`ModelActivity`); `models`
is the full history of the first kind, sent at every connection. `run` messages only say that something about a workflow changed; the client reads the run again. `telemetry` has no
id: a missed reading is a gap, never resent. The stream reads; it cannot change anything."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from ...evidence import Sanitizer
from ...orchestrator import Orchestrator
from ..resources.device import DeviceSlot
from ..resources.model_activity import ModelActivity
from ..resources.telemetry import Telemetry
from .runs import event_view

POLL_SECONDS = 0.4
RETRY_MS = 1500
BATCH = 200
REVISION = """SELECT w.id, w.state, w.current_step, w.cancel_requested, w.decision_version,
 (SELECT MAX(id) FROM events x WHERE x.workflow_id = w.id), (SELECT MAX(id) FROM llm_calls x WHERE x.workflow_id = w.id),
 (SELECT MAX(id) FROM tool_calls x WHERE x.workflow_id = w.id), (SELECT MAX(id) FROM test_runs x WHERE x.workflow_id = w.id),
 (SELECT MAX(id) FROM reviews x WHERE x.workflow_id = w.id),
 (SELECT COUNT(*) FROM ledger x WHERE x.workflow_id = w.id AND x.status = 'reserved'),
 (SELECT COUNT(*) FROM ledger x WHERE x.workflow_id = w.id AND x.status = 'dispatched')
 FROM workflows w WHERE w.state IN ('queued', 'running') OR w.updated_at > ?"""


def sse(kind: str, data: Any, ident: int | None = None) -> str:
    head = f"id: {ident}\n" if ident is not None else ""
    return f"{head}event: {kind}\ndata: {json.dumps(data, separators=(',', ':'), allow_nan=False)}\n\n"


class Feed:
    def __init__(self, orch: Orchestrator, telemetry: Telemetry, models: ModelActivity | None = None):
        self.orch, self.telemetry, self.models = orch, telemetry, models or ModelActivity()
        self.clean = Sanitizer(orch.settings.data_dir)

    def newest(self) -> int:
        with self.orch.store._conn() as c:
            return c.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]

    def events_after(self, cursor: int) -> list[dict[str, Any]]:
        with self.orch.store._conn() as c:
            rows = c.execute("SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (cursor, BATCH)).fetchall()
        return [self.clean(event_view({**dict(r), "data": json.loads(r["data"] or "{}")})) for r in rows]

    def revisions(self) -> dict[int, tuple]:
        with self.orch.store._conn() as c:
            return {r[0]: tuple(r)[1:] for r in c.execute(REVISION, (time.time() - 60,))}

    def hardware(self) -> dict[str, Any]:
        return {**self.telemetry.current().as_dict(), "slot": slot(), "waiting": self.waiting()}

    def waiting(self) -> int:
        """Reserved but not sent: being prepared, or waiting for the generation slot."""
        with self.orch.store._conn() as c:
            return c.execute("SELECT COUNT(*) FROM ledger WHERE status = 'reserved'").fetchone()[0]

    async def follow(self, after: int | None, gone: Callable[[], Awaitable[bool]],
                     closing: asyncio.Event) -> AsyncIterator[str]:
        newest = await asyncio.to_thread(self.newest)
        reset = after is not None and after > newest  # another or a restored database: what the client holds is not ours
        cursor = newest if after is None or reset else after
        yield f"retry: {RETRY_MS}\n\n" + sse("hello", {"cursor": cursor, "reset": reset, "at": time.time()})
        seen_models = self.models.newest()  # before the history: a change in between is sent twice, never lost
        yield sse("models", {"history": self.clean(self.models.history())})
        known = await asyncio.to_thread(self.revisions)
        next_reading = 0.0
        while not closing.is_set() and not await gone():
            batch = await asyncio.to_thread(self.events_after, cursor)
            for e in batch:
                cursor = e["id"]
                yield sse("workflow", e, cursor)
            seen = await asyncio.to_thread(self.revisions)
            for wf_id in [i for i, r in seen.items() if known.get(i) != r]:
                yield sse("run", {"id": wf_id, "state": seen[wf_id][0]})
            known = {**known, **seen}
            seen_models, news = self.models.after(seen_models)
            for kind, item in news:
                yield sse(kind, self.clean(item) if kind == "model" else item)  # a server's words can name a path
            if time.monotonic() >= next_reading:
                yield sse("telemetry", await asyncio.to_thread(self.hardware))
                next_reading = time.monotonic() + self.telemetry.interval
            if len(batch) < BATCH:
                try:
                    await asyncio.wait_for(closing.wait(), POLL_SECONDS)
                except TimeoutError:
                    pass


def slot() -> dict[str, Any]:
    """The note on this machine's generation slot, as left by whichever process wrote it."""
    device = DeviceSlot()
    note = device.note()
    if note is None:
        return {"state": "free", "model": None, "since": None}
    if note.get("state") == "generating" and not device.held():
        note = device.note() or {"state": "free"}  # it may just have finished
        if note.get("state") == "generating":
            note = {**note, "state": "uncertain"}  # its process is gone: nobody knows whether the server still works
    return {"state": note.get("state") or "unreadable", "model": note.get("model"), "since": note.get("since")}
