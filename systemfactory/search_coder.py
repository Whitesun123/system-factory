"""The simulated coder: a deterministic search over small edits, not a language model (split out of roles.py, M5)."""
from __future__ import annotations

import time

from . import loop, repair
from .context import BlockedError, PermanentError, StepContext, TransientError
from .role_support import _targets_contents, commit_all, extract_example
from .statemachine import IT


def run(ctx: StepContext, *, n: int, prev: dict | None, fb: dict, strategy: str, base: str, probes: list[str],
        rejected: set[str], checkpoint: str) -> dict:
    """One attempt of the search. Each retry widens it by one tier."""
    wf = ctx.wf
    data = wf["data"]
    targets, test_rel = data["plan"]["target_files"], data["reproduce"]["test_path"]
    coder = wf["options"].get("coder", "simulated-repair")
    stubborn = coder == "simulated-stubborn" or wf["options"].get("coder_feedback", True) is False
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
