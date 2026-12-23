"""Specialised roles. Each role is a function `run(ctx) -> dict` with an explicit tool/permission policy.

Most roles are deterministic (rule-based, template-based or search-based). The coding step can use an Ollama coder and
the review panel can use model-backed reviewers when the workflow's policy selects them; every output is labelled with
what produced it, so nothing deterministic is presented as model work and nothing simulated as real. Supporting code
lives in `role_support` (issue parsing, Git effects, probes, diff scan), `review_panel` and `gate`; this module keeps
the role registry and the names other modules import.
"""
from __future__ import annotations

import ast
import doctest
import re
import time
from pathlib import Path
from typing import Any

from . import artifact, gitops, loop, repair, reproduction, worktrees
from . import reviewers as reviewers_mod
from .context import BlockedError, PermanentError, StepContext, TransientError
from .ledger import overruns
from .sandbox import GIT_LOCK, Workspace
from .statemachine import IT
from .role_support import (  # noqa: F401  re-exported: evaluation and tests import these from roles
    BUG_ACCEPTANCE_CRITERIA, REPRO_TEMPLATE, _legacy_worktree, _previous_iterations, _targets_contents,
    accumulated_probes, base_contents, commit_all, extract_example, prose, pytest_summary, repo_python_files, reset_worktree,
    run_probe, scan_diff, scan_diff_text, worktree_owner)
from .review_panel import _ReviewTools, review_bundle, review_panel  # noqa: F401
from .gate import CRITERIA_CHECKS, _base_failure_check, quality_gate  # noqa: F401

# Declared permissions per role; shown on the dashboard and enforced by Workspace allow-lists.
ROLE_POLICIES = {
    "triage": {"reads": ["issue", "repo file list"], "writes": [], "commands": []},
    "requirements": {"reads": ["issue", "triage"], "writes": [], "commands": []},
    "architecture": {"reads": ["issue", "prd", "repo file list"], "writes": [], "commands": []},
    "infra": {"reads": ["repo"], "writes": ["data/worktrees/wf-<id>"], "commands": ["git worktree"]},
    "qa": {"reads": ["worktree"], "writes": ["tests/test_issue_*.py"], "commands": ["python -m pytest", "git commit"]},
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
        examples = doctest.DocTestParser().get_examples(example)
        prd["expected_behavior"] = [{"call": e.source.strip(), "expected": e.want.strip()}
                                    for e in examples if e.want.strip()]
        prd["acceptance_criteria"] = list(BUG_ACCEPTANCE_CRITERIA)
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
             ["Create isolated git worktree", f"Implement feature in: {', '.join(targets)}",
              "Add tests", "Run suite, security scan, review", "Wait for human approval"])
    out = {"target_files": targets, "steps": steps,
           "test_strategy": "fail-before / pass-after reproduction test + full regression suite",
           "risks": ["Search-based repair can overfit a single example; the human reviewer must judge the diff."],
           "planner": "template planner v1 (deterministic)"}
    ctx.evidence("plan", "Implementation plan", "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps)))
    return out


def workspace(ctx: StepContext) -> dict:
    wf = ctx.wf
    repo = Path(wf["repo"])
    path = ctx.settings.worktrees_dir / f"wf-{ctx.wf_id}"
    branch = f"sf/wf-{ctx.wf_id}"
    base = wf.get("base_commit")
    if not base:
        if wf.get("worktree") or wf["data"].get("workspace_owner"):
            raise BlockedError("cannot reuse a workspace without its recorded base")
        base = ctx.git.out(repo, "rev-parse", "HEAD")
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
    wf = ctx.wf
    base = wf["base_commit"]
    reset_worktree(ctx, base)

    baseline = ctx.run_pytest()
    ctx.evidence("test_run", "Baseline suite on base commit", baseline.output[-4000:],
                 exit_code=baseline.exit_code, summary=pytest_summary(baseline.output), commit=base)
    if not baseline.ok:
        raise BlockedError("Baseline test suite is already failing on the base commit; "
                           "a human must fix or quarantine pre-existing failures first.")

    example = extract_example(wf["issue_body"])
    if not example:
        raise BlockedError("Issue has no `>>>` reproduction example; asked reporter for reproduction steps.")

    issue_id = wf["issue_id"]
    test_rel = f"tests/test_issue_{issue_id}.py"
    safe_title = re.sub(r"[^\w .,:()$%#-]", "", wf["issue_title"])[:100]
    ctx.workspace(["tests/test_issue_*.py"]).write_text(
        test_rel, REPRO_TEMPLATE.format(issue_id=issue_id, title=safe_title, example=example))

    res = ctx.run_pytest(test_rel)
    outcome = reproduction.classify(res, test_rel, issue_id, example)
    record = outcome.to_record(reproduction.node_id(test_rel, issue_id))
    ctx.evidence("test_run", "Reproduction test on base commit (expected to FAIL)", res.output[-4000:],
                 exit_code=res.exit_code, summary=pytest_summary(res.output), commit=base, expected="fail",
                 reproduction=record)
    if outcome.status == "not_reproduced":
        raise BlockedError(f"Could not reproduce: the issue example already passes on base {base[:10]}. "
                           "Needs more information from the reporter.")
    if outcome.status != "reproduced":
        raise BlockedError(f"Reproduction inconclusive on base {base[:10]}: {outcome.reason}. A failure that is "
                           "not the issue's own expectation cannot prove the bug; needs a human or a better example.")
    commit = commit_all(ctx, [test_rel], f"test: reproduce issue #{issue_id}\n\nGenerated by System Factory QA role.")
    record["test_blob"] = ctx.git.out(ctx.worktree, "rev-parse", f"{commit}:{test_rel}")
    ctx.log(f"Reproduced: {outcome.reason}; {test_rel} committed as checkpoint {commit[:10]}")
    return {"test_path": test_rel, "commit": commit, "base_failure": pytest_summary(res.output),
            "baseline": pytest_summary(baseline.output), "reproduction": record}


# ------------------------------------------------------------------ loop step 1: coding (revision-aware)
def coding(ctx: StepContext) -> dict:
    wf = ctx.wf
    if wf["kind"] != "bug":
        raise BlockedError("The coding step only repairs bugs that have a failing reproduction test, whichever coder "
                           "is configured (the simulated search-based repair or an Ollama coder). A feature has no "
                           "reproduction to verify against, so it is handed off to a human developer.")
    it = ctx.store.open_iteration(ctx.wf_id)
    n = it["n"]
    data = wf["data"]
    checkpoint = data["reproduce"]["commit"]
    targets = data["plan"]["target_files"]
    test_rel = data["reproduce"]["test_path"]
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
    identifiers, _ = repair.identifiers_in_example(extract_example(wf["issue_body"]) or "")
    for p in probes:
        identifiers |= repair.identifiers_in_example(p)[0]
    identifiers |= set(fb.get("focus", {}).get("functions", []))
    priority = fb.get("focus", {}).get("lines", {})
    tier = min(ctx.attempt, max(repair.TIERS))
    throttle = wf["options"].get("throttle_ms", 0) / 1000
    ws = ctx.workspace(targets)  # the coding role may write ONLY the planned source files
    base_contents = _targets_contents(ctx, targets)
    probe_file = None
    if probes:
        d = ctx.settings.data_dir / "probes" / f"wf-{ctx.wf_id}"
        d.mkdir(parents=True, exist_ok=True)
        probe_file = d / f"iteration-{n}-required.txt"
        probe_file.write_text("\n".join(p.strip() + "\n" for p in probes), encoding="utf-8")

    def candidate_fp(cand: repair.Candidate) -> str:
        return loop.fingerprint({**base_contents, cand.file: cand.new_text})

    def evaluate(cand: repair.Candidate) -> dict:
        ctx.charge(candidate_evals=1)
        if throttle:
            end = time.time() + throttle
            while time.time() < end:
                ctx.check_stop()
                time.sleep(0.02)
        r = ctx.run_python(test_rel, timeout=20)
        if not r.ok:
            return {"accepted": False, "repro": "fail"}
        if probe_file is not None:
            pr = ctx.run_python("-c", loop.PROBE_RUNNER, str(probe_file), timeout=20)
            if not pr.ok:
                return {"accepted": False, "repro": "pass", "feedback_probes": "fail"}
        s = ctx.run_pytest()
        return {"accepted": s.ok, "repro": "pass", "feedback_probes": "pass" if probes else "-",
                "suite": "pass" if s.ok else "fail"}

    budget = wf["budget"].get("max_candidate_evals", 400) - wf["usage"].get("candidate_evals", 0)
    mode = "fresh implementation" if not prev else (
        "ignoring feedback (stubborn test double)" if stubborn else
        f"revision of iteration {prev['n']} ({strategy}) with {len(fb.get('items', []))} feedback item(s), "
        f"{len(probes)} required probe(s), {len(rejected)} rejected solution(s) excluded")
    ctx.log(f"Iteration {n}, attempt {ctx.attempt}: {mode}; repair tier {tier} "
            f"({repair.TIERS[tier]['scope']}, ops={repair.TIERS[tier]['ops']}) over {targets}")
    result = repair.search(ws.read_text, ws.write_text, targets, identifiers, tier, evaluate, ctx.check_stop,
                           max_evals=max(budget, 0), priority_lines=priority,
                           skip=(lambda c: candidate_fp(c) in rejected) if rejected else None)
    table = "\n".join(f"{t['file']} {t['candidate']}: repro={t.get('repro')} feedback={t.get('feedback_probes', '-')}"
                      f" suite={t.get('suite', '-')}" for t in result.tried) or "(no candidates generated)"
    ctx.evidence("repair_search", f"Iteration {n} attempt {ctx.attempt}: tier {tier} search, "
                 f"{len(result.tried)} candidates", table, tier=tier, found=result.found, iteration=n,
                 localisation=result.localisation)
    if not result.found:
        if result.localisation.get("budget_exhausted"):
            raise PermanentError("budget exhausted: candidate evaluation budget used up")
        msg = (f"Tier {tier} search ({repair.TIERS[tier]['scope']}) evaluated {len(result.tried)} candidates; "
               f"none passed repro + suite" + (" + review probes" if probes else ""))
        if tier >= max(repair.TIERS) and prev is not None:
            reason = f"No progress: could not produce a revision that satisfies the review feedback. {msg}"
            ctx.defer_iteration(n, IT.STALLED, decision="stalled", decision_reason=reason)
            ctx.defer_data("escalation", {"iteration": n, "reason": reason, "open_feedback": fb.get("items", [])})
            raise BlockedError(f"Escalated to a human after iteration {n}: {reason}")
        raise TransientError(msg)
    cand = result.candidate
    if cand is None:
        raise PermanentError("repair search reported success without a candidate")
    commit = commit_all(ctx, [cand.file], f"fix: {wf['issue_title']} (issue #{wf['issue_id']}, iteration {n})\n\n"
                        f"Simulated search-based repair, tier {tier}: {cand.file} {cand.description}."
                        + (f"\nAddresses review feedback: {', '.join(i['id'] for i in fb.get('items', []))}."
                           if fb else ""))
    diff = ctx.git.out(ctx.worktree, "diff", f"{checkpoint}..HEAD", "--", *targets)
    fp = loop.fingerprint(_targets_contents(ctx, targets))
    patch = {"file": cand.file, "mutation": cand.description, "tier": tier, "coder": coder,
             "strategy": strategy, "base": base, "addressed": [i["id"] for i in fb.get("items", [])],
             "required_probes": len(probes), "candidates_evaluated": len(result.tried),
             "skipped_rejected": result.localisation.get("skipped_rejected", 0)}
    ctx.defer_iteration(n, base=base, commit=commit, fingerprint=fp, patch=patch)
    ctx.evidence("patch", f"Iteration {n} patch (cumulative vs. repro commit)", diff, iteration=n,
                 file=cand.file, mutation=cand.description, fingerprint=fp)
    ctx.log(f"Iteration {n}: patch {cand.file} {cand.description}; committed {commit[:10]} (fingerprint {fp[:10]})")
    return {"agent": f"{coder} (deterministic, not an LLM)", "iteration": n, **patch, "commit": commit,
            "fingerprint": fp}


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
    for src in accumulated_probes(_previous_iterations(ctx, n)):
        ok, output = run_probe(ctx, src, tag=f"iteration-{n}")
        probes.append({"id": loop.probe_id(src), "source": src, "passed": ok, "output": output[-1500:]})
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
    """The texts a reviewer's expectation must be traceable to: issue, PRD, docstrings, README. Docstrings come from
    the code BEFORE the patch: a coder that rewrites documentation to match its own behaviour cannot ground it."""
    wf = ctx.wf
    try:
        readme = ctx.workspace([]).read_text("README.md")
    except (FileNotFoundError, PermissionError, OSError):
        readme = None
    return requirement_texts(wf["issue_title"], wf["issue_body"], wf["data"].get("requirements", {}),
                             base_contents(ctx, sorted(files_after)), readme)


def requirement_texts(title: str, body: str, prd: dict, files_after: dict[str, str], readme: str | None) -> list[str]:
    texts = [title, prose(body), *prd.get("acceptance_criteria", []),
             *[f"{e['call']} {e['expected']}" for e in prd.get("expected_behavior", [])]]
    for src in files_after.values():
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in [tree, *[n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]]:
            doc = ast.get_docstring(node)
            if doc:
                texts.append(doc)
    if readme:
        texts.append(readme)
    return texts


def feedback(ctx: StepContext) -> dict:
    it = ctx.set_phase(IT.AGGREGATING)
    n = it["n"]
    wf = ctx.wf
    reviews = wf["data"]["review"]["reviews"]
    files_after = wf["data"]["review"].get("files_after") or {}
    changed_functions = {f["function"] for f in reviewers_mod.function_inventory(files_after)}
    agg = loop.aggregate(reviews, it["tests"], lambda src: run_probe(ctx, src, tag=f"confirm-{n}"),
                         requirements=authoritative_requirements(ctx, files_after),
                         changed_functions=changed_functions or None, changed_files=set(files_after))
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
