"""The authoritative requirements of a workflow, each with a reference: what a plan, a check or a finding can point to.

References: `issue`, `C1`.. (acceptance criteria), `E1`.. (examples from the issue), `doc:<file>[::<name>]`
(docstrings of the code before any patch) and `README`. They are derived from stored inputs, so the same workflow
always gives the same references."""
from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping

from .loop import requirement_sentences
from .role_support import prose

Requirement = tuple[str, str]  # reference, text


def index(title: str, body: str, prd: Mapping, files: Mapping[str, str], readme: str | None) -> list[Requirement]:
    """`files` are sources as they were before the patch: a coder that rewrites documentation cannot ground itself."""
    out: list[Requirement] = [("issue", title), ("issue", prose(body))]
    out += [(f"C{n}", text) for n, text in enumerate(prd.get("acceptance_criteria", []), 1)]
    out += [(f"E{n}", f"{e['call']} {e['expected']}") for n, e in enumerate(prd.get("expected_behavior", []), 1)]
    for path, source in files.items():
        out += _docstrings(path, source)
    return [*out, ("README", readme)] if readme else out


def _docstrings(path: str, source: str) -> Iterable[Requirement]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return
    for node in [tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))]:
        doc = ast.get_docstring(node)
        if doc:
            yield (f"doc:{path}" + ("" if isinstance(node, ast.Module) else f"::{node.name}"), doc)


def reference(sentence: str | None, requirements: Iterable[Requirement]) -> str | None:
    """The requirement that contains this sentence, as `loop.ground` returned it."""
    if not sentence:
        return None
    return next((ref for ref, text in requirements if sentence in requirement_sentences([text])), None)
