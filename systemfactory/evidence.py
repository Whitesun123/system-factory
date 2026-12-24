"""Sanitized, shareable evidence packages for a workflow.

    summary.md          human-readable account of what happened, with reproducible commands
    run-manifest.json   environment, configuration, exact models + digests, revisions, termination reason
    iterations.json     every coding/review iteration: patch, fingerprint, tests, feedback, decision
    review-findings.json every reviewer call: provider, model, real/simulated, findings, executed checks
    test-results.json   every test command that actually ran: commit, exit code, pass/fail counts
    quality-gate.json   gate checks, acceptance-criteria mapping, approvals, final state
    patch.diff          the gated diff a human decided on (frozen artifact); else the branch diff against its base
    answer.md           support work: the frozen drafted answer a human decided on
    ledger.json         every reservation and settlement of model spend (M2.3)
    ledger-resolutions.json  audited operator resolutions of uncertain spend (actor, reason, evidence, before/after)
    llm-calls.json      every model call (status, timings, tokens reported by the runtime, prompt/response)
    tool-calls.json     every coding-agent tool action and its result
    events.json         the audit log

Everything is passed through `sanitize()`: secrets are redacted and absolute local paths are rewritten
to <PROJECT>, <DATA_DIR> or <HOME>, so packages can be shared without leaking the machine layout.

Exports are versioned (EXPORT_FORMAT) and built from the store alone: they never contact a model provider, and the
gated diff comes from the frozen artifact, so a removed worktree or an offline runtime does not change what is shown.
Provider identity is what each call recorded (requested model, served model, digest), not a fresh lookup.

Every database read of one export happens in a single read transaction (`Store.snapshot`), so a decision committed
meanwhile is either entirely in the package or entirely absent (review H10). The reviewed identity comes from the
frozen record and is verified against the stored content; live observations (the worktree HEAD at export time) are
labelled as such. Missing or inconsistent frozen evidence is reported, never replaced by other content.
"""
from __future__ import annotations

import io
import json
import os
import platform
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from . import __version__
from . import artifact as artifact_mod
from . import receipts
from .config import PROJECT_ROOT
from .ledger import Ledger
from .llm import redact
from .redaction import CODE_FIELDS, secret_field

# 1: v1 packages (no format field). 2: frozen artifact, decisions, ledger, per-check image, offline provider identity.
# 3: one snapshot, verified frozen identity (reviewed vs live commit), decision inspection outside the artifact,
#    support draft and checklist, models keyed by provider and endpoint, effective reviews.
# 4: check-receipts.json, the input each review was given, the registered project.
EXPORT_FORMAT = {"name": "system-factory-evidence", "version": 4}

EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
ALLOWED_EMAILS = {"agent@systemfactory.local"}


def _path_variants(p: Path) -> list[str]:
    s = str(p.resolve())
    return sorted({s, s.replace("\\", "/"), s.replace("\\", "\\\\")}, key=len, reverse=True)


class Sanitizer:
    def __init__(self, data_dir: Path):
        self.repl = []
        for p, tag in ((data_dir, "<DATA_DIR>"), (PROJECT_ROOT, "<PROJECT>"), (Path.home(), "<HOME>")):
            for v in _path_variants(p):
                self.repl.append((re.compile(re.escape(v), re.I), tag))
        user = os.environ.get("USERNAME") or os.environ.get("USER")
        self.user = re.compile(rf"(?i)([\\/]Users[\\/]){re.escape(user)}\b") if user else None

    def text(self, s: str, *, code: bool = False) -> str:
        s = redact(s, code=code)  # code mode for diffs and program output: expressions are never rewritten
        for rx, tag in self.repl:
            s = rx.sub(tag, s)
        if self.user:
            s = self.user.sub(r"\1<USER>", s)
        return EMAIL.sub(lambda m: m.group(0) if m.group(0) in ALLOWED_EMAILS else "<email>", s)

    def __call__(self, obj, *, code: bool = False):
        if isinstance(obj, str):
            return self.text(obj, code=code)
        if isinstance(obj, dict):  # field-aware: a secret-named field is withheld whatever its value (review M4)
            return {(self.text(k) if isinstance(k, str) else k): ("<redacted>" if secret_field(k)
                                                                    and v not in (None, "")
                                                                    else self(v, code=code or k in CODE_FIELDS))
                    for k, v in obj.items()}  # keys too: a model key names its endpoint URL
        if isinstance(obj, (list, tuple)):
            return [self(v, code=code) for v in obj]
        return obj


def _worktree_git(orch, cwd, *args) -> str | None:
    """Git in a target worktree: the hardened helper (isolated config, no hooks) rather than the user's git setup."""
    try:
        res = orch.git.run(cwd, *args, check=False)
    except OSError:
        return None
    return res.output.strip() if res.ok else None


def _git(cwd, *args) -> str | None:
    """Git in System Factory's own checkout (trusted)."""
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=30)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _gpu() -> str | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _passed_check(wf: dict) -> str:
    return "the support answer checklist passed" if wf.get("kind") == "support" else "quality gate SUCCESS"


def termination(wf: dict, iterations: list[dict]) -> str:
    if wf["state"] == "approved":
        return f"approved by a human after {_passed_check(wf)}"
    if wf["state"] == "awaiting_approval":
        return f"{_passed_check(wf)}; waiting for human approval"
    if wf.get("error"):
        return wf["error"]
    if iterations and iterations[-1].get("decision_reason"):
        return iterations[-1]["decision_reason"]
    return wf["state"]


def _image_label(run: dict) -> str:
    if run.get("image"):
        return run["image"]
    if (run.get("backend") or "").startswith("local"):
        return "host interpreter"
    return "unrecorded"


def collect(orch, wf_id: int) -> dict[str, object]:
    """Build every evidence document for a workflow (unsanitized), from one consistent read of the store."""
    with orch.store.snapshot():
        return _collect(orch, wf_id)


def _decision(row: dict) -> dict:
    """A decision row with its frozen record exactly as digested and the decision-time inspection beside it. Rows
    written before M2 remediation carried the inspection inside the record: it is moved out and the record verified."""
    art = json.loads(row["artifact"]) if row.get("artifact") else None
    inspection = json.loads(row["inspection"]) if row.get("inspection") else None
    if art is not None and "inspection" in art:
        moved = art.pop("inspection")
        inspection = moved if inspection is None else inspection
    out = {k: v for k, v in row.items() if k not in ("artifact", "inspection")}
    return {**out, "artifact": art, "inspection": inspection,
            "artifact_digest_verified": None if art is None else artifact_mod.digest(art) == art.get("sha256")}


def review_view(wf: dict, evidence: list[dict], data_dir: Path) -> dict | None:
    """Verify raw stored bytes before projecting a sanitized view for the CLI and dashboard."""
    record = wf["data"].get("artifact")
    if not record:
        return None
    content, problems = artifact_mod.preserved_content(record, evidence)
    gate, errors = artifact_mod.gate_evidence(wf, record, evidence)
    clean = Sanitizer(data_dir)
    shown = clean.text(content, code=True) if content is not None else None
    return {"content": shown, "withheld_lines": (content or "").count("\n") - (shown or "").count("\n"),
            "gate": clean.text(gate["content"]) if gate else None, "problems": problems + errors}


def _collect(orch, wf_id: int) -> dict[str, object]:
    st = orch.store
    wf = st.get_workflow(wf_id)
    if wf is None:
        raise KeyError(f"workflow {wf_id} not found")
    its, reviews = st.get_iterations(wf_id), st.get_reviews(wf_id)
    calls, tools, tests = st.get_llm_calls(wf_id, with_text=True), st.get_tool_calls(wf_id), st.get_test_runs(wf_id)
    events, evidence, approvals = st.get_events(wf_id), st.get_evidence(wf_id), st.get_approvals(wf_id)
    data = wf["data"]
    head = _worktree_git(orch, wf["worktree"], "rev-parse", "HEAD") \
        if wf.get("worktree") and Path(wf["worktree"]).exists() else None
    frozen = data.get("artifact")
    gate_row = None
    problems: list[str] = []
    gated = None
    if frozen:
        gated, problems = artifact_mod.preserved_content(frozen, evidence)
        gate_row, errors = artifact_mod.gate_evidence(wf, frozen, evidence)
        problems.extend(errors)
        if frozen.get("kind") == "support" and artifact_mod.draft_digest(wf) != frozen.get("draft_sha256"):
            problems.append("the live draft differs from the frozen answer")
        if frozen.get("kind") in artifact_mod.CODE_KINDS and head:
            branch = _worktree_git(orch, wf["worktree"], "symbolic-ref", "--quiet", "--short", "HEAD")
            if branch != frozen.get("branch") or head != frozen.get("candidate_commit"):
                problems.append("the current branch or HEAD differs from the frozen proposal")
    else:
        gate_row = next((e for e in reversed(evidence) if e["kind"] == "quality_gate"), None)
    is_code = (frozen or {}).get("kind", wf.get("kind")) in artifact_mod.CODE_KINDS
    answer = None
    if frozen and frozen.get("incomplete"):
        problems.append(f"the frozen artifact is incomplete: {frozen['incomplete']}")
    if frozen and is_code:
        diff, diff_source = gated or "", (f"frozen artifact {frozen['sha256']} (decision version "
                                          f"{frozen.get('decision_version')})" if gated is not None else
                                          "MISSING: see run-manifest.json evidence_problems")
    elif frozen:
        answer, diff, diff_source = gated, "", "no diff: support work (see answer.md)"
    else:  # nothing was frozen (the workflow never reached its gate): what the branch holds, labelled as live
        diff = (_worktree_git(orch, wf["worktree"], "diff", f"{wf['base_commit']}..HEAD")
                if head and wf.get("base_commit") else None) or \
            next((e["content"] for e in reversed(evidence) if e["kind"] in ("diff", "patch")), "")
        diff_source = "worktree at export time (not a reviewed artifact)" if head else "recorded evidence"
    clean = Sanitizer(orch.settings.data_dir)
    delivered = clean.text(diff or "", code=True)
    models: dict[str, dict] = {}
    for c in calls:  # keyed by provider, endpoint and requested alias: one alias on two endpoints stays two entries
        key = f"{c['provider']}|{c.get('base_url') or '-'}|{c['model']}"
        m = models.setdefault(key, {"model": c["model"], "provider": c["provider"], "execution": c["execution"],
                                           "digest": c["model_digest"], "details": c["model_details"],
                                           "served_models": set(), "digests": set(), "base_urls": set(),
                                           "roles": set(), "calls": 0, "ok": 0, "input_tokens": 0, "output_tokens": 0,
                                           "unreported_calls": 0, "runtime_seconds": 0.0})
        m["roles"].add(c["role"])
        for key, value in (("served_models", c.get("served_model")), ("digests", c["model_digest"]),
                           ("base_urls", c.get("base_url"))):
            if value:
                m[key].add(value)
        m["unreported_calls"] += c["status"] == "ok" and (c["input_tokens"] is None or c["output_tokens"] is None)
        m["calls"] += 1
        m["ok"] += c["status"] == "ok"
        m["input_tokens"] += c["input_tokens"] or 0
        m["output_tokens"] += c["output_tokens"] or 0
        m["runtime_seconds"] += c["runtime_seconds"] or 0.0
    for m in models.values():
        for key in ("roles", "served_models", "digests", "base_urls"):
            m[key] = sorted(m[key])
    executions = sorted({c["execution"] for c in calls} | {"simulated" if r["simulated"] else r.get("execution") or "real"
                                                            for r in reviews})
    if not calls and wf["options"].get("runtime", "simulated") == "simulated":
        executions = sorted(set(executions) | {"simulated"})
    ledger = Ledger(st)
    committed = ledger.committed(wf_id)
    decisions = [_decision(a) for a in approvals]
    reviewed_commit = (frozen or {}).get("candidate_commit")
    sample = (wf.get("issue_source") or "").removeprefix("sample:").split("+")[0]
    runtime = wf["options"].get("runtime", "simulated")
    repro = ["python -m systemfactory init-demo",
             f"python -m systemfactory submit --sample {sample} --runtime {runtime}" if sample else
             "python -m systemfactory submit --title ... --body ...",
             "python -m systemfactory run", f"python -m systemfactory show {wf_id}",
             f"python -m systemfactory export {wf_id}"]
    if wf.get("branch"):
        repro.append(f"git -C <DATA_DIR>/repos/{Path(wf['repo']).name} log --oneline {wf['base_commit'][:10]}..{wf['branch']}")
    totals = {"llm_calls": len(calls), "llm_calls_ok": sum(c["status"] == "ok" for c in calls),
              "llm_calls_failed": sum(c["status"] != "ok" for c in calls),
              "input_tokens": sum(c["input_tokens"] or 0 for c in calls),
              "output_tokens": sum(c["output_tokens"] or 0 for c in calls),
              # calls whose provider reported no usage are not in the sums above (unknown, never counted as 0)
              "calls_without_reported_usage": sum(c["status"] == "ok" and (c["input_tokens"] is None or
                                                                           c["output_tokens"] is None) for c in calls),
              "inference_seconds": round(sum((c["finished_at"] or c["started_at"]) - c["started_at"] for c in calls), 2),
              "tool_calls": len(tools), "test_runs": len(tests),
              "automation_seconds": round((wf["finished_at"] or time.time()) - wf["started_at"], 2) if wf["started_at"] else None}
    manifest = {
        # Which System Factory code RAN the workflow (recorded at submission) vs. the checkout that EXPORTED it.
        "system_factory": {
            "version": __version__,
            "run": data.get("provenance") or {"source_revision": None, "note": "workflow predates provenance recording"},
            "export": {"source_revision": _git(PROJECT_ROOT, "rev-parse", "HEAD"),
                       "source_dirty": bool(_git(PROJECT_ROOT, "status", "--porcelain", "--untracked-files=normal"))},
        },
        "target_repository": {
            "project": data.get("project"),
            "note": "SHAs of the generated demo repository under <DATA_DIR>/repos; run-local identifiers, "
                    "not System Factory commits",
            "base_commit": wf.get("base_commit"), "reviewed_commit": reviewed_commit,
            "final_commit": reviewed_commit, "live_head_at_export": head,
            "live_head_note": "observed when the package was built; the decision was made on reviewed_commit",
            "branch": wf.get("branch")},
        "export_format": EXPORT_FORMAT,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "environment": {"python": sys.version.split()[0], "platform": platform.platform(), "gpu": _gpu(),
                        "provider": {"contacted_at_export": False,
                                     "note": "provider identity is taken from the recorded calls (see models)"}},
        "artifact": frozen, "patch_source": diff_source,
        "artifact_digest_verified": None if not frozen else artifact_mod.digest(frozen) == frozen.get("sha256"),
        # the frozen hash is over the stored content (verified above); the delivered hash is over the sanitized file
        "content": {"frozen_sha256": artifact_mod.content_sha256(frozen) if frozen else None,
                    "stored_content_verified": None if not frozen else gated is not None,
                    "delivered_sha256": artifact_mod.sha256_text(delivered) if diff else
                    (artifact_mod.sha256_text(clean.text(answer)) if answer is not None else None),
                    "sanitized": (delivered != (diff or "")) or (answer is not None and clean.text(answer) != answer)},
        "patch_sanitized": delivered != (diff or ""),
        "evidence_problems": problems,
        "decisions": [{k: d.get(k) for k in ("decision", "actor", "ts", "decision_version", "gate_ref", "from_state",
                                             "artifact_digest_verified")}
                      | {"artifact_sha256": (d["artifact"] or {}).get("sha256")} for d in decisions],
        "accounting": {"committed_tokens": committed.tokens, "held_for_unsettled_calls": committed.reserved_tokens,
                       "committed_microusd": committed.microusd,
                       "note": "unreported usage stays null in llm-calls.json; the budget counts its reservation"},
        "execution_backends": sorted({f"{r.get('backend') or 'unrecorded'} [{_image_label(r)}]" for r in tests}),
        "workflow": {"id": wf["id"], "issue_id": wf["issue_id"], "title": wf["issue_title"], "source": wf["issue_source"],
                     "kind": wf["kind"], "state": wf["state"], "runtime": runtime, "options": wf["options"],
                     "budget": wf["budget"], "usage": wf["usage"], "branch": wf.get("branch"),
                     "base_commit": wf.get("base_commit"), "final_commit": reviewed_commit,
                     "created_at": wf["created_at"], "started_at": wf["started_at"], "finished_at": wf["finished_at"]},
        "execution_modes": executions,
        "models": models,
        "reviewer_diversity": (data.get("review") or {}).get("diversity"),
        "iterations": len(its), "termination_reason": termination(wf, its),
        "quality_gate": (data.get("quality_gate") or {}).get("status"),
        "support_checklist": (data.get("answer_review") or {}).get("verdict"),
        "totals": totals, "reproduce": repro,
        "honesty": "Token counts are copied from the runtime's responses; nothing is estimated. Simulated "
                   "components are labelled 'simulated'. Different models on one runtime are one provider.",
    }
    agg_checks = {it["n"]: (it.get("feedback") or {}).get("checks", []) for it in its}
    effective = {}  # one effective review per reviewer and iteration: the latest finished one (review M3)
    for r in reviews:
        if r["verdict"] != "error":
            effective[(r["iteration"], r["reviewer"])] = r["id"]
    inputs = receipts.review_inputs(st, wf_id)
    review_calls = {e["data"]["review_id"]: e["data"].get("call_id") for e in evidence
                    if e["kind"] == "review" and "review_id" in (e["data"] or {})}
    review_docs = [{"iteration": r["iteration"], "reviewer": r["reviewer"], "provider": r["provider"],
                    "review_id": r["id"], "input": inputs.get(r["id"]), "call_id": review_calls.get(r["id"]), "cost_usd": r["cost_usd"],
                    "effective": effective.get((r["iteration"], r["reviewer"])) == r["id"],
                    "model": r["model"], "model_digest": r.get("model_digest"),
                    "execution": r.get("execution") or ("simulated" if r["simulated"] else "real"),
                    "simulated": r["simulated"], "verdict": r["verdict"], "summary": r["summary"],
                    "analysis": r.get("analysis"), "findings": r["findings"],
                    "checks_executed": [c for c in agg_checks.get(r["iteration"], []) if c["reviewer"] == r["reviewer"]],
                    "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"], "seconds": r["seconds"],
                    "error": r["error"], "llm_call_id": r.get("llm_call_id")} for r in reviews]
    it_docs = [{**{k: it[k] for k in ("n", "status", "base", "commit", "fingerprint", "patch", "decision",
                                     "decision_reason", "failure_signature", "blocking_count", "started_at", "finished_at")},
                "tests": {k: v for k, v in (it.get("tests") or {}).items() if k not in ("repro_output", "suite_output")},
                "feedback": it.get("feedback"),
                "llm_call_ids": [c["id"] for c in calls if c["iteration"] == it["n"]],
                "tool_calls": [t for t in tools if t["iteration"] == it["n"]]} for it in its]
    if wf.get("kind") == "support":
        verdict = (data.get("answer_review") or {}).get("verdict")
        status = "PASSED" if verdict == "recommend_approve" else ("not reached" if verdict is None else "FAILED")
    else:
        status = (data.get("quality_gate") or {}).get("status") or (
            "not reached" if wf["state"] != "failed" else "FAILED")
    gate = {"status": status, "gate_kind": "support answer checklist" if wf.get("kind") == "support" else
            "quality gate", "gate": data.get("quality_gate"), "checklist": data.get("answer_review"),
            "gate_report": gate_row["content"] if gate_row else None,
            "gate_ref": (frozen or {}).get("gate_ref"), "evidence_problems": problems,
            "escalation": data.get("escalation"), "approvals": decisions, "final_state": wf["state"],
            "termination_reason": termination(wf, its)}
    summary = _summary(wf, manifest, it_docs, review_docs, tests, gate, totals)
    docs: dict[str, object] = {
        "summary.md": summary, "run-manifest.json": manifest, "iterations.json": it_docs,
        "review-findings.json": review_docs, "test-results.json": tests, "quality-gate.json": gate,
        "patch.diff": diff or "", "llm-calls.json": calls, "tool-calls.json": tools, "events.json": events,
        "check-receipts.json": receipts.stored(st, wf_id),
        "ledger.json": ledger.entries(wf_id), "ledger-resolutions.json": ledger.resolutions(wf_id)}
    if answer is not None:
        docs["answer.md"] = answer
    return docs


def _summary(wf, manifest, its, reviews, tests, gate, totals) -> str:
    L = [f"# Evidence: workflow {wf['id']} — {wf['issue_title']}", "",
         f"- **Final state:** `{wf['state']}` — {gate['termination_reason']}",
         f"- **Runtime:** `{manifest['workflow']['runtime']}`; execution modes recorded: "
         f"{', '.join(manifest['execution_modes']) or 'none'}",
         f"- **{gate['gate_kind'].capitalize()}:** {gate['status']}",
         f"- **Iterations:** {len(its)}; LLM calls {totals['llm_calls']} ({totals['llm_calls_failed']} failed); "
         f"tokens in/out {totals['input_tokens']}/{totals['output_tokens']}; inference {totals['inference_seconds']}s; "
         f"test runs {totals['test_runs']}; automation time {totals['automation_seconds']}s",
         f"- **Reviewer diversity:** {(manifest['reviewer_diversity'] or {}).get('label', 'n/a')}",
         f"- **Decided artifact:** {(manifest['artifact'] or {}).get('sha256') or 'none frozen'}; "
         f"patch.diff from {manifest['patch_source']}"
         + (f"; **problems:** {'; '.join(manifest['evidence_problems'])}" if manifest["evidence_problems"] else ""),
         f"- **Spend committed:** {manifest['accounting']['committed_tokens']} tokens "
         f"({manifest['accounting']['held_for_unsettled_calls']} held for unsettled calls), "
         f"{manifest['accounting']['committed_microusd']} micro-USD",
         f"- **Export format:** {manifest['export_format']['name']} v{manifest['export_format']['version']}", ""]
    if manifest["models"]:
        L += ["## Models", "", "| model | provider | execution | digest | roles | calls ok/total | tokens in/out |",
              "|---|---|---|---|---|---|---|"]
        for m in manifest["models"].values():
            L.append(f"| `{m['model']}` | {m['provider']} | {m['execution']} | `{(m['digest'] or '')[:12]}` | "
                     f"{', '.join(m['roles'])} | {m['ok']}/{m['calls']} | {m['input_tokens']}/{m['output_tokens']} |")
        L.append("")
    for it in its:
        p = it["patch"] or {}
        L += [f"## Iteration {it['n']} — {it['status']}", "",
              f"- Patch: {p.get('file', '-')} — {p.get('mutation', '-')} (coder `{p.get('coder')}`"
              + (f", model `{p.get('model')}`, {p.get('turns')} turns" if p.get("model") else "") + ")",
              f"- Fingerprint `{(it['fingerprint'] or '-')[:16]}`, strategy `{p.get('strategy')}`, commit `{(it['commit'] or '-')[:10]}`",
              f"- Tests: repro {'pass' if it['tests'].get('repro_passed') else 'FAIL'}, suite "
              f"{'pass' if it['tests'].get('suite_passed') else 'FAIL'} ({it['tests'].get('suite_summary', '')})"]
        for r in [r for r in reviews if r["iteration"] == it["n"]]:
            ex = r["checks_executed"]
            L.append(f"- Reviewer **{r['reviewer']}** `{r['provider']}/{r['model']}` ({r['execution']}): **{r['verdict']}**, "
                     f"{len(r['findings'])} finding(s), {sum(1 for c in ex if c['outcome'] in ('mismatch', 'exception'))}"
                     f"/{len(ex)} executed checks failed")
        for i in (it["feedback"] or {}).get("items", []):
            L.append(f"  - `{i['id']}` [{i['severity']}] {i['location'].get('file') or ''} {i['location']['where']}: "
                     f"{i['title']} (sources: {', '.join(i['sources'])})")
        L += [f"- Decision: **{it['decision']}** — {it['decision_reason']}", ""]
    L += ["## Test commands that ran", "", "| step | iteration | purpose | exit | passed | failed | commit |",
          "|---|---|---|---|---|---|---|"]
    for t in tests:
        L.append(f"| {t['step']} | {t['iteration'] or '-'} | {t['purpose']} | {t['exit_code']} | {t['passed']} | "
                 f"{t['failed']} | `{(t['commit_sha'] or '')[:10]}` |")
    L += ["", "## Reproduce", "", "```bash", *manifest["reproduce"], "```", "",
          "_Generated by System Factory. Paths are sanitized; token counts come from the runtime._"]
    return "\n".join(L) + "\n"


def export(orch, wf_id: int, out_dir: Path | str | None = None) -> Path:
    docs = collect(orch, wf_id)
    clean = Sanitizer(orch.settings.data_dir)
    out = Path(out_dir) if out_dir else orch.settings.data_dir / "evidence" / f"wf-{wf_id}"
    out.mkdir(parents=True, exist_ok=True)
    for name, content in docs.items():
        content = clean(content, code=name.endswith(".diff"))
        text = content if isinstance(content, str) else json.dumps(content, indent=2, ensure_ascii=False, default=str)
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    return out


def export_zip(orch, wf_id: int) -> bytes:
    docs = collect(orch, wf_id)
    clean = Sanitizer(orch.settings.data_dir)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in docs.items():
            content = clean(content, code=name.endswith(".diff"))
            z.writestr(f"wf-{wf_id}/{name}", content if isinstance(content, str)
                       else json.dumps(content, indent=2, ensure_ascii=False, default=str))
    return buf.getvalue()
