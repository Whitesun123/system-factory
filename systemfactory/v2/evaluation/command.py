"""`python -m systemfactory evaluate ...`"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from ...config import Settings
from ...execution import IsolationUnavailable
from ..activation import activate
from ..config.load import ConfigError, load
from . import history, render
from .report import compare, summarize
from .runs import RunError, ids, read
from .suite import SUITES, SuiteError
from .suite import load as load_suite


def add_parser(sub: Any) -> None:
    sp = sub.add_parser("evaluate", help="run, rescore, show or compare evaluations (nothing asks a model without --real)")
    actions = sp.add_subparsers(dest="action", required=True)
    run = actions.add_parser("run", help="review the cases of a suite, or run its tasks as whole workflows, in the sandbox")
    run.add_argument("--suite", choices=SUITES, default="held-out")
    run.add_argument("--config", type=Path, metavar="FILE", help="v2 configuration whose models are asked (default: the "
                                                                 "simulated reviewers)")
    run.add_argument("--real", action="store_true", help="allow the inference that --config leads to")
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--cases", help="comma-separated case names (default: all)")
    run.add_argument("--budget-minutes", type=float, help="reviews: start no further model call after this time")
    run.add_argument("--label", default="")
    again = actions.add_parser("rescore", help="score recorded answers with the present code; no model is asked")
    again.add_argument("source", help="a run id, or v1 for the published evaluation")
    again.add_argument("--cases")
    actions.add_parser("list", help="list the runs in the data directory")
    show = actions.add_parser("report", help="show one run")
    show.add_argument("run")
    both = actions.add_parser("compare", help="compare two runs on the trials that both completed")
    both.add_argument("before")
    both.add_argument("after")
    both.add_argument("--subject", help="a reviewer (default: the decision of all reviewers together)")
    actions.add_parser("verify", help="check the frozen cases and the historical files")


def run(args: argparse.Namespace, settings: Settings) -> int:
    try:
        return _ACTIONS[args.action](args, settings.data_dir)
    except (SuiteError, RunError, ConfigError, IsolationUnavailable, ValueError) as e:
        print(f"nothing was done: {e}" if args.action in ("run", "rescore") else str(e), file=sys.stderr)
        return 2


def _names(text: str | None) -> list[str] | None:
    return [n.strip() for n in text.split(",") if n.strip()] if text else None


def _say(text: str) -> None:
    print(text, flush=True)


def _run(args: argparse.Namespace, data: Path) -> int:
    from .reviews import run_reviews
    from .tasks import run_tasks
    if args.repeat < 1:
        raise ValueError("--repeat needs a number from 1")
    config = load(args.config) if args.config else None
    if config is not None:
        import os
        activate(config, os.environ)
    common: dict[str, Any] = {"config": config, "real": args.real, "cases": _names(args.cases), "repetitions": args.repeat,
                              "label": args.label, "say": _say}
    suite = load_suite(args.suite)
    if args.suite == "tasks":
        if args.budget_minutes is not None:
            raise ValueError("workflows are limited by the configuration, not by --budget-minutes")
        done = run_tasks(data, suite, **common)
    else:
        done = run_reviews(data, suite, budget_minutes=args.budget_minutes, **common)
    stored = read(data, done.id)
    _say("\n" + render.summary(summarize(stored)))
    return 0 if any(r["status"] == "completed" for r in stored.results) else 1


def _rescore(args: argparse.Namespace, data: Path) -> int:
    from .rescore import rescore
    done, changed = rescore(data, args.source, cases=_names(args.cases), say=_say)
    _say("\n" + render.summary(summarize(read(data, done.id))))
    return 1 if changed else 0


def _list(args: argparse.Namespace, data: Path) -> int:
    for ident in ids(data):
        try:
            m = read(data, ident, verify=False).manifest
        except RunError as e:
            _say(f"{ident}  {e}")
            continue
        _say(f"{ident}  {m['kind']:<8} {m['execution']:<11} {m['suite']['name']:<9} {m['label']}")
    return 0


def _report(args: argparse.Namespace, data: Path) -> int:
    _say(render.summary(summarize(read(data, args.run))))
    return 0


def _compare(args: argparse.Namespace, data: Path) -> int:
    _say(render.comparison(compare(read(data, args.before), read(data, args.after), args.subject)))
    return 0


def _verify(args: argparse.Namespace, data: Path) -> int:
    for name in SUITES:
        suite = load_suite(name)
        _say(f"suite {name} {suite.version}: {len(suite.cases)} cases as frozen, {suite.sha256[:16]}")
    found = history.verify()
    problems = [f"{k}: {name}" for k in ("missing", "added", "changed") for name in found[k]]  # type: ignore[union-attr]
    _say(f"history: {found['files']} files, " + ("all as published" if not problems else "; ".join(problems)))
    return 1 if problems else 0


_ACTIONS = {"run": _run, "rescore": _rescore, "list": _list, "report": _report, "compare": _compare, "verify": _verify}
