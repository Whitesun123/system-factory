"""The quality gate (split out of roles.py, review L1): re-verifies the final candidate on its own, from the stored
iterations, with one accounting view for budget limits (review H7) and one effective review per reviewer (M3)."""
from __future__ import annotations

import time

from . import feature, receipts
from . import reviewers as reviewers_mod
from .context import PermanentError, StepContext
from .ledger import Ledger, overruns
from .role_support import accumulated_probes, pytest_summary, scan_diff

# ------------------------------------------------------------------ quality gate
CRITERIA_CHECKS = [("examples fail on the base", "repro_fails_on_base"), ("same examples pass after", "repro_passes"),
                   ("held back from every agent", "held_back"), ("fails on the base", "repro_fails_on_base"), ("passes after", "repro_passes"),
                   ("suite still passes", "suite_passes"), ("source files named in the plan", "scope"),
                   ("security", "security"), ("human approves", "human_approval")]


def _base_failure_check(ctx: StepContext, repro: dict, test_rel: str) -> tuple[bool, str]:
    """The checkpoint's failure must be a genuine reproduction, and the gate must re-run that exact test file."""
    record = repro.get("reproduction")
    if record is None:  # workflow reproduced before M1.4: the recorded summary is all the evidence there is
        return bool(repro["base_failure"]), "reproduction test failed on the base commit (legacy record, unclassified)"
    if record.get("status") != "reproduced":
        return False, f"base failure was not a genuine reproduction: {record.get('reason')}"
    head_blob = ctx.git.run(ctx.worktree, "rev-parse", f"HEAD:{test_rel}", check=False).output.strip()
    if head_blob != record.get("test_blob"):
        return False, f"{test_rel} at HEAD differs from the checkpoint {repro['commit'][:10]} that failed on base"
    return True, f"{record['node']} failed on base ({record['failure_kind']}) and is unchanged since checkpoint " \
                 f"{repro['commit'][:10]}"


def _held_back_check(ctx: StepContext) -> tuple[bool, str]:
    """The person's own checks. Their results go to the evidence and to the person, never back to an agent."""
    results = feature.run(feature.from_records(ctx.data["feature"]["held_back"]), ctx.worktree, ctx.backend,
                          require_container=bool(ctx.wf["options"].get("require_isolation")), check_stop=ctx.check_stop)
    ctx.charge(test_runs=len(results))
    ctx.evidence("checks", "Held-back checks on the final candidate", feature.render(results), results=results)
    passed = sum(r["passed"] is True for r in results)
    return bool(results) and passed == len(results), f"{passed}/{len(results)} checks that no agent was shown pass"


def quality_gate(ctx: StepContext) -> dict:
    """Independent re-verification of the final commit. SUCCESS only if every check passes."""
    wf = ctx.wf
    data = wf["data"]
    head = ctx.git.out(ctx.worktree, "rev-parse", "HEAD")
    test_rel = data["reproduce"]["test_path"]
    its = ctx.store.get_iterations(ctx.wf_id)
    final = its[-1]
    # one effective review per distinct reviewer: rows repeated by retries never count twice (review M3)
    final_reviews = list({r["reviewer"]: r for r in ctx.store.get_reviews(ctx.wf_id, final["n"])
                          if r["verdict"] != "error"}.values())
    repro = ctx.run_pytest(test_rel)
    suite = ctx.run_pytest()
    probes = accumulated_probes(its)
    proposed = [c["probe"] for c in (data["reproduce"].get("qa") or {}).get("checks", []) if c["probe"] not in probes]
    replayed = receipts.replay(receipts.Runner(ctx, "gate"), final["n"], [*probes, *proposed], "quality_gate")
    receipts.record(ctx, "Quality gate: stored checks run again", replayed)
    results = [r.state == "passed" for r in replayed]
    probe_results, proposed_results = results[:len(probes)], results[len(probes):]
    inspected = set((final.get("feedback") or {}).get("inspected_reviews", {})) & {r["reviewer"] for r in final_reviews}
    held_back = _held_back_check(ctx) if data.get("feature") else None
    sec = scan_diff(ctx, f"{data['reproduce']['commit']}..HEAD")
    budget = wf["budget"]
    # the accounting view admission uses (review H7), including the loop-time limit over the loop's own span
    over = overruns(ctx.store, ctx.wf_id, budget, loop_started_at=its[0]["started_at"],
                    now=final.get("finished_at") or time.time())
    committed = Ledger(ctx.store).committed(ctx.wf_id)
    checks = {
        "repro_fails_on_base": _base_failure_check(ctx, data["reproduce"], test_rel),
        "repro_passes": (repro.ok, f"reproduction test re-run on {head[:10]}: {pytest_summary(repro.output)}"),
        "suite_passes": (suite.ok, f"full suite re-run: {pytest_summary(suite.output)}"),
        "review_probes": (all(probe_results), f"{sum(probe_results)}/{len(probes)} probes from review feedback pass"),
        **({"proposed_checks": (all(proposed_results), f"{sum(proposed_results)}/{len(proposed)} further checks of the "
                                                       "tester pass")} if proposed else {}),
        **({"held_back": held_back} if held_back else {}),
        "scope": (not any(f["rule"] in ("tests-modified", "out-of-scope") for f in sec["findings"]),
                  f"changed files: {', '.join(sec['files_changed'])}"),
        "security": (sec["passed"], f"{len(sec['findings'])} scanner finding(s), none high" if sec["passed"]
                     else "; ".join(f["detail"] for f in sec["findings"])),
        "loop_passed": (final["decision"] == "pass", f"final iteration {final['n']} decision: {final['decision']}"),
        "no_blocking_findings": (final["blocking_count"] == 0,
                                 f"{final['blocking_count']} unresolved blocking finding(s) after evidence confirmation"),
        "independent_reviews": (len(final_reviews) >= ctx.settings.min_reviewers,
                                f"{len(final_reviews)} independent reviews completed in the final iteration"),
        "reviews_same_candidate": receipts.same_input(final_reviews, receipts.review_inputs(ctx.store, ctx.wf_id), head),
        "reviews_inspected_change": (len(inspected) >= ctx.settings.min_reviewers,
                                     f"{len(inspected)} review(s) did "
                                     "observable work on the change (executed checks, located findings or a "
                                     "deterministic technique)"),
        "no_unresolved_evidence": ((final.get("feedback") or {}).get("unresolved_count", 0) == 0,
                                   f"{(final.get('feedback') or {}).get('unresolved_count', 0)} finding(s) with "
                                   "unsupported or conflicting evidence"),
        "reviewed_commit_is_final": (final.get("commit") == head and not ctx.git.out(ctx.worktree, "status", "--porcelain"),
                                     f"reviewed commit {(final.get('commit') or '')[:10]} vs final HEAD {head[:10]}, "
                                     "worktree clean"),
        "budget": (len(its) <= budget.get("max_iterations", 99) and not over,
                   f"{len(its)}/{budget.get('max_iterations')} iterations; committed {committed.tokens} tokens and "
                   f"{committed.microusd} micro-USD" + (f"; over: {'; '.join(over)}" if over else "; within limits")),
    }
    criteria = []
    for crit in data["requirements"].get("acceptance_criteria", []):
        key = next((k for phrase, k in CRITERIA_CHECKS if phrase in crit.lower()), None)
        if key == "human_approval":
            criteria.append({"criterion": crit, "check": key, "ok": True, "note": "enforced by the approval gate"})
        elif key:
            criteria.append({"criterion": crit, "check": key, "ok": checks[key][0], "note": checks[key][1]})
        else:
            criteria.append({"criterion": crit, "check": None, "ok": False, "note": "no automated check maps to this"})
    passed = all(ok for ok, _ in checks.values()) and all(c["ok"] for c in criteria)
    status = "SUCCESS" if passed else "FAILED"
    report = ["Checks:"] + [f"[{'PASS' if ok else 'FAIL'}] {k}: {note}" for k, (ok, note) in checks.items()]
    report += ["", "Acceptance criteria:"] + [f"[{'PASS' if c['ok'] else 'FAIL'}] {c['criterion']} — {c['note']}"
                                             for c in criteria]
    report += ["", f"Quality gate: {status}. Final decision belongs to a human approver; nothing is merged."]
    ctx.evidence("diff", f"Final diff {wf['base_commit'][:10]}..{head[:10]} (test + fix)",
                 ctx.git.out(ctx.worktree, "diff", f"{wf['base_commit']}..HEAD"))
    ctx.evidence("quality_gate", f"Quality gate — {status}", "\n".join(report), status=status, commit=head)
    out = {"status": status, "commit": head, "iterations": len(its),
           "checks": {k: {"ok": ok, "note": note} for k, (ok, note) in checks.items()}, "criteria": criteria,
           "diversity": reviewers_mod.diversity(final_reviews) if final_reviews else None}
    if not passed:
        failed = [k for k, (ok, _) in checks.items() if not ok] + [c["criterion"] for c in criteria if not c["ok"]]
        raise PermanentError(f"quality gate failed: {', '.join(failed)}")
    return out


