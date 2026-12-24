"""Classify the base-commit run of a generated reproduction test (M1.4).

A reproduction is accepted only when the generated test was collected, ran, and failed because the issue's
example behaved differently from what the report expects: a value mismatch in an expression that uses the target
code, or an exception raised from inside the target code (a traceback frame outside the example itself). Collection
errors, missing modules, a broken example, an example that fails on its own (`1 / 0`, `int("invalid")`), resource
and container failures and timeouts are inconclusive: they say nothing about the reported bug and must not unlock the
coding loop (review M1).
"""
from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from typing import Literal

from .sandbox import CommandResult

PYTEST_TESTS_FAILED = 1

# Exceptions that show the example could not run as written, whatever the target code does.
ENVIRONMENT_EXCEPTIONS = frozenset({
    "ImportError", "ModuleNotFoundError", "SyntaxError", "IndentationError", "TabError", "MemoryError",
    "OSError", "PermissionError", "FileNotFoundError", "TimeoutError", "SystemExit", "KeyboardInterrupt",
})
# Exceptions that indicate a malformed example when raised directly by the example, but a bug when raised by code.
EXAMPLE_LEVEL_EXCEPTIONS = frozenset({"NameError", "AttributeError"})

_E_PREFIX = re.compile(r"^E(?: |$)")
_EXCEPTION_LINE = re.compile(r"^([A-Za-z_][\w.]*)(?::\s.*)?$")


@dataclass(frozen=True, slots=True)
class Reproduction:
    status: Literal["reproduced", "not_reproduced", "inconclusive"]
    reason: str
    failure_kind: str | None = None  # "mismatch" or "exception:<Name>"
    example: str | None = None       # source of the first failing example
    signature: str | None = None     # stable hash of (example, kind) for later comparison

    def to_record(self, node: str) -> dict:
        return {"status": self.status, "reason": self.reason, "failure_kind": self.failure_kind,
                "example": self.example, "signature": self.signature, "node": node}


def node_id(test_rel: str, issue_id: int) -> str:
    return f"{test_rel}::test_issue_{issue_id}_reproduction"


def classify(res: CommandResult, test_rel: str, issue_id: int, example_text: str | None = None) -> Reproduction:
    """`example_text` (the issue's doctest) scopes a mismatch: the failing expression must use a name the example
    imported, so a wrong expectation about plain Python is not a reproduction of a bug in the target."""
    if res.timed_out:
        return Reproduction("inconclusive", "the reproduction run timed out")
    if res.exit_code == 0:
        return Reproduction("not_reproduced", "the issue example already passes on the base commit")
    if res.exit_code != PYTEST_TESTS_FAILED:
        return Reproduction("inconclusive", f"pytest exited with {res.exit_code} (collection, usage, internal or "
                                            "container error), not a test failure")
    if re.search(r"\d+ errors?\b", _summary(res.output)):
        return Reproduction("inconclusive", "pytest reported a setup or collection error")
    if f"FAILED {node_id(test_rel, issue_id)}" not in res.output:
        return Reproduction("inconclusive", "the failing test is not the generated reproduction test")
    first = _first_failed_example(res.output)
    if first is None:
        return Reproduction("inconclusive", "no failed doctest example was reported by the reproduction test")
    example, kind, in_example_frame = first
    name = kind.removeprefix("exception:")
    if kind == "exception:unknown":
        return Reproduction("inconclusive", f"could not identify the exception raised by `{example}`", kind, example)
    if kind != "mismatch" and (name in ENVIRONMENT_EXCEPTIONS or (name in EXAMPLE_LEVEL_EXCEPTIONS and in_example_frame)):
        return Reproduction("inconclusive", f"the example could not run as written ({name} in `{example}`)",
                            kind, example)
    if kind != "mismatch" and in_example_frame:  # raised by the example's own expression, never inside target code
        return Reproduction("inconclusive", f"`{example}` raised {name} without entering the target code", kind,
                            example)
    if kind == "mismatch" and example_text is not None and not uses_target(example, example_text):
        return Reproduction("inconclusive", f"`{example}` does not use anything the example imported from the "
                                            "target, so its mismatch says nothing about the target", kind, example)
    detail = "returned a different value than the report expects" if kind == "mismatch" else f"raised {name}"
    return reproduced(f"`{example}` {detail} on the base commit", kind, example)


def reproduced(reason: str, kind: str, example: str) -> Reproduction:
    signature = hashlib.sha256(f"{example}\n{kind}".encode()).hexdigest()[:16]
    return Reproduction("reproduced", reason, kind, example, signature)


def _imported_names(example_text: str) -> set[str]:
    names: set[str] = set()
    for line in example_text.splitlines():
        src = line.strip()
        if not src.startswith(">>> "):
            continue
        try:
            tree = ast.parse(src[4:])
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names |= {a.asname or a.name for a in node.names}
            elif isinstance(node, ast.Import):
                names |= {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and _references(node.value, names):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names |= {n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)}
            elif isinstance(node, ast.Call) and _references(node.func, names):
                # a variable handed to the target may be changed by it: `add_item(items, 1)` then `len(items)`
                args = [*node.args, *(k.value for k in node.keywords)]
                names |= {a.id for a in args if isinstance(a, ast.Name)}
    return names


def _references(node: ast.AST | None, names: set[str]) -> bool:
    return node is not None and any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(node))


def uses_target(example: str, example_text: str) -> bool:
    """Whether the failing expression refers to something imported from the target (directly or via a variable
    assigned from it in an earlier example line)."""
    try:
        tree = ast.parse(example)
    except SyntaxError:
        return False
    return _references(tree, _imported_names(example_text))


def _summary(output: str) -> str:
    lines = [ln.strip("= ").strip() for ln in output.strip().splitlines() if ln.strip()]
    return next((ln for ln in reversed(lines) if re.search(r"\d+ (passed|failed|errors?)", ln)), "")


def _doctest_lines(output: str) -> list[str]:
    """The assertion message as doctest printed it: pytest's `E` prefix and the message indentation removed."""
    lines = [_E_PREFIX.sub("", ln, count=1) for ln in output.splitlines() if _E_PREFIX.match(ln)]
    lines = [ln.removeprefix("AssertionError: ") for ln in lines]
    indent = min((len(ln) - len(ln.lstrip()) for ln in lines if ln.strip().startswith("Failed example:")), default=0)
    return [ln[indent:] if ln[:indent].isspace() else ln.strip() for ln in lines]


def _first_failed_example(output: str) -> tuple[str, str, bool] | None:
    lines = _doctest_lines(output)
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "Failed example:")
    except StopIteration:
        return None
    body = []
    for ln in lines[start + 1:]:
        if ln.startswith("*" * 10) or ln.startswith("assert "):
            break
        body.append(ln)
    marker = next((i for i, ln in enumerate(body) if ln.strip() in ("Expected:", "Expected nothing",
                                                                     "Exception raised:")), None)
    if marker is None:
        return None
    example = " ".join(ln.strip() for ln in body[:marker] if ln.strip())
    if body[marker].strip() != "Exception raised:":
        return example, "mismatch", False
    trace = [ln for ln in body[marker + 1:] if ln.strip()]
    head = next((i for i, ln in enumerate(trace) if ln.strip().startswith("Traceback (")), None)
    if head is None:
        return None
    base = _indent(trace[head])
    frames = [i for i, ln in enumerate(trace) if ln.strip().startswith('File "')]
    # The exception line is the first line back at the traceback's own indentation after the last frame; frame
    # code lines are deeper, and continuation lines of a multi-line message come after it.
    after = frames[-1] + 1 if frames else head + 1
    line = next((ln.strip() for ln in trace[after:] if _indent(ln) <= base), "")
    match = _EXCEPTION_LINE.match(line)
    name = match.group(1).split(".")[-1] if match else "unknown"
    in_example_frame = bool(frames) and trace[frames[-1]].strip().startswith('File "<doctest ')
    return example, f"exception:{name}", in_example_frame


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())
