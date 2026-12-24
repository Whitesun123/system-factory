"""Reading, checking and saving the model configuration. See `config.edit` for what a page may change."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException

from ..config.edit import EDITABLE_LIMITS, ConfigEdit, ConfigStore, EditConflict, EditFailed, changes, known_targets, target_id
from ..config.load import digest
from ...ledger import Ledger
from . import cloud

Guard = Callable[..., Any]


def view(store: ConfigStore, ledger: Ledger) -> dict[str, Any]:
    c = store.current
    if c is None:
        return {"editable": False, "reason": store.not_editable, "config": None}
    return {"editable": store.not_editable is None, "reason": store.not_editable, "config": {
        "sha256": digest(c), "profile": c.profile,
        "limits": {k: getattr(c.limits, k) for k in EDITABLE_LIMITS},
        "targets": [{"id": k, "provider": t.provider_id, "model": t.model_id, "variant": t.variant,
                     "quantization": t.quantization, "context_limit": t.context_limit,
                     "max_output_tokens": t.max_output_tokens,
                     "price": t.price.model_dump() if t.price else None} for k, t in known_targets(c).items()],
        "roles": [{"role": a.role, "primary": target_id(a.primary),
                   "shortlist": [target_id(t) for t in a.shortlist],
                   "fallbacks": [{"target": target_id(x.target), "reasons": list(x.reasons)} for x in a.alternatives]}
                  for a in c.assignments],
        "cloud": cloud.view(c, ledger)}}


def install(api: APIRouter, store: ConfigStore, guard: Guard, ledger: Ledger) -> None:
    cloud.install(api, store, guard)

    def conflicts(fn: Callable[..., Any], *args: Any) -> Any:
        try:
            return fn(*args)
        except EditConflict as e:
            raise HTTPException(409, str(e)) from e
        except EditFailed as e:
            raise HTTPException(503, str(e)) from e

    @api.get("/configuration")
    def read() -> dict[str, Any]:
        return view(store, ledger)

    @api.post("/configuration/check")
    def check(edit: ConfigEdit) -> dict[str, Any]:
        """What an edit would change. Writes nothing and contacts no provider."""
        before, after = guard(conflicts, store.check, edit)
        return {"changes": changes(before, after)}

    @api.put("/configuration")
    def save(edit: ConfigEdit) -> dict[str, Any]:
        guard(conflicts, store.save, edit)
        return view(store, ledger)
