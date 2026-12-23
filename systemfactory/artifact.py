"""The artifact a human decides on, frozen when the workflow reaches its approval gate (M2.4).

A code artifact pins the base commit, the candidate commit, the SHA-256 of the gated diff and of the effective policy,
and the quality-gate evidence it was gated by. A support artifact pins the SHA-256 of the drafted answer. The record's
own SHA-256 (over the canonical JSON) is the decision handle: a client may pass it to prove what its human reviewed.

At decision time the artifact is inspected again against the live worktree or draft. Anything that moved (HEAD,
uncommitted changes, a different diff, an edited draft) makes it stale: it can still be reviewed and rejected, but
it cannot be approved. Nothing here is supplied by a model: identities come from Git and the store."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .sandbox import Git
from .worktrees import current_branch

VERSION = 1
MIN_PREFIX = 12  # a human may type a digest prefix this long (48 bits) instead of all 64 hex characters
CODE_KINDS = ("bug", "feature")


class ArtifactError(Exception):
    """The artifact's identity could not be read completely (missing worktree, failing Git command, no gate
    evidence). An incomplete identity is never frozen as if it were complete (review H9)."""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


# where the artifact is kept or found, not what it is: excluded from the digest, so the digest carries no machine
# path and can be recomputed from a sanitized export (the commits and diff digest identify the content)
STORAGE_KEYS = frozenset({"sha256", "evidence_id", "decision_version", "repo", "bound"})


def digest(record: dict) -> str:
    """The artifact's identity: SHA-256 of its canonical record (without the digest and storage references)."""
    return sha256_text(canonical({k: v for k, v in record.items() if k not in STORAGE_KEYS}))


def gate_evidence(wf: dict, record: dict, evidence: list[dict]) -> tuple[dict | None, list[str]]:
    """Resolve the specific checkpoint, never a later report with the same kind."""
    row = next((e for e in evidence if e["workflow_id"] == wf["id"]
                and f"evidence:{e['id']}" == record.get("gate_ref")), None)
    if row is None:
        return None, ["the referenced gate evidence is missing"]
    if record.get("gate_sha256") != sha256_text(canonical(row)):
        return None, ["the referenced gate evidence changed or lacks a frozen digest"]
    meta = row["data"] or {}
    if record["kind"] in CODE_KINDS:
        gate = wf["data"].get("quality_gate") or {}
        valid = (row["kind"] == row["step"] == "quality_gate"
                 and meta.get("status") == gate.get("status") == record.get("gate_status") == "SUCCESS"
                 and meta.get("commit") == gate.get("commit") == record.get("gate_commit")
                 == record.get("candidate_commit"))
    else:
        checklist = wf["data"].get("answer_review") or {}
        valid = (row["kind"] == "review" and row["step"] == "answer_review"
                 and meta.get("verdict") == checklist.get("verdict") == "recommend_approve"
                 and meta.get("draft_sha256") == record.get("draft_sha256"))
    if not valid:
        return None, ["the gate evidence does not certify this candidate"]
    return row, []


def preserved_content(record: dict, evidence: list[dict]) -> tuple[str | None, list[str]]:
    row = next((e for e in evidence if e["id"] == record.get("evidence_id")
                and e["workflow_id"] == record.get("workflow_id") and e["kind"] == "artifact"
                and e["step"] == "approval"), None)
    if not row:
        return None, [f"the frozen artifact's content (evidence {record.get('evidence_id')}) is missing"]
    if (digest(record) != record.get("sha256") or digest(row["data"] or {}) != record.get("sha256")
            or sha256_text(row["content"]) != content_sha256(record)):
        return None, ["the stored frozen content does not match the artifact's digest"]
    return row["content"], []


def _code_state(git: Git, wf: dict) -> tuple[dict, str | None]:
    """What the worktree holds now: candidate commit, cleanliness and the gated diff text (None: unreadable)."""
    worktree = Path(wf.get("worktree") or "")
    if not wf.get("worktree") or not worktree.is_dir():
        return {"candidate_commit": None, "clean": False, "worktree": "missing"}, None
    head = git.run(worktree, "rev-parse", "HEAD", check=False)
    status = git.run(worktree, "status", "--porcelain", check=False)
    if not head.ok or not status.ok:
        return {"candidate_commit": None, "clean": False, "worktree": "unreadable"}, None
    candidate = head.output.strip()
    diff = git.run(worktree, "diff", f"{wf['base_commit']}..{candidate}", check=False)
    return {"candidate_commit": candidate, "clean": not status.output.strip(), "worktree": "present"}, \
        (diff.output if diff.ok else None)


def policy_sha256(wf: dict) -> str | None:
    policy = (wf.get("options") or {}).get("policy")
    return sha256_text(canonical(policy)) if policy is not None else None


def prerequisites(wf: dict, steps: list[dict], final_reviews: list[dict] | None = None,
                  min_reviewers: int = 2) -> list[str]:
    """Why the workflow may not be presented for approval: every earlier step must have succeeded and the check
    that gates its kind must have passed (a failed support checklist never reaches a human as approvable). For code,
    the final iteration's independent reviews are counted again from the stored rows, one per distinct reviewer, so
    a gate status recorded by an older release is not taken on trust."""
    problems = [f"step '{s['name']}' is {s['status']}" for s in steps
                if s["role"] != "human" and s["status"] != "succeeded"]  # the human gate itself is the decision
    data = wf["data"]
    if wf["kind"] in CODE_KINDS:
        if (data.get("quality_gate") or {}).get("status") != "SUCCESS":
            problems.append("the quality gate did not pass")
        if final_reviews is not None:
            distinct = {r["reviewer"] for r in final_reviews if r["verdict"] != "error"}
            if len(distinct) < min_reviewers:
                problems.append(f"only {len(distinct)} independent review(s) completed in the final iteration, "
                                f"{min_reviewers} required")
    elif wf["kind"] == "support":
        verdict = (data.get("answer_review") or {}).get("verdict")
        if verdict != "recommend_approve":
            problems.append(f"the support answer checklist did not pass (verdict: {verdict or 'none'})")
    else:
        problems.append(f"unknown work type {wf['kind']!r}")
    return problems


def _draft(wf: dict) -> tuple[str, str]:
    support = wf["data"].get("support") or {}
    text = canonical({"answer": support.get("answer"), "source": support.get("source")})
    return text, sha256_text(text)


def draft_digest(wf: dict) -> str:
    return _draft(wf)[1]


def freeze(git: Git, wf: dict, evidence: list[dict], *, frozen_at: str = "gate") -> tuple[dict, str]:
    """Build the artifact record and the content to preserve with it (the gated diff, or the draft)."""
    base = {"version": VERSION, "workflow_id": wf["id"], "kind": wf["kind"], "frozen_at": frozen_at,
            "policy_sha256": policy_sha256(wf)}
    if wf["kind"] in CODE_KINDS:
        state, diff = _code_state(git, wf)
        if state["worktree"] != "present" or not state["candidate_commit"]:
            raise ArtifactError(f"the worktree is {state['worktree']}: the candidate commit cannot be read")
        if diff is None:
            raise ArtifactError("the gated diff could not be read")
        gate = wf["data"].get("quality_gate") or {}
        record = {**base, "repo": wf["repo"], "branch": wf.get("branch"), "base_commit": wf["base_commit"],
                  "candidate_commit": state["candidate_commit"], "clean": state["clean"],
                  "diff_sha256": sha256_text(diff) if state["candidate_commit"] else None,
                  "gate_status": gate.get("status"), "gate_commit": gate.get("commit")}
        if not record["gate_commit"]:
            raise ArtifactError("there is no quality-gate evidence naming the gated commit")
        content = diff
    else:
        content, draft_sha = _draft(wf)
        record = {**base, "draft_sha256": draft_sha}
        if not (wf["data"].get("support") or {}).get("answer"):
            raise ArtifactError("there is no drafted answer with checklist evidence")
    step = "quality_gate" if wf["kind"] in CODE_KINDS else "answer_review"
    row = next((e for e in reversed(evidence) if e["step"] == step and e["workflow_id"] == wf["id"]), None)
    if not row:
        raise ArtifactError("the gate evidence is missing")
    record.update(gate_ref=f"evidence:{row['id']}", gate_sha256=sha256_text(canonical(row)))
    _, problems = gate_evidence(wf, record, [row])
    if problems:
        raise ArtifactError(problems[0])
    record["sha256"] = digest(record)
    return record, content


def inspect(git: Git, wf: dict, record: dict) -> list[str]:
    """Re-read the live identity. Returns the reasons the frozen artifact no longer matches (empty = current)."""
    problems: list[str] = []
    if record.get("sha256") != digest(record):
        problems.append("the frozen artifact record does not match its own digest")
    if record.get("incomplete"):
        problems.append(f"the artifact identity is incomplete: {record['incomplete']}")
        return problems
    if record.get("policy_sha256") != policy_sha256(wf):
        problems.append("the effective policy changed after the artifact was frozen")
    if not record.get("gate_ref"):
        problems.append("the artifact names no gate evidence")
    if record.get("kind") in CODE_KINDS:
        state, diff = _code_state(git, wf)
        frozen = record.get("candidate_commit")
        if not record.get("gate_commit"):
            problems.append("the artifact names no gated commit")
        if state["worktree"] != "present":
            problems.append(f"the worktree is {state['worktree']}; the reviewed commit cannot be verified")
            return problems
        branch = current_branch(git, Path(wf["worktree"]))
        if not branch or branch != record.get("branch") or branch != wf.get("branch"):
            problems.append(f"the checked-out branch {branch or '(detached)'} differs from the reviewed branch")
        if diff is None:
            problems.append("the diff cannot be read, so it cannot be compared with the reviewed diff")
            return problems
        if frozen is None:
            problems.append("no candidate commit was frozen")
        elif state["candidate_commit"] != frozen:
            problems.append(f"HEAD moved from the reviewed commit {frozen[:10]} to "
                            f"{(state['candidate_commit'] or '?')[:10]}")
        if not state["clean"]:
            problems.append("the worktree has uncommitted changes")
        if record.get("gate_commit") and record["gate_commit"] != frozen:
            problems.append("the quality gate verified a different commit than the one frozen for review")
        if frozen and state["candidate_commit"] == frozen and sha256_text(diff or "") != record.get("diff_sha256"):
            problems.append("the diff no longer matches the reviewed diff")
    else:
        _, draft_sha = _draft(wf)
        if draft_sha != record.get("draft_sha256"):
            problems.append("the drafted answer changed after it was reviewed")
    return problems


def incomplete(wf: dict, reason: str, *, frozen_at: str) -> dict:
    """A record for a proposal whose identity could not be read: it can be shown and rejected, never approved."""
    record = {"version": VERSION, "workflow_id": wf["id"], "kind": wf["kind"], "frozen_at": frozen_at,
              "policy_sha256": policy_sha256(wf), "incomplete": reason}
    record["sha256"] = digest(record)
    return record


def content_sha256(record: dict) -> str | None:
    """The digest the preserved content (diff or draft) must have."""
    return record.get("diff_sha256") if record.get("kind") in CODE_KINDS else record.get("draft_sha256")
