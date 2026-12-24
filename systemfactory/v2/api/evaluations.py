"""The evaluation runs of this data directory, for reading only. Runs are started on the command line."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from ...evidence import Sanitizer
from ..evaluation.report import compare, summarize
from ..evaluation.runs import RunError, ids, read

SHOWN = 100


def install(api: APIRouter, data_dir: Path) -> None:
    clean = Sanitizer(data_dir)

    @api.get("/evaluations")
    def runs() -> list[dict[str, Any]]:
        """The newest runs. One that cannot be read is listed with the reason, not left out."""
        out: list[dict[str, Any]] = []
        for ident in ids(data_dir)[:SHOWN]:
            try:
                run = read(data_dir, ident, verify=False)
            except RunError as e:
                out.append({"run_id": ident, "problems": [str(e)], "readable": False})
                continue
            m = run.manifest
            out.append({"run_id": ident, "readable": True, "problems": run.problems, "suite": m["suite"]["name"],
                        "cases": len(m["suite"]["cases"]), "subjects": m["subjects"],
                        **{k: m[k] for k in ("kind", "label", "execution", "created_at", "repetitions")}})
        return clean(out)

    @api.get("/evaluations/compare")
    def both(before: str, after: str, subject: str | None = None) -> dict[str, Any]:
        try:
            return clean(compare(read(data_dir, before), read(data_dir, after), subject))
        except RunError as e:
            raise HTTPException(422, str(e)) from e

    @api.get("/evaluations/{run_id}")
    def one(run_id: str) -> dict[str, Any]:
        try:
            return clean(summarize(read(data_dir, run_id)))
        except RunError as e:
            raise HTTPException(404, str(e)) from e
