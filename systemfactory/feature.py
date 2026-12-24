"""Feature work (M8.2): what stands in for a bug's reproduction.

The person who starts a feature owns its acceptance. They write the examples in the description, which every agent
sees, and held-back checks, which no agent sees. Before any coding the examples must fail on the unchanged code
because the behaviour is missing, and at least one held-back check must fail too. The quality gate runs the held-back
checks through the oracle: a trusted process compares plain values that a separate candidate process returned."""
from __future__ import annotations

import ast
import doctest
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import reproduction
from .execution import ExecutionBackend
from .oracle import run_oracle
from .sandbox import CommandResult

MAX_CHECKS = 12
MAX_CHARS = 8000
# raised by the example's own line when a method or a parameter does not exist yet
ABSENCE = {"AttributeError": re.compile(r"AttributeError: .*has no attribute "),
           "TypeError": re.compile(r"TypeError: .*(unexpected keyword argument|positional arguments? but|takes no arguments)")}
CHECK_SECONDS = 20.0
# like the examples, which compare the printed form: 10 is not 10.0 and True is not 1
SAME = """def _same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return a == b
"""

ACCEPTANCE_CRITERIA = (
    "The acceptance examples fail on the base commit because the behaviour does not exist yet",
    "The same examples pass after the change",
    "The checks that were held back from every agent pass",
    "The full existing test suite still passes",
    "Only the source files named in the plan are modified; tests are not modified by the coding agent",
    "No security findings of high severity in the diff",
    "A human approves the change before it is merged (System Factory never merges)",
)
PLAN_STEPS = (
    "Run the existing test suite on the base commit",
    "Turn the acceptance examples into a test; confirm that it fails because the behaviour is missing; commit it",
    "Run the held-back checks on the base commit; at least one must fail",
    "Implement the feature in the named files",
    "Run the acceptance test and the full suite, scan the change, two independent reviews",
    "Run the held-back checks at the quality gate",
    "Stop and wait for human approval (no merge, no deploy)",
)
CODER_NOTE = """

This task adds NEW behaviour; it does not repair a defect. The acceptance test fails because the behaviour does not
exist yet. Implement what the issue describes in general, not only the values in its examples: further checks that you
are not shown decide whether the feature is accepted. Keep all existing behaviour unchanged."""
REVIEWER_NOTE = """

This change adds a new feature; it does not repair a defect. Judge whether it does everything the issue describes, for
all inputs and not only for the values in the examples, and whether existing behaviour is unchanged."""


class InvalidChecks(ValueError):
    """The held-back checks cannot be used as written. The message is for the person who wrote them."""


@dataclass(frozen=True, slots=True)
class HeldBack:
    imports: str   # import lines the call needs
    call: str      # one call of an imported function
    expected: str  # Python literal

    def oracle(self) -> str:
        return (f"{SAME}{self.imports}\n_actual = {self.call}\n_expected = {self.expected}\n"
                "assert _same(_actual, _expected), f'returned {_actual!r}, expected {_expected!r}'\n")

    def to_record(self) -> dict[str, str]:
        return asdict(self)


def parse(text: str) -> tuple[HeldBack, ...]:
    """Doctest lines: `from module import function`, then calls with their results. Plain values only, because the
    trusted process must be able to compare the result without running the candidate's code."""
    plain = "\n".join(line for line in text.splitlines() if not line.strip().startswith("```"))
    if len(plain) > MAX_CHARS:
        raise InvalidChecks(f"the held-back checks are longer than {MAX_CHARS} characters")
    try:
        examples = doctest.DocTestParser().get_examples(plain)
    except ValueError as e:
        raise InvalidChecks(f"the held-back checks are not valid `>>>` examples: {e}") from e
    imports: list[str] = []
    names: set[str] = set()
    checks: list[HeldBack] = []
    for example in examples:
        source = example.source.strip()
        node = _statement(source)
        if isinstance(node, ast.ImportFrom) and not node.level and all(a.name != "*" for a in node.names):
            imports.append(source)
            names |= {a.asname or a.name for a in node.names}
            continue
        checks.append(HeldBack("\n".join(imports), _call(source, node, names), _literal(source, example.want)))
    if not checks:
        raise InvalidChecks("write at least one held-back check: an import line, a call after `>>>` and its result below")
    if len(checks) > MAX_CHECKS:
        raise InvalidChecks(f"at most {MAX_CHECKS} held-back checks are possible")
    return tuple(checks)


def unknown_imports(checks: Iterable[HeldBack], example: str) -> list[str]:
    """What held-back checks import and the acceptance examples do not. A misspelt name would never pass."""
    shown = {name for e in doctest.DocTestParser().get_examples(example) for name in _imported(e.source)}
    return sorted({name for c in checks for line in c.imports.splitlines() for name in _imported(line)} - shown)


def _imported(source: str) -> list[str]:
    try:
        nodes = ast.parse(source).body
    except SyntaxError:
        return []
    return [f"{n.module}.{a.name}" for n in nodes if isinstance(n, ast.ImportFrom) for a in n.names]


def _statement(source: str) -> ast.stmt | None:
    try:
        body = ast.parse(source).body
    except SyntaxError as e:
        raise InvalidChecks(f"`{source}` is not valid Python") from e
    return body[0] if len(body) == 1 else None


def _call(source: str, node: ast.stmt | None, names: set[str]) -> str:
    call = node.value if isinstance(node, ast.Expr) else None
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in names):
        raise InvalidChecks(f"`{source}`: a held-back check is one call of a function imported above it with "
                            "`from module import function`")
    try:
        for value in (*call.args, *(k.value for k in call.keywords)):
            ast.literal_eval(value)
    except ValueError as e:
        raise InvalidChecks(f"`{source}`: use plain values such as numbers, texts and lists as arguments") from e
    return ast.unparse(call)


def _literal(source: str, want: str) -> str:
    try:
        return repr(ast.literal_eval(want.strip()))
    except (ValueError, SyntaxError) as e:
        raise InvalidChecks(f"`{source}`: write the expected result below it as a plain value, for example 'text' or 9.5"
                            ) from e


def from_records(records: Iterable[Mapping[str, str]]) -> tuple[HeldBack, ...]:
    return tuple(HeldBack(r["imports"], r["call"], r["expected"]) for r in records)


def run(checks: Iterable[HeldBack], worktree: Path, backend: ExecutionBackend, *, require_container: bool,
        check_stop: Callable[[], None]) -> list[dict[str, Any]]:
    """`passed` is None when a check could not be decided: that is never a pass. After a timeout the rest is not run."""
    out: list[dict[str, Any]] = []
    for n, check in enumerate(checks, 1):
        check_stop()
        if out and out[-1]["timed_out"]:
            out.append({**out[-1], "id": f"H{n}", "call": check.call, "expected": check.expected,
                        "reason": "not run after the timeout before it"})
            continue
        result = run_oracle(check.oracle(), worktree, backend, require_container=require_container, timeout=CHECK_SECONDS,
                            should_stop=check_stop)
        out.append({"id": f"H{n}", "call": check.call, "expected": check.expected, "passed": result.passed,
                    "reason": result.reason, "timed_out": result.timed_out, "backend": result.backend, "image": result.image})
    return out


def render(results: Iterable[Mapping[str, Any]]) -> str:
    words = {True: "PASS", False: "FAIL", None: "UNDECIDED"}
    return "\n".join(f"[{words[r['passed']]}] {r['id']} {r['call']} should return {r['expected']}"
                     + ("" if r["passed"] else f" ({r['reason']})") for r in results)


def classify(res: CommandResult, test_rel: str, issue_id: int, example: str, base: Mapping[str, str]
             ) -> reproduction.Reproduction:
    """Like a bug's reproduction, and also accepts a failure that shows the behaviour is absent: a name that a module
    of the base does not define, or a missing method or parameter of something imported from it. `base` holds the
    repository's source files at the base commit."""
    outcome = reproduction.classify(res, test_rel, issue_id, example)
    if outcome.status != "inconclusive" or not outcome.example or not outcome.failure_kind:
        return outcome
    raised = outcome.failure_kind.removeprefix("exception:")
    missing = _missing_names(outcome.example, base) if raised == "ImportError" else []
    if missing:
        reason = f"{', '.join(missing)} does not exist on the base commit"
    elif raised in ABSENCE and ABSENCE[raised].search(res.output) and reproduction.uses_target(outcome.example, example):
        reason = f"`{outcome.example}` is not supported on the base commit ({raised})"
    else:
        return outcome
    return reproduction.reproduced(reason, outcome.failure_kind, outcome.example)


def _missing_names(line: str, base: Mapping[str, str]) -> list[str]:
    node = _statement(line)
    if not isinstance(node, ast.ImportFrom) or not node.module:
        return []
    stem = node.module.replace(".", "/")
    source = next((base[p] for p in (f"{stem}.py", f"{stem}/__init__.py") if p in base), None)
    if source is None:
        return []
    # a name that occurs in the module may exist: then the import failed for another reason
    return [f"{node.module}.{a.name}" for a in node.names if not re.search(rf"\b{re.escape(a.name)}\b", source)]
