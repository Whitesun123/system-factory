"""Specialised roles. Each role is a function `run(ctx) -> dict` with an explicit tool/permission policy.

Most roles are deterministic (rule-based, template-based or search-based). The coding step can use an Ollama coder and
the review panel can use model-backed reviewers when the workflow's policy selects them; every output is labelled with
what produced it, so nothing deterministic is presented as model work and nothing simulated as real. Supporting code
lives in `role_support` (issue parsing, Git effects, probes, diff scan), `review_panel` and `gate`; this module keeps
the role registry and the names other modules import.
"""
from __future__ import annotations

import doctest
import re
from pathlib import Path
from typing import Any

from . import artifact, feature, gitops, loop, proposals, receipts, repair, reproduction, requirements_index, search_coder, worktrees
from . import reviewers as reviewers_mod
from .context import BlockedError, PermanentError, StepContext
from .ledger import overruns
from .own_projects import NO_TESTS
from .sandbox import GIT_LOCK, Workspace
from .statemachine import IT
from .role_support import (  # noqa: F401  re-exported: evaluation and tests import these from roles
    BUG_ACCEPTANCE_CRITERIA, REPRO_TEMPLATE, _legacy_worktree, _previous_iterations, _targets_contents,
    accumulated_probes, base_contents, commit_all, extract_example, prose, pytest_summary, repo_python_files, reset_worktree,
    run_probe, scan_diff, scan_diff_text, start_commit, worktree_owner)
from .review_panel import _ReviewTools, review_bundle, review_panel  # noqa: F401
from .gate import CRITERIA_CHECKS, _base_failure_check, quality_gate  # noqa: F401

# Declared permissions per role; shown on the dashboard and enforced by Workspace allow-lists.
ROLE_POLICIES = {
    "triage": {"reads": ["issue", "repo file list"], "writes": [], "commands": []},
    "requirements": {"reads": ["issue", "triage"], "writes": [], "commands": []},
    "architecture": {"reads": ["issue", "prd", "repo file list", "function signatures"], "writes": [],
                     "commands": ["LLM API (if a planner is configured)"]},
    "infra": {"reads": ["repo"], "writes": ["data/worktrees/wf-<id>"], "commands": ["git worktree"]},
    "qa": {"reads": ["worktree"], "writes": ["tests/test_issue_*.py"], "commands": ["python -m pytest", "python <accepted checks>", "git commit", "LLM API (if a tester is configured)"]},
    "coding": {"reads": ["worktree", "review feedback"], "writes": ["<plan.target_files only>"],
               "commands": ["python <repro test>", "python <feedback probes>", "python -m pytest", "git commit"]},
    "review-panel": {"reads": ["diff", "requirements", "test evidence", "previous iterations"], "writes": [],
                     "commands": ["python <doc-example probes> (simulated-spec)", "LLM API (if configured)"]},
    "aggregator": {"reads": ["reviews", "test evidence", "iteration history"], "writes": [],
                   "commands": ["python <probe re-execution>"]},
    "quality-gate": {"reads": ["worktree", "all iterations"], "writes": [],
                     "commands": ["python -m pytest", "python <probes>", "git diff"]},
    "review": {"reads": ["support answer"], "writes": [], "commands": []},
    "support": {"reads": ["repo docs"], "writes": [], "commands": []},
    "human": {"reads": ["everything"], "writes": ["approval decision"], "commands": []},
}

BUG_WORDS = ["bug", "wrong", "incorrect", "error", "instead of", "expected", "crash", "fails", "failing",
             "broken", "rejected", "missing", "not applied", "regression", "exception"]
FEATURE_WORDS = ["add ", "feature", "would like", "support for", "request", "export", "ability to",
                 "new option", "enhancement"]
SUPPORT_WORDS = ["how do i", "how to", "how can i", "question", "help", "is it possible", "where can i",
                 "documentation"]
HIGH_SEVERITY = ["crash", "data loss", "security", "charged", "payment", "outage"]
KNOWN_CODERS = frozenset({"simulated-repair", "simulated-stubborn", "ollama", "model"})


# ------------------------------------------------------------------ roles
def triage(ctx: StepContext) -> dict:
    wf = ctx.wf
    title, body = wf["issue_title"], wf["issue_body"]
    text = f"{title}\n{body}".lower()
    example = extract_example(body)
    scores = {
        "bug": sum(w in text for w in BUG_WORDS) + (3 if example else 0),
        "feature": sum(w in text for w in FEATURE_WORDS),
        "support": sum(w in text for w in SUPPORT_WORDS) + (1 if title.strip().endswith("?") else 0),
    }
    kind = max(["bug", "feature", "support"], key=lambda k: scores[k])  # ties: bug > feature > support
    if scores[kind] == 0:
        kind = "support"
    if ctx.data.get("feature"):  # said by the person who started it, not guessed
        kind = "feature"
    ranked = sorted(scores.values(), reverse=True)
    confidence = round((ranked[0] - ranked[1]) / max(ranked[0], 1), 2)
    severity = "high" if any(w in text for w in HIGH_SEVERITY) else ("low" if kind == "support" else "medium")

    components = []
    py_files = repo_python_files(ctx)
    if example:
        _, modules = repair.identifiers_in_example(example)
        components += [m.replace(".", "/") + ".py" for m in sorted(modules)]
    for f in py_files:
        stem = Path(f).stem
        if stem != "__init__" and re.search(rf"\b{re.escape(stem)}\b", text) and f not in components:
            components.append(f)
    components = [c for c in components if c in py_files]

    ctx.defer_workflow(kind=kind)  # committed with the step, together with the pipeline it selects
    ctx.log(f"Classified as {kind} (severity {severity}, confidence {confidence})", scores=scores)
    return {"kind": kind, "severity": severity, "confidence": confidence, "scores": scores,
            "components": components, "has_reproduction_example": bool(example),
            "classifier": "rule-based keyword classifier v1 (deterministic, not an LLM)"}


def requirements(ctx: StepContext) -> dict:
    wf = ctx.wf
    kind = wf["kind"]
    example = extract_example(wf["issue_body"])
    prd = {"title": wf["issue_title"], "type": kind, "problem": prose(wf["issue_body"]),
           "generator": "template PRD v1 (deterministic)"}
    if kind == "bug" and example:
        prd["expected_behavior"] = _expected(example)
        prd["acceptance_criteria"] = list(BUG_ACCEPTANCE_CRITERIA)
    elif kind == "feature" and wf["data"].get("feature"):
        prd["expected_behavior"] = _expected(example)
        prd["acceptance_criteria"] = list(feature.ACCEPTANCE_CRITERIA)
    elif kind == "bug":
        prd["acceptance_criteria"] = ["Reporter provides a runnable reproduction example"]
        prd["open_questions"] = ["No `>>>` reproduction example in the issue; cannot derive a failing test."]
    else:
        prd["user_story"] = prd["problem"].split("\n\n")[0]
        prd["acceptance_criteria"] = ["To be refined by a human or an LLM requirements agent",
                                      "New behaviour covered by new tests", "Existing suite still passes"]
        prd["open_questions"] = ["Exact output format, edge cases and error handling are unspecified."]
    ctx.evidence("prd", "Product requirements (PRD)", _render_prd(prd))
    return prd


def _expected(example: str | None) -> list[dict[str, str]]:
    return [{"call": e.source.strip(), "expected": e.want.strip()}
            for e in doctest.DocTestParser().get_examples(example or "") if e.want.strip()]


def _render_prd(prd: dict) -> str:
    out = [f"# {prd['title']}", f"Type: {prd['type']}", "", "## Problem", prd["problem"], ""]
    if prd.get("expected_behavior"):
        out += ["## Expected behaviour"] + [f"- `{e['call']}` -> `{e['expected']}`" for e in prd["expected_behavior"]] + [""]
    out += ["## Acceptance criteria"] + [f"- {c}" for c in prd["acceptance_criteria"]]
    if prd.get("open_questions"):
        out += ["", "## Open questions"] + [f"- {q}" for q in prd["open_questions"]]
    return "\n".join(out)


def plan(ctx: StepContext) -> dict:
    wf = ctx.wf
    triage_out = wf["data"]["triage"]
    targets = triage_out["components"]
    judged = wf["kind"] != "feature" or wf["data"].get("feature")  # otherwise it stops before coding: ask no model
    proposal = _model_plan(ctx, targets) if judged and proposals.assigned(ctx, "planner") else None
    if proposal:
        targets = list(proposal["targets"])
    if not targets:
        raise BlockedError("Could not locate affected source files from the issue; a human must point to the code.")
    steps = (["Create isolated git worktree on branch sf/wf-%d" % ctx.wf_id,
              "Run baseline test suite on base commit",
              "Generate reproduction test from issue example; confirm it fails; commit it",
              f"Search-based repair restricted to: {', '.join(targets)} (breadth escalates per attempt)",
              "Re-run reproduction test and full suite; capture evidence",
              "Security scan + review of the fix diff",
              "Stop and wait for human approval (no merge, no deploy)"]
             if wf["kind"] == "bug" else
             ["Create isolated git worktree on branch sf/wf-%d" % ctx.wf_id, *feature.PLAN_STEPS])
    bug = wf["kind"] == "bug"
    out = {"target_files": targets, "steps": steps,
           "test_strategy": "fail-before / pass-after reproduction test + full regression suite" if bug else
           "fail-before / pass-after acceptance examples + checks held back from the agents + full regression suite",
           "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff." if bug else
                     "The examples and held-back checks cover only what their author thought of; the human reviewer must "
                     "judge the diff."],
           "planner": "template planner v1 (deterministic)"}
    if proposal:
        out.update(planner=f"{proposal['provider']}/{proposal['model']} (targets and risks; checked by rules)",
                   criteria=proposal["criteria"], risks=[*out["risks"], *proposal["risks"]], proposal=proposal)
    ctx.evidence("plan", "Implementation plan", f"Planner: {out['planner']}\n" +
                 "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)), **({"proposal": proposal} if proposal else {}))
    return out


def _base_files(ctx: StepContext, paths: list[str]) -> dict[str, str]:
    repo, commit = ctx.wf["repo"], start_commit(ctx)
    return {p: ctx.git.out(repo, "show", f"{commit}:{p}") for p in paths}


def _requirements(ctx: StepContext, files: dict[str, str]) -> list[requirements_index.Requirement]:
    wf = ctx.wf
    tracked = ctx.git.out(wf["repo"], "ls-tree", "--name-only", start_commit(ctx)).splitlines()
    readme = _base_files(ctx, ["README.md"])["README.md"] if "README.md" in tracked else None
    return requirements_index.index(wf["issue_title"], wf["issue_body"], wf["data"].get("requirements", {}), files, readme)


def _model_plan(ctx: StepContext, suggested: list[str]) -> dict:
    """A configured planner names the target files. The rules in `proposals` decide whether its plan counts."""
    sources = [f for f in repo_python_files(ctx) if proposals.is_source(f)]
    files = _base_files(ctx, sources)
    known = _requirements(ctx, {})
    listing = "\n".join(f"- {path}" + "".join(f"\n    {f['signature']}" for f in
                                             reviewers_mod.function_inventory({path: text})) for path, text in files.items())
    brief = (f"# Issue\n{ctx.wf['issue_title']}\n\n{ctx.wf['issue_body']}\n\n# Requirements\n"
             f"{proposals.render_requirements(known)}\n\n# Source files and their functions\n{listing}\n\n"
             f"# Files the issue mentions\n{', '.join(suggested) or '(none found)'}")
    accepted, source = proposals.ask(ctx, "planner", proposals.PLANNER, brief, proposals.PLAN_SCHEMA,
                                     lambda data: proposals.check_plan(data, sources, known))
    ctx.log(f"Plan by {source['provider']}/{source['model']}: {', '.join(accepted.targets)} "
            f"(serves {', '.join(accepted.criteria)})")
    return {"targets": list(accepted.targets), "criteria": list(accepted.criteria), "risks": list(accepted.risks), **source}


def workspace(ctx: StepContext) -> dict:
    wf = ctx.wf
    repo = Path(wf["repo"])
    path = ctx.settings.worktrees_dir / f"wf-{ctx.wf_id}"
    branch = f"sf/wf-{ctx.wf_id}"
    base = wf.get("base_commit")
    if not base:
        if wf.get("worktree") or wf["data"].get("workspace_owner"):
            raise BlockedError("cannot reuse a workspace without its recorded base")
        base = ctx.git.out(repo, "rev-parse", start_commit(ctx))
        ctx.store.update_workflow(ctx.wf_id, base_commit=base)  # persist before worktree creation
    owner = worktree_owner(ctx)
    with gitops.worktree_lock(ctx.settings, ctx.wf_id), gitops.repo_lock(ctx.settings, repo), GIT_LOCK:
        gitops.still_owner(ctx)
        try:
            action = worktrees.ensure(ctx.git, repo, path, branch, base, owner, wf["data"].get("workspace_owner"),
                                      lambda rec: ctx.store.merge_data(ctx.wf_id, "workspace_owner", rec),
                                      legacy=_legacy_worktree(ctx, path, branch), tip=gitops.expected_tip(ctx))
        except worktrees.OwnershipError as e:
            raise BlockedError(f"{e}. Nothing was reset or deleted.") from e
    if action != "created":
        ctx.log(f"Reusing {action} worktree {path} (ownership verified)")
    ctx.store.update_workflow(ctx.wf_id, branch=branch, worktree=str(path), base_commit=base)
    reset_worktree(ctx, base)
    ctx.log(f"Worktree ready at {path} on {branch} (base {base[:10]})")
    return {"worktree": str(path), "branch": branch, "base_commit": base}


def reproduce(ctx: StepContext) -> dict:
    """The evidence that must exist before any coding: a reproduced bug, or the missing behaviour of a feature."""
    wf = ctx.wf
    wanted = wf["data"].get("feature")
    if wf["kind"] == "feature" and not wanted:
        raise BlockedError("A feature needs acceptance examples and at least one check that the agents do not see, both "
                           "written by a person. Start it again as a new feature, or hand it to a developer.")
    base = wf["base_commit"]
    reset_worktree(ctx, base)

    baseline = ctx.run_pytest()
    ctx.evidence("test_run", "Baseline suite on base commit", baseline.output[-4000:],
                 exit_code=baseline.exit_code, summary=pytest_summary(baseline.output), commit=base)
    if baseline.exit_code == NO_TESTS and not baseline.timed_out:
        ctx.log("The project has no tests yet: only the example below and the reviewers' checks guard this change", level="warning")
    elif not baseline.ok:
        raise BlockedError("Baseline test suite is already failing on the base commit; "
                           "a human must fix or quarantine pre-existing failures first.")

    example = extract_example(wf["issue_body"])
    if not example:
        raise BlockedError("Issue has no `>>>` reproduction example; asked reporter for reproduction steps.")

    issue_id = wf["issue_id"]
    listed = ctx.git.out(wf["repo"], "ls-tree", "-r", "--name-only", base).lower().splitlines()
    taken = {name.rsplit("/", 1)[-1] for name in listed}  # pytest refuses two of one name even in different folders
    names = (f"test_issue_{issue_id}{more}.py" for more in ("", *(f"_{n}" for n in range(2, 1000))))
    test_rel = "tests/" + next(n for n in names if n not in taken)  # a project may have a test of that name itself
    safe_title = re.sub(r"[^\w .,:()$%#-]", "", wf["issue_title"])[:100]
    ctx.workspace(["tests/test_issue_*.py"]).write_text(
        test_rel, REPRO_TEMPLATE.format(issue_id=issue_id, title=safe_title, example=example))

    res = ctx.run_pytest(test_rel)
    outcome = feature.classify(res, test_rel, issue_id, example, _base_files(ctx, repo_python_files(ctx))) if wanted else \
        reproduction.classify(res, test_rel, issue_id, example)
    record = outcome.to_record(reproduction.node_id(test_rel, issue_id))
    ctx.evidence("test_run", "Reproduction test on base commit (expected to FAIL)", res.output[-4000:],
                 exit_code=res.exit_code, summary=pytest_summary(res.output), commit=base, expected="fail",
                 reproduction=record)
    if outcome.status == "not_reproduced":
        raise BlockedError(f"The acceptance examples already pass on base {base[:10]}: there is nothing to add." if wanted
                           else f"Could not reproduce: the issue example already passes on base {base[:10]}. "
                                "Needs more information from the reporter.")
    if outcome.status != "reproduced":
        raise BlockedError(f"Reproduction inconclusive on base {base[:10]}: {outcome.reason}. A failure that is "
                           "not the issue's own expectation cannot prove the bug; needs a human or a better example.")
    held_back = _held_back_on_base(ctx, wanted) if wanted else {}
    commit = commit_all(ctx, [test_rel], f"test: acceptance examples of feature #{issue_id}\n\nWritten by the person who "
                        "asked for it." if wanted else f"test: reproduce issue #{issue_id}\n\nGenerated by System Factory QA role.")
    record["test_blob"] = ctx.git.out(ctx.worktree, "rev-parse", f"{commit}:{test_rel}")
    ctx.log(f"{'Not there yet' if wanted else 'Reproduced'}: {outcome.reason}; {test_rel} committed as checkpoint {commit[:10]}")
    out = {"test_path": test_rel, "commit": commit, "base_failure": pytest_summary(res.output),
           "baseline": pytest_summary(baseline.output), "reproduction": record, **held_back}
    # the acceptance of a feature belongs to the person: a tester could only check functions that already exist
    return {**out, "qa": _model_checks(ctx)} if not wanted and proposals.assigned(ctx, "qa") else out


def _held_back_on_base(ctx: StepContext, wanted: dict) -> dict:
    results = feature.run(feature.from_records(wanted["held_back"]), ctx.worktree, ctx.backend,
                          require_container=bool(ctx.wf["options"].get("require_isolation")), check_stop=ctx.check_stop)
    ctx.charge(test_runs=len(results))
    ctx.evidence("checks", "Held-back checks on the unchanged code (no agent is shown them)", feature.render(results),
                 results=results)
    undecided = [r["id"] for r in results if r["passed"] is None]
    if undecided:
        raise BlockedError(f"Held-back check(s) {', '.join(undecided)} could not be decided on the unchanged code; see the "
                           "evidence")
    failing = sum(not r["passed"] for r in results)
    if not failing:
        raise BlockedError("Every held-back check already passes on the unchanged code, so they cannot show that the "
                           "feature was added. Write one for the new behaviour.")
    return {"held_back": {"checks": len(results), "failing_on_base": failing}}


def _model_checks(ctx: StepContext) -> dict:
    """A configured tester proposes checks. Accepted ones are run on the unchanged code here, judged with the reviewers'
    checks in every iteration and re-run by the gate. Neither coder nor reviewers are shown them in advance."""
    targets = ctx.data["plan"]["target_files"]
    files = _base_files(ctx, targets)
    known = _requirements(ctx, files)
    brief = (f"# Issue\n{ctx.wf['issue_title']}\n\n{ctx.wf['issue_body']}\n\n# Requirements\n"
             f"{proposals.render_requirements(known)}\n\n" + "\n\n".join(
                 f"# {path} (before the fix)\n```python\n{text}\n```" for path, text in files.items()))
    accepted, source = proposals.ask(ctx, "qa", proposals.TESTER, brief, proposals.CHECKS_SCHEMA,
                                     lambda data: proposals.check_checks(
                                         data, files, known, ctx.data["requirements"].get("expected_behavior", [])),
                                     partial=True)
    rows = []
    for check in accepted:
        ok, output = run_probe(ctx, check.probe, tag="qa-base")
        rows.append({**check.to_record(), "id": loop.probe_id(check.probe), "on_base": loop.classify_probe(ok, output)})
    usable = [r for r in rows if r["on_base"] not in ("probe-error", "invalid")]
    source["refused"] += [f"{r['call']} cannot be run: {r['on_base']}" for r in rows if r not in usable]
    if not usable:
        raise BlockedError("Escalated: none of the tester's checks can be run on the code: " + "; ".join(source["refused"]))
    failing = sum(r["on_base"] != "pass" for r in usable)
    ctx.evidence("checks", f"Checks proposed by {source['provider']}/{source['model']}", "\n\n".join(
        [f"{r['id']} [{r['requirement_ref']}] on the unchanged code: {r['on_base']}\n{r['probe']}" for r in usable]
        + [f"refused: {p}" for p in source["refused"]]), accepted=len(usable), refused=len(source["refused"]))
    ctx.log(f"Tester {source['provider']}/{source['model']}: {len(usable)} check(s) accepted ({failing} fail on the "
            f"unchanged code), {len(source['refused'])} refused")
    return {"checks": usable, **source}


# ------------------------------------------------------------------ loop step 1: coding (revision-aware)
def coding(ctx: StepContext) -> dict:
    wf = ctx.wf
    if wf["kind"] != "bug" and not wf["data"].get("reproduce"):  # stored before features had a baseline
        raise BlockedError("This feature has no acceptance baseline to verify against, so it is handed off to a human "
                           "developer.")
    it = ctx.store.open_iteration(ctx.wf_id)
    n = it["n"]
    data = wf["data"]
    checkpoint = data["reproduce"]["commit"]
    history = _previous_iterations(ctx, n)
    prev = history[-1] if history else None
    coder = wf["options"].get("coder", "simulated-repair")
    if coder not in KNOWN_CODERS:  # submit-time policy rejects this; workflows stored before M1 are checked here
        raise PermanentError(f"unknown coder {coder!r}; refusing to substitute the simulated repair")
    # labelled ablations: the stubborn test double, or a real coder with feedback withheld
    stubborn = coder == "simulated-stubborn" or wf["options"].get("coder_feedback", True) is False
    fb = (prev or {}).get("feedback") or {}
    if stubborn or not prev:
        fb = {}
    strategy = fb.get("strategy", "fresh") if prev and not stubborn else "fresh"
    base = prev["commit"] if strategy == "build_on_previous" and prev and prev.get("commit") else checkpoint
    reset_worktree(ctx, base)

    probes = [] if stubborn else accumulated_probes(history)
    rejected = set() if stubborn else {i["fingerprint"] for i in history if i.get("fingerprint")}
    if coder in ("ollama", "model"):
        from . import coders
        return coders.run(ctx, n=n, prev=prev, fb=fb, strategy=strategy, base=base, probes=probes,
                          rejected=rejected, checkpoint=checkpoint)
    return search_coder.run(ctx, n=n, prev=prev, fb=fb, strategy=strategy, base=base, probes=probes, rejected=rejected,
                            checkpoint=checkpoint)


# ------------------------------------------------------------------ loop step 2: deterministic tests
def testing(ctx: StepContext) -> dict:
    it = ctx.set_phase(IT.TESTING)
    n = it["n"]
    data = ctx.data
    dirty = ctx.git.out(ctx.worktree, "status", "--porcelain")
    if dirty:
        raise PermanentError(f"worktree not clean after coding: {dirty}")
    head = ctx.git.out(ctx.worktree, "rev-parse", "HEAD")
    test_rel = data["reproduce"]["test_path"]
    repro = ctx.run_pytest(test_rel)
    ctx.evidence("test_run", f"Iteration {n}: reproduction test (expected to PASS)", repro.output[-4000:],
                 exit_code=repro.exit_code, summary=pytest_summary(repro.output), commit=head, iteration=n)
    suite = ctx.run_pytest()
    ctx.evidence("test_run", f"Iteration {n}: full regression suite", suite.output[-4000:],
                 exit_code=suite.exit_code, summary=pytest_summary(suite.output), commit=head, iteration=n)
    probes: list[dict[str, Any]] = []
    runner = receipts.Runner(ctx, f"iteration-{n}")
    replayed = receipts.replay(runner, n, accumulated_probes(_previous_iterations(ctx, n)), "testing")
    for src, runs in runner.runs.items():
        probes.append({"id": loop.probe_id(src), "source": src, "passed": runs[-1].ok, "output": runs[-1].output[-1500:]})
    receipts.record(ctx, f"Iteration {n}: confirmed checks run again", replayed)
    if probes:
        ctx.evidence("test_run", f"Iteration {n}: probes from earlier review feedback",
                     "\n".join(f"{p['id']}: {'PASS' if p['passed'] else 'FAIL'}\n{p['source']}" for p in probes),
                     iteration=n, passed=all(p["passed"] for p in probes))
    sec = scan_diff(ctx, f"{data['reproduce']['commit']}..HEAD")
    out = {"iteration": n, "commit": head, "repro_passed": repro.ok, "suite_passed": suite.ok,
           "repro_summary": pytest_summary(repro.output), "suite_summary": pytest_summary(suite.output),
           "repro_output": repro.output[-1500:], "suite_output": suite.output[-1500:],
           "probes": probes, "probes_passed": all(p["passed"] for p in probes), "security": sec}
    out["all_passed"] = repro.ok and suite.ok and out["probes_passed"] and sec["passed"]
    ctx.defer_iteration(n, tests=out)
    ctx.log(f"Iteration {n}: repro={'pass' if repro.ok else 'FAIL'} suite={'pass' if suite.ok else 'FAIL'} "
            f"probes={sum(p['passed'] for p in probes)}/{len(probes)} security={'pass' if sec['passed'] else 'FAIL'}")
    return out


# ------------------------------------------------------------------ loop step 4: aggregation + decision
def authoritative_requirements(ctx: StepContext, files_after: dict[str, str]) -> list[str]:
    """The texts a reviewer's expectation must be traceable to: issue, PRD, docstrings, README."""
    return [text for _, text in requirement_entries(ctx, files_after)]


def requirement_entries(ctx: StepContext, files_after: dict[str, str]) -> list[requirements_index.Requirement]:
    """The same with references. Docstrings come from the code BEFORE the patch: a coder that rewrites documentation to
    match its own behaviour cannot ground it."""
    wf = ctx.wf
    try:
        readme = ctx.workspace([]).read_text("README.md")
    except (FileNotFoundError, PermissionError, OSError):
        readme = None
    return requirements_index.index(wf["issue_title"], wf["issue_body"], wf["data"].get("requirements", {}),
                                    base_contents(ctx, sorted(files_after)), readme)


def requirement_texts(title: str, body: str, prd: dict, files_after: dict[str, str], readme: str | None) -> list[str]:
    return [text for _, text in requirements_index.index(title, body, prd, files_after, readme)]


def feedback(ctx: StepContext) -> dict:
    it = ctx.set_phase(IT.AGGREGATING)
    n = it["n"]
    wf = ctx.wf
    reviews = wf["data"]["review"]["reviews"]
    files_after = wf["data"]["review"].get("files_after") or {}
    changed_functions = {f["function"] for f in reviewers_mod.function_inventory(files_after)}
    known = requirement_entries(ctx, files_after)
    runner = receipts.Runner(ctx, f"confirm-{n}")
    proposed = (wf["data"]["reproduce"].get("qa") or {}).get("checks", [])
    tester = [{"reviewer": receipts.TESTER, "verdict": "checks", "inspects": False, "checks": proposed}] if proposed else []
    agg = loop.aggregate([*reviews, *tester], it["tests"], runner, requirements=[text for _, text in known],
                         changed_functions=changed_functions or None, changed_files=set(files_after))
    receipts.record(ctx, f"Iteration {n}: checks and their results", receipts.for_feedback(runner, n, agg, known, reviews))
    history = _previous_iterations(ctx, n)
    first = (history[0] if history else it)["started_at"]
    decision, reason = loop.assess_progress(
        history, {"n": n, "fingerprint": it["fingerprint"], "failure_signature": agg["signature"],
                  "blocking_count": agg["blocking_count"], "unresolved_count": agg["unresolved_count"],
                  "inspected": len(agg["inspected_reviews"]), "min_reviewers": ctx.settings.min_reviewers},
        wf["budget"], wf["usage"], first,
        overruns=overruns(ctx.store, ctx.wf_id, wf["budget"], loop_started_at=first))
    status = {"pass": IT.PASSED, "revise": IT.REVISE, "stalled": IT.STALLED, "exhausted": IT.EXHAUSTED,
              "unresolved": IT.UNRESOLVED}[decision]
    ctx.defer_iteration(n, status, feedback=agg, failure_signature=agg["signature"],
                        blocking_count=agg["blocking_count"], decision=decision, decision_reason=reason)
    ctx.evidence("feedback", f"Iteration {n}: aggregated feedback — {decision}",
                 loop.render_feedback(n, agg, decision, reason), iteration=n, decision=decision,
                 blocking=agg["blocking_count"])
    ctx.log(f"Iteration {n} decision: {decision} — {reason}", level="info" if decision in ("pass", "revise") else "warning")
    if decision in ("stalled", "exhausted", "unresolved"):
        ctx.defer_data("escalation", {
            "iteration": n, "decision": decision, "reason": reason,
            "open_blocking": [{"id": i["id"], "title": i["title"], "location": i["location"],
                               "severity": i["severity"]}
                              for i in agg["items"] if i["severity"] in ("blocking", "unresolved")],
            "recommended_action": "Review the iteration history, then fix manually, give the agent more context, "
                                  "or retry to grant one more iteration."})
        raise BlockedError(f"Escalated to a human after iteration {n}: {reason}")
    return {"iteration": n, "decision": decision, "reason": reason, "blocking_count": agg["blocking_count"],
            "unresolved_count": agg["unresolved_count"], "inspected_reviews": agg["inspected_reviews"],
            "items": len(agg["items"]), "strategy": agg["strategy"]}


def answer_review(ctx: StepContext) -> dict:
    """Checklist review of a drafted support answer (support pipeline)."""
    wf = ctx.wf
    sup = wf["data"]["support"]
    checks = [{"check": "Answer drafted from repository documentation", "ok": bool(sup.get("answer"))},
              {"check": "Answer cites its source section", "ok": bool(sup.get("source"))},
              {"check": "Match confidence >= 0.3", "ok": sup.get("confidence", 0) >= 0.3}]
    verdict = "recommend_approve" if all(c["ok"] for c in checks) else "changes_requested"
    report = "\n".join(f"[{'PASS' if c['ok'] else 'FAIL'}] {c['check']}" for c in checks)
    ctx.evidence("review", "Support answer checklist", report + f"\n\nVerdict: {verdict}.", verdict=verdict,
                 draft_sha256=artifact.draft_digest(wf))
    if verdict != "recommend_approve":  # a failed review never reaches the human gate as approvable (review H9)
        failed = ", ".join(c["check"] for c in checks if not c["ok"])
        raise BlockedError(f"the support answer checklist failed ({failed}); route to a human support engineer")
    return {"verdict": verdict, "checks": checks, "reviewer": "rule-based checklist v1"}


STOPWORDS = set("the a an and or to of in on for is are do does i my me how can with at it this that what "
                "when where why be by from as you your our we".split())


def support(ctx: StepContext) -> dict:
    wf = ctx.wf
    docs = Workspace(wf["repo"], writable=[])  # read-only
    try:
        readme = docs.read_text("README.md")
    except FileNotFoundError as e:
        raise BlockedError("Repository has no README.md to answer from; route to a human support engineer.") from e
    sections = re.split(r"(?m)^(?=#+ )", readme)
    words = {w for w in re.findall(r"[a-z]+", f"{wf['issue_title']} {wf['issue_body']}".lower())
             if w not in STOPWORDS and len(w) > 2}
    scored = []
    for sec in sections:
        sec_words = set(re.findall(r"[a-z]+", sec.lower()))
        scored.append((len(words & sec_words), sec.strip()))
    score, best = max(scored, key=lambda s: s[0])
    confidence = round(score / max(len(words), 1), 2)
    if score == 0:
        raise BlockedError("No documentation section matches the question; route to a human support engineer.")
    heading = best.splitlines()[0].lstrip("# ").strip()
    answer = (f"Thanks for reaching out. This is covered in the project README, section \"{heading}\":\n\n"
              f"{best}\n\nIf this does not answer your question, reply and a human engineer will follow up.")
    ctx.evidence("support_answer", "Draft support reply (not sent; needs approval)", answer,
                 source=f"README.md#{heading}", confidence=confidence)
    return {"answer": answer, "source": f"README.md#{heading}", "confidence": confidence,
            "matched_terms": sorted(words & set(re.findall(r'[a-z]+', best.lower()))),
            "responder": "documentation retrieval v1 (deterministic)"}


ROLES = {
    "triage": triage, "requirements": requirements, "plan": plan, "workspace": workspace,
    "reproduce": reproduce, "coding": coding, "testing": testing, "review": review_panel,
    "feedback": feedback, "quality_gate": quality_gate, "support": support, "answer_review": answer_review,
}
