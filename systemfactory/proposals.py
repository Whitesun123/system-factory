"""What a planner and a tester may propose, and the rules that decide whether a proposal counts.

A model proposes; this module checks. A plan may only name tracked source files and known requirements. A test proposal
is a list of single calls with literal arguments, each bound to a requirement that supports it; nothing else can be
expressed, so no proposal can carry code of its own. Proposals are data: they write no file and start no program. The
roles without a model use the deterministic planner and the issue's own example."""
from __future__ import annotations

import ast
import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Any, Generic, TypeVar

from . import loop
from .context import BlockedError, StepContext, TransientError
from .inference import parse_reply, stored_config, target_session
from .ledger import BudgetRefused
from .llm import NEEDS_HUMAN, NO_REPLY, InvalidModelOutput, ProviderError
from .requirements_index import Requirement
from .reviewers import function_inventory, validate_check
from .v2.agents.ports import Check, Plan
from .v2.config.load import ConfigError
from .v2.routing.context import ContextOverflow

MAX_TARGETS = 3
MAX_CHECKS = 12
MAX_RISKS = 5
MAX_TEXT = 300
MIN_RULE = 12  # characters of a quoted rule
MAX_TURNS = 3  # one proposal and two corrections
T = TypeVar("T")

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "targets": {"type": "array", "items": {"type": "string"}},
        "criteria": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}}},
    "required": ["reason", "targets", "criteria", "risks"]}
CHECKS_SCHEMA = {
    "type": "object",
    "properties": {"checks": {"type": "array", "items": {
        "type": "object",
        "properties": {"requirement": {"type": "string"}, "rule": {"type": "string"}, "function": {"type": "string"},
                       "call": {"type": "string"}, "expected": {"type": "string"}},
        "required": ["requirement", "rule", "function", "call", "expected"]}}},
    "required": ["checks"]}

PLANNER = f"""You are the planner of an automated bug-fix pipeline for a Python repository.
Name the source files that a developer must change to fix the reported problem, and nothing else. Reply with one JSON
object: reason (one sentence), targets (at most {MAX_TARGETS} paths from the list of source files, the fewest that can
fix the cause), criteria (references of the requirements your plan serves, such as "C2" or "E1") and risks (short
sentences). You cannot run anything, and only the files you name may be changed later."""
TESTER = f"""You are the tester of an automated bug-fix pipeline for a Python repository.
Propose at most {MAX_CHECKS} checks that a correct fix must satisfy. Each check has: requirement (one reference from the
list), rule (the sentence of that requirement which decides the result, copied word for word), function, call (one call
of that function with literal arguments) and expected (the exact Python repr of the result the rule demands). Cover the
value at, just below and just above every boundary. Derive every result from the rule, never from the code: the code
is known to be wrong somewhere. Do not repeat the issue's own example. Reply with one JSON object."""


@dataclass(frozen=True)
class Verdict(Generic[T]):
    accepted: T | None
    problems: tuple[str, ...]


@dataclass(frozen=True)
class CheckProposal:
    """An accepted check with the doctest that runs it. The doctest is generated here, never taken from a model."""
    check: Check
    rule: str
    probe: str
    file: str

    def to_record(self) -> dict[str, Any]:
        return {**asdict(self.check), "rule": self.rule, "probe": self.probe, "file": self.file}


def is_source(path: str) -> bool:
    """Whether a tracked file is code that a plan may change: Python, and neither a test nor packaging."""
    p = PurePosixPath(path)
    return (p.suffix == ".py" and "tests" not in p.parts and p.name not in ("conftest.py", "setup.py")
            and not p.name.startswith("test_") and not p.name.endswith("_test.py"))


def check_plan(data: Mapping[str, Any], sources: Sequence[str], requirements: Sequence[Requirement]) -> Verdict[Plan]:
    problems = []
    targets, criteria = _texts(data.get("targets")), _texts(data.get("criteria"))
    risks = _texts(data.get("risks")) or ()
    if not targets:
        problems.append("targets must be a non-empty list of paths")
    elif len(targets) > MAX_TARGETS:
        problems.append(f"{len(targets)} targets; at most {MAX_TARGETS} are allowed")
    if len(set(targets or ())) != len(targets or ()):
        problems.append("a target is named twice")
    allowed = {f for f in sources if is_source(f)}
    problems += [f"target {t[:MAX_TEXT]!r} is not a source file of this repository" for t in targets or () if t not in allowed]
    known = {ref for ref, _ in requirements}
    if not criteria:
        problems.append("criteria must name at least one requirement")
    problems += [f"unknown requirement {c[:MAX_TEXT]!r}" for c in criteria or () if c not in known]
    if problems or not targets or not criteria:
        return Verdict(None, tuple(problems))
    return Verdict(Plan(targets, tuple(dict.fromkeys(criteria)), tuple(r[:MAX_TEXT] for r in risks[:MAX_RISKS])), ())


def check_checks(data: Mapping[str, Any], files: Mapping[str, str], requirements: Sequence[Requirement],
                 examples: Sequence[Mapping[str, str]] = ()) -> Verdict[tuple[CheckProposal, ...]]:
    """Accept each check on its own merits. Problems name the refused ones. A check may not contradict an example of the
    issue, and two checks that contradict each other are both refused: nothing here can tell which is right."""
    raw = data.get("checks")
    if not isinstance(raw, list) or not raw:
        return Verdict(None, ("checks must be a non-empty list",))
    problems = [f"{len(raw)} checks; only the first {MAX_CHECKS} are considered"] if len(raw) > MAX_CHECKS else []
    inventory = function_inventory(dict(files))
    accepted: dict[str, CheckProposal] = {}
    for n, item in enumerate(raw[:MAX_CHECKS], 1):
        found, problem = _check(item, inventory, requirements)
        if found is None:
            problems.append(f"check {n}: {problem}")
        elif any(_contradicts(found.check, e) for e in examples):
            problems.append(f"check {n}: contradicts the issue's example for {found.check.call}")
        elif found.probe in accepted:
            problems.append(f"check {n}: repeats an earlier check")
        else:
            accepted[found.probe] = found
    expectations: dict[tuple[str, str], set[str]] = {}
    for c in accepted.values():
        expectations.setdefault((c.file, c.check.call), set()).add(c.probe)
    disputed = {p for probes in expectations.values() if len(probes) > 1 for p in probes}
    problems += [f"{accepted[p].check.call} is given two different results" for p in sorted(disputed)]
    kept = tuple(c for p, c in accepted.items() if p not in disputed)
    return Verdict(kept or None, tuple(problems))


def _contradicts(check: Check, example: Mapping[str, str]) -> bool:
    return _meaning(check.call) == _meaning(example["call"]) and _meaning(check.expected) != _meaning(example["expected"])


def _meaning(code: str) -> str:
    """Python text without its spelling: quotes and spacing outside of strings make no difference."""
    try:
        return ast.dump(ast.parse(code.strip(), mode="eval"))
    except loop.NOT_A_LITERAL:
        return " ".join(code.split())


def _states(text: str, rule: str) -> bool:
    """Whether the requirement contains the rule word for word. Line breaks, case and markup do not matter."""
    quoted, source = (" ".join(re.sub(r"[`*_>#]", "", s).lower().split()) for s in (rule, text))
    return len(quoted) >= MIN_RULE and quoted.rstrip(".!") in source


def _check(item: Any, inventory: list[dict], requirements: Sequence[Requirement]) -> tuple[CheckProposal | None, str]:
    if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("requirement", "rule", "function",
                                                                                  "call", "expected")):
        return None, "needs requirement, rule, function, call and expected as text"
    ref = item["requirement"].strip()
    texts = [text for known, text in requirements if known == ref]
    if not texts:
        return None, f"unknown requirement {ref[:MAX_TEXT]!r}"
    if not any(_states(text, item["rule"]) for text in texts):
        return None, f"the rule is not copied word for word from requirement {ref}"
    probe, problem = validate_check(item, inventory)
    if probe is None:
        return None, problem or "not a valid check"
    module, name = probe.splitlines()[0].removeprefix(">>> from ").split(" import ")
    file = next(f["file"] for f in inventory if f["module"] == module and f["function"] == name)
    call = probe.splitlines()[1].removeprefix(">>> ").removesuffix("  # doctest: +IGNORE_EXCEPTION_DETAIL")
    return CheckProposal(Check(name, call, item["expected"].strip()[:MAX_TEXT], ref), item["rule"].strip()[:MAX_TEXT],
                         probe, file), ""


def _texts(value: Any) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        return None
    return tuple(v.strip() for v in value)


# ------------------------------------------------------------------ asking a model
def assigned(ctx: StepContext, role: str) -> bool:
    """Whether the workflow's own configuration gives this role a model. A workflow admitted before M5 recorded such a
    role as inactive, and stays that way."""
    if f"inactive:{role}-model" in ((ctx.wf["options"].get("policy") or {}).get("labels") or ()):
        return False
    try:
        config = stored_config(ctx.wf["options"])
    except ConfigError as e:
        raise BlockedError(f"the workflow's stored configuration cannot be used: {e}") from e
    return config is not None and config.mode == "real" and any(a.role == role for a in config.assignments)


def ask(ctx: StepContext, role: str, system: str, brief: str, schema: dict,
        check: Callable[[Mapping[str, Any]], Verdict[T]], *, partial: bool = False) -> tuple[T, dict[str, Any]]:
    """Ask the role's model until a proposal is accepted. A refused proposal goes back with the reasons. The same refused
    proposal again, or none accepted within MAX_TURNS, is handed to a person: it is never replaced by a deterministic
    result. With `partial`, the accepted part of a proposal counts and the refused part is recorded."""
    config = stored_config(ctx.wf["options"])
    if config is None:
        raise BlockedError(f"no model is configured for the {role}")
    recorder = ctx.recorder(None, role)
    try:
        session = target_session(config, role, recorder)
    except ConfigError as e:
        raise BlockedError(f"the {role} cannot run: {e}") from e
    messages = [{"role": "system", "content": system}, {"role": "user", "content": brief}]
    refused: set[str] = set()
    problems: tuple[str, ...] = ()
    for turn in range(1, MAX_TURNS + 1):
        ctx.check_stop()
        started = time.time()
        try:
            reply, call = session.ask(messages, schema=schema, purpose=f"{role} proposal {turn}", seed=7 + ctx.attempt)
        except (*NEEDS_HUMAN, ContextOverflow, BudgetRefused) as e:
            raise BlockedError(f"the {role} cannot run: {e}") from e
        except ProviderError as e:
            raise TransientError(f"{role} model call failed: {e}") from e
        try:
            verdict = check(parse_reply(reply))
        except InvalidModelOutput as e:
            recorder.malformed(call, str(e))
            verdict = Verdict(None, (f"not a usable JSON object: {e}",))
        problems = verdict.problems
        ok = verdict.accepted is not None and (partial or not problems)
        signature = digest(reply.content)
        ctx.store.add_tool_call(ctx.wf_id, None, ctx.step, role, "propose", {"signature": signature}, ok,
                                "; ".join(problems) or "accepted", round(time.time() - started, 3), call["id"])
        if ok and verdict.accepted is not None:
            return verdict.accepted, {"provider": session.provider, "model": session.model, "turns": turn,
                                      "llm_call_id": call["id"], "refused": list(problems)}
        if signature in refused:
            raise BlockedError(f"Escalated: the {role} repeated a refused proposal ({problems[0]}).")
        refused.add(signature)
        messages += [{"role": "assistant", "content": reply.content or NO_REPLY},
                     {"role": "user", "content": "Refused:\n- " + "\n- ".join(problems) + "\nSend a corrected proposal."}]
    raise BlockedError(f"Escalated: the {role} made no acceptable proposal in {MAX_TURNS} attempts; the last was refused "
                       f"because: {'; '.join(problems)}")


def digest(content: Any) -> str:
    text = content if isinstance(content, str) else json.dumps(content, sort_keys=True, default=str)
    return hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()[:16]


def render_requirements(requirements: Sequence[Requirement]) -> str:
    return "\n".join(f"[{ref}] {' '.join(text.split())}" for ref, text in requirements)
