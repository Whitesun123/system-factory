"""Real coding agent backed by a local model (v1: Ollama; v2: the configured coder target).

The model never gets a shell. Each turn it returns exactly one JSON action, validated against a schema:

    list_files                       -> tracked files in the worktree
    read_file {path}                 -> contents of a tracked, non-.git file (size-capped)
    run_tests                        -> fixed commands: reproduction test + full suite, in the sandbox
    submit {summary, edits[]}        -> search/replace edits, applied only to the plan's target files

Submitted edits must match the current file text exactly and uniquely, must keep the file valid Python,
and must not reproduce a previously rejected patch. After a submit the reproduction test and suite run
automatically; if they fail and turns remain, the result goes back to the model for another submit.
An action that is refused again and again on the same files stops the iteration as stalled (`MAX_REPEATS`).
Every model call is an `llm_calls` row and every action is a `tool_calls` row.
"""
from __future__ import annotations

import ast
import json
import time

from . import feature, loop, proposals
from .context import BlockedError, StepContext, TransientError, role_snapshot
from .ledger import BudgetRefused
from .inference import Session, coder_session, parse_reply
from .llm import NEEDS_HUMAN, NO_REPLY, ChatResult, InvalidModelOutput, OllamaClient, ProviderError, Recorder
from .statemachine import IT
from .v2.config.load import ConfigError
from .v2.routing.context import ContextOverflow
from .v2.routing.router import TaskFacts

MAX_EDITS = 20            # per submit
MAX_EDIT_CHARS = 40_000  # of one submit's edits
MAX_TEST_RUNS = 2         # that the model asks for, per attempt; submits are always tested
MAX_REPEATS = 3           # of one refused action on the same files, over all attempts of an iteration

ACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["list_files", "read_file", "run_tests", "submit"]},
        "path": {"type": "string"},
        "summary": {"type": "string"},
        "edits": {"type": "array", "items": {
            "type": "object",
            "properties": {"file": {"type": "string"}, "search": {"type": "string"}, "replace": {"type": "string"}},
            "required": ["file", "search", "replace"]}},
    },
    "required": ["action"],
}

SYSTEM = """You are the coding agent in System Factory, an automated bug-fix pipeline.
You work on a Python repository in an isolated git worktree. You cannot run shell commands.
Reply with exactly one JSON object per turn, choosing one action:
  {"action": "list_files"}
  {"action": "read_file", "path": "<repo-relative path>"}
  {"action": "run_tests"}   (runs the reproduction test and the full test suite on the current workspace; at most 2 times)
  {"action": "submit", "summary": "<one sentence>", "edits": [{"file": "<path>", "search": "<exact current text>", "replace": "<new text>"}]}
Rules:
- You may edit ONLY these files: {targets}. Never edit tests.
- Make the smallest change that fully fixes the problem. Keep correct existing code unchanged.
- "search" must be copied exactly from the current file content (including indentation) and must occur exactly once.
- Never repeat an action that was refused; correct it first.
- After you submit, the edits are applied and the tests run automatically; you will see the result.
"""


TOO_LARGE = ("That output is too large for your context window and is not shown. Work from the files you already "
             "have, or ask for something smaller.")


def _fence(path: str, text: str) -> str:
    return f"File `{path}`:\n```python\n{text}\n```"


def build_prompt(ctx: StepContext, n: int, prev: dict | None, fb: dict, strategy: str, probes: list[str],
                 rejected_diffs: list[tuple[int, str]], use_feedback: bool) -> str:
    wf = ctx.wf
    data = wf["data"]
    targets = data["plan"]["target_files"]
    ws = ctx.workspace([])
    test_rel = data["reproduce"]["test_path"]
    base_fail = next((t for t in ctx.store.get_test_runs(ctx.wf_id)
                      if t["step"] == "reproduce" and t["purpose"] == test_rel), None)
    parts = [f"# Issue #{wf['issue_id']}: {wf['issue_title']}\n\n{wf['issue_body']}",
             "# Acceptance criteria\n" + "\n".join(f"- {c}" for c in data["requirements"].get("acceptance_criteria", [])),
             "# Files you may edit (current workspace content)\n" + "\n\n".join(_fence(f, ws.read_text(f)) for f in targets),
             ("# Acceptance test" if wf["kind"] == "feature" else "# Reproduction test") + " (must pass after your change; you may not edit it)\n" + _fence(test_rel, ws.read_text(test_rel))]
    if base_fail:
        parts.append(f"Its output on the original code (exit {base_fail['exit_code']}):\n```\n{base_fail['output_tail'][-1500:]}\n```")
    if prev is not None and use_feedback:
        parts.append(f"# This is iteration {n}. Revision of iteration {prev['n']}\n" + (
            "Your previous patch is ALREADY APPLIED in the files above; keep its correct parts and fix what the review found."
            if strategy == "build_on_previous" else
            "Your previous patch was DISCARDED because it broke tests or scope rules; the files above are the original code."))
        items = []
        for i in fb.get("items", []):
            loc = i["location"]
            items.append(f"- [{i['severity'].upper()}] {loc.get('file') or ''} {loc.get('where')}: {i['title']}\n" +
                         "".join(f"    - {f['reviewer']}: {f['detail'][:400]}\n" for f in i["findings"]) +
                         "".join(f"    - suggestion: {s[:300]}\n" for s in i["suggestions"]))
        parts.append("# Review feedback on your previous patch\n" + ("\n".join(items) or "(no findings)"))
        if probes:
            parts.append("# Checks that MUST pass after your change (doctest format: `>>>` lines, then expected output)\n" +
                         "\n".join(f"```\n{p.strip()}\n```" for p in probes))
        if rejected_diffs:
            parts.append("# Rejected patches: do NOT submit any of these again\n" +
                         "\n".join(f"Iteration {k}:\n```diff\n{d[-2500:]}\n```" for k, d in rejected_diffs))
    elif prev is not None:
        parts.append(f"# This is iteration {n}. (Feedback withheld: ablation mode `coder_feedback=false`.)")
    parts.append("Start by deciding whether you need more context; then submit your fix.")
    return "\n\n".join(parts)


def _apply_edits(current: dict[str, str], edits: list[dict], targets: list[str]) -> tuple[dict[str, str], list[str]]:
    new = dict(current)
    errors = []
    for k, e in enumerate(edits, 1):
        if not isinstance(e, dict):
            errors.append(f"edit {k}: must be an object with file, search and replace")
            continue
        f = str(e.get("file") or "").replace("\\", "/").lstrip("./")
        if f not in targets:
            errors.append(f"edit {k}: '{f}' is outside the allowed files {targets}")
            continue
        search, replace = e.get("search", ""), e.get("replace", "")
        if not isinstance(search, str) or not isinstance(replace, str):
            errors.append(f"edit {k}: search and replace must be strings")
            continue
        count = new[f].count(search) if search else 0
        if count != 1:
            errors.append(f"edit {k}: search text occurs {count} times in {f} (must be exactly once); copy it exactly")
            continue
        new[f] = new[f].replace(search, replace, 1)
    for f in targets:
        if new[f] != current[f]:
            try:
                ast.parse(new[f])
            except SyntaxError as e:
                errors.append(f"{f} would not be valid Python after the edits: {e}")
    return new, errors


class _Attempt:
    """One coding attempt: the conversation with the model, the files it may change and the limits on its actions."""

    def __init__(self, ctx: StepContext, session: Session, rec: Recorder, n: int, rejected: set[str],
                 max_turns: int, messages: list[dict]):
        data = ctx.data
        self.ctx, self.session, self.rec, self.n = ctx, session, rec, n
        self.rejected, self.max_turns, self.messages = rejected, max_turns, messages
        self.targets: list[str] = data["plan"]["target_files"]
        self.test_rel: str = data["reproduce"]["test_path"]
        self.tracked = ctx.git.out(ctx.worktree, "ls-files").splitlines()
        self.read_only, self.workspace = ctx.workspace([]), ctx.workspace(self.targets)
        self.pinned = {0, 1}  # the brief, and later every exchange that changed the files: never dropped to save context
        self.turns = self.test_runs = 0
        self.accepted: str | None = None
        self.summary = ""
        self.last_tests: dict[str, int] | None = None
        self.call_id: int | None = None
        self.started = 0.0

    def run(self) -> None:
        while self.accepted is None and self.turns < self.max_turns:
            self.ctx.check_stop()
            self.turns += 1
            reply = self._ask()
            if reply is None:
                continue
            res, call = reply
            self.call_id, self.started = call["id"], time.time()
            self.messages.append({"role": "assistant", "content": res.content or NO_REPLY})
            try:
                act = parse_reply(res)
            except InvalidModelOutput as e:
                self.rec.malformed(call, str(e))
                self._refuse("invalid", {}, str(e), res.content,
                             f"Your reply was not valid JSON ({e}). Reply with one JSON action.")
                continue
            self._act(act, call)

    def _ask(self) -> tuple[ChatResult, dict] | None:
        """The model's next reply, or None when its last request did not fit and was replaced by a note."""
        last = len(self.messages) - 1
        try:
            return self.session.ask(self.messages, schema=ACTION_SCHEMA, purpose=f"coder turn {self.turns}",
                                    seed=7 + self.ctx.attempt,  # a retry must not replay the identical conversation
                                    required=frozenset({*self.pinned, last - 1, last}))
        except NEEDS_HUMAN as e:
            raise BlockedError(f"{e}. A human must fix the model setup before the workflow can continue.") from e
        except ContextOverflow as e:
            if last in self.pinned:
                raise BlockedError(f"coder request refused: {e}") from e
            # something the model asked for, not evidence it must see
            self.messages[-1] = {"role": "user", "content": TOO_LARGE}
            self.pinned |= {last - 1, last}  # as a pair; a second overflow blocks
            self.turns -= 1  # nothing was sent
            return None
        except BudgetRefused as e:
            raise BlockedError(f"Escalated: LLM budget exhausted: {e}") from e
        except ProviderError as e:
            raise TransientError(f"coder model call failed: {e}") from e

    def _act(self, act: dict, call: dict) -> None:
        name = act.get("action")
        if name == "list_files":
            out = "\n".join(self.tracked)
            self._record("list_files", {}, True, out)
            self._tell(f"Tracked files:\n{out}")
        elif name == "read_file":
            self._read(str(act.get("path") or "").replace("\\", "/").lstrip("./"))
        elif name == "run_tests":
            self._run_tests()
        elif name == "submit":
            self._submit(act)
        else:
            self.rec.malformed(call, f"unknown action {name!r}")
            self._refuse("invalid", {"action": name}, "unknown action", act,
                         f"Unknown action {name!r}. Use list_files, read_file, run_tests or submit.")

    def _record(self, name: str, args: dict, ok: bool, result: str) -> None:
        self.ctx.store.add_tool_call(self.ctx.wf_id, self.n, self.ctx.step, "coding", name, args, ok, result,
                                     round(time.time() - self.started, 3), self.call_id)

    def _tell(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def _refuse(self, name: str, args: dict, reason: str, action: object, message: str) -> None:
        """Record a refused action and say why. The same action refused again on the same files is counted over all
        attempts of the iteration; at MAX_REPEATS the iteration is stalled and handed to a person."""
        files = loop.fingerprint({f: self.read_only.read_text(f) for f in self.targets})
        signature = proposals.digest([action, files])
        self._record(name, {**args, "refused": signature}, False, reason)
        self._tell(message)
        times = sum(t["iteration"] == self.n and t["args"].get("refused") == signature
                    for t in self.ctx.store.get_tool_calls(self.ctx.wf_id))
        if times < MAX_REPEATS:
            return
        why = f"No progress: the coder repeated the same refused action {times} times ({name}: {reason[:300]})."
        self.ctx.defer_iteration(self.n, IT.STALLED, decision="stalled", decision_reason=why)
        self.ctx.defer_data("escalation", {"iteration": self.n, "decision": "stalled", "reason": why})
        raise BlockedError(f"Escalated to a human after iteration {self.n}: {why}")

    def _read(self, path: str) -> None:
        if path not in self.tracked:
            return self._refuse("read_file", {"path": path}, "not a tracked file", ["read_file", path],
                                f"'{path}' is not a tracked file. Use list_files.")
        try:
            text = self.read_only.read_text(path)[:20000]
        except (PermissionError, OSError, UnicodeDecodeError) as e:
            return self._refuse("read_file", {"path": path}, f"refused: {e}", ["read_file", path],
                                f"'{path}' cannot be read: {e}")
        self._record("read_file", {"path": path}, True, f"{len(text)} chars")
        self._tell(_fence(path, text))

    def _run_tests(self) -> None:
        if self.test_runs >= MAX_TEST_RUNS:
            return self._refuse("run_tests", {}, f"limit of {MAX_TEST_RUNS} test runs reached", ["run_tests"],
                                "You have used all your test runs. Submit your fix; the tests then run automatically.")
        self.test_runs += 1
        r1 = self.ctx.run_pytest(self.test_rel, purpose="coder self-check: repro")
        r2 = self.ctx.run_pytest(purpose="coder self-check: suite")
        out = (f"reproduction test: exit {r1.exit_code}\n{r1.output[-1200:]}\n"
               f"full suite: exit {r2.exit_code}\n{r2.output[-1200:]}")
        self._record("run_tests", {}, r1.ok and r2.ok, out[-1500:])
        self._tell(out)

    def _submit(self, act: dict) -> None:
        edits = act.get("edits") or []
        if not isinstance(edits, list):  # malformed model output is feedback for the model, never a crash
            edits = [edits]
        current = {f: self.read_only.read_text(f) for f in self.targets}
        new, errors = self._checked(current, edits)
        if errors:
            return self._refuse("submit", {"edits": len(edits)}, "; ".join(errors), ["submit", edits],
                                "Edits NOT applied:\n- " + "\n- ".join(errors) +
                                "\nThe files are unchanged. Submit corrected edits.")
        for f in self.targets:
            if new[f] != current[f]:
                self.workspace.write_text(f, new[f])
        self.pinned |= {len(self.messages) - 1, len(self.messages)}  # this reply and the result appended below
        self.summary = str(act.get("summary") or "").strip()[:300]
        r1 = self.ctx.run_pytest(self.test_rel, purpose="post-submit check: repro")
        r2 = self.ctx.run_pytest(purpose="post-submit check: suite")
        self.last_tests = {"repro": r1.exit_code, "suite": r2.exit_code}
        fp = loop.fingerprint(new)
        self._record("submit", {"edits": len(edits), "summary": self.summary, "fingerprint": fp}, True,
                     f"applied {len(edits)} edit(s); reproduction test exit {r1.exit_code}, suite exit {r2.exit_code}")
        if (r1.ok and r2.ok) or self.turns >= self.max_turns:
            self.accepted = fp
            return
        self._tell(f"Edits applied, but tests fail.\nreproduction test (exit {r1.exit_code}):\n{r1.output[-1200:]}\n"
                   f"full suite (exit {r2.exit_code}):\n{r2.output[-1200:]}\n"
                   "The files now contain your edits. Submit further edits to fix this.")

    def _checked(self, current: dict[str, str], edits: list) -> tuple[dict[str, str], list[str]]:
        size = len(json.dumps(edits))
        if len(edits) > MAX_EDITS or size > MAX_EDIT_CHARS:
            return current, [f"{len(edits)} edits with {size} characters; at most {MAX_EDITS} edits and "
                             f"{MAX_EDIT_CHARS} characters are allowed"]
        new, errors = _apply_edits(current, edits, self.targets)
        if not edits:
            errors.append("submit contained no edits")
        if not errors and new == current:
            errors.append("the edits do not change any file")
        if not errors and loop.fingerprint(new) in self.rejected and self.turns < self.max_turns:
            errors.append("this exact patch was already rejected in an earlier iteration; address the feedback "
                          "with a different change")
        return new, errors


def _open_session(ctx: StepContext, rec: Recorder, facts: TaskFacts) -> Session:
    options = ctx.wf["options"]
    try:  # the admitted model, never the host's current one (review H8)
        return coder_session(options, rec, role_snapshot(ctx.wf).coder_model, lambda: OllamaClient(
            base_url=options.get("ollama_url"), timeout=options.get("llm_timeout")), facts)
    except ConfigError as e:
        raise BlockedError(f"the workflow's stored configuration cannot be used: {e}") from e


def run(ctx: StepContext, *, n: int, prev: dict | None, fb: dict, strategy: str, base: str, probes: list[str],
        rejected: set[str], checkpoint: str) -> dict:
    """One coding attempt with the admitted model. Returns patch metadata after committing, or raises."""
    wf = ctx.wf
    targets = wf["data"]["plan"]["target_files"]
    use_feedback = wf["options"].get("coder_feedback", True)
    max_turns = int(wf["options"].get("coder_max_turns", ctx.settings.coder_max_turns))
    if not targets:
        raise BlockedError("the plan names no target file, so there is nothing a coder may change")
    rec = ctx.recorder(n, "coding")
    session = _open_session(ctx, rec, TaskFacts(len(targets), revision=n > 1,
                                                has_example=bool(wf["data"]["reproduce"]["test_path"])))
    rejected_diffs = []
    if use_feedback:
        for it in ctx.store.get_iterations(ctx.wf_id):
            if it["n"] < n and it.get("commit") and it["fingerprint"] in rejected:
                rejected_diffs.append((it["n"], ctx.git.out(ctx.worktree, "diff", checkpoint, it["commit"], "--", *targets)))
    attempt = _Attempt(ctx, session, rec, n, rejected, max_turns, [
        {"role": "system", "content": SYSTEM.replace("{targets}", ", ".join(targets))
         + (feature.CODER_NOTE if wf["kind"] == "feature" else "")},
        {"role": "user", "content": build_prompt(ctx, n, prev, fb, strategy, probes, rejected_diffs, use_feedback)}])
    attempt.run()
    if attempt.accepted is None:
        raise TransientError(f"coder ({session.model}) did not produce an applicable patch within {max_turns} turns")
    if ctx.git.out(ctx.worktree, "status", "--porcelain", "--", *targets) == "":
        raise TransientError("coder patch left the target files unchanged")
    patch = {"strategy": strategy, "base": base,
             "addressed": [i["id"] for i in fb.get("items", [])] if use_feedback else [],
             "required_probes": len(probes) if use_feedback else 0, "feedback_given": use_feedback and prev is not None}
    return _commit(ctx, attempt, attempt.accepted, patch, fb, checkpoint)


def _commit(ctx: StepContext, attempt: _Attempt, fingerprint: str, facts: dict, fb: dict, checkpoint: str) -> dict:
    from .roles import commit_all  # local import: roles imports this module

    wf, n, summary, targets = ctx.wf, attempt.n, attempt.summary, attempt.targets
    model = attempt.session.model
    agent = f"{attempt.session.provider}/{model}"  # who answered last, after any switch
    changed = [f for f in targets if ctx.git.out(ctx.worktree, "status", "--porcelain", "--", f)]
    commit = commit_all(ctx, changed, f"fix: {wf['issue_title']} (issue #{wf['issue_id']}, iteration {n})\n\n"
                        f"Coding agent: {agent}. {summary}" +
                        (f"\nAddresses review feedback: {', '.join(i['id'] for i in fb.get('items', []))}." if fb else ""))
    diff = ctx.git.out(ctx.worktree, "diff", f"{checkpoint}..HEAD", "--", *targets)
    patch = {"file": ", ".join(changed), "mutation": summary or "(no summary)", "tier": None,
             "coder": wf["options"].get("coder", "ollama"), "model": model, **facts, "turns": attempt.turns,
             "self_check": attempt.last_tests, "skipped_rejected": 0}
    ctx.defer_iteration(n, base=facts["base"], commit=commit, fingerprint=fingerprint, patch=patch)
    ctx.evidence("patch", f"Iteration {n} patch by {agent} (cumulative vs. repro commit)", diff, iteration=n,
                 fingerprint=fingerprint, model=model, turns=attempt.turns)
    ctx.log(f"Iteration {n}: {agent} submitted a patch after {attempt.turns} turn(s): {summary}; committed {commit[:10]}")
    return {"agent": f"{agent} (real local inference)", "iteration": n, **patch, "commit": commit,
            "fingerprint": fingerprint}
