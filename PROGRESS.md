# System Factory v2 progress

**2026-12-21 · Branch `v2-development` · Base `458d50bce4a64fabbba17f7927fb7be6796f25db`**

The canonical repository is [Whitesun123/system-factory](https://github.com/Whitesun123/system-factory). All discovery and scaffold files are local additions. Existing tracked v1 code, root README, history, CI and historical results are preserved. No commit, push or publication.

## P0 · Complete

- Inspected orchestration, state and storage, agents, evidence, approval, isolation, budgets, cancellation, recovery, CLI, FastAPI, frontend, CI, tests, historical examples, evaluation code and recorded outcomes. See [current state](docs/v2/CURRENT_STATE.md).
- Inspected the installed Windows Basalt 0.10.0 documentation, schema, flags, model guides and server definitions. No active Windows deployment configuration was established. No inference, server startup, model load or evaluation run occurred. See [provider strategy](docs/v2/PROVIDER_STRATEGY.md).
- Recorded [architecture](docs/v2/ARCHITECTURE.md), [roadmap](docs/v2/ROADMAP.md), [decisions](docs/v2/DECISIONS.md), [UI specification](docs/v2/UI_SPECIFICATION.md) and [test strategy](docs/v2/TEST_STRATEGY.md).

## P1 · Scaffold complete

- Added [shared values](systemfactory/v2/contracts.py), [configuration model](systemfactory/v2/config/schema.py), [generated JSON Schema](systemfactory/v2/config/workflow.schema.json) and [simulation example](systemfactory/v2/config/simulation.example.json).
- Added protocol modules for providers, routing, resources, controller operations, agents, evidence, API projections and evaluation. Added [pytest fixtures](tests/v2/conftest.py) and a [dashboard boundary](dashboard/README.md).
- The package is disconnected from v1. The schema validates structure and selected cross-field relationships. No loader, runtime enforcement, adapter implementation, scheduler, new routes, UI build, migration or new benchmark is present. No new test cases were added.
- [Handoff](HANDOFF.md), [implementation plan](IMPLEMENTATION_PLAN.md) and [backlog](TASKS.md) are ready for implementation work.

## M1 · Safety and parity · Complete 2026-12-21

Scope: effective policy, execution trust, oracle isolation, genuine reproduction and worktree ownership. No commit, push, model load, inference or network call to a provider. Decisions D14–D18 and the model-strategy proposals D19–D23 are in [DECISIONS](docs/v2/DECISIONS.md).

| Task | Implementation | Evidence |
|---|---|---|
| M1.1 | [Characterization](tests/v2/test_m1_characterization.py) across CLI, HTTP API and Python. | Ten cases were first run green against unmodified v1 code (10 passed, 34.7 s). They confirmed the discovery findings: coder `gpt-9` silently ran simulated repair to `awaiting_approval`; runtime `simulated` with coder `ollama` made `real-local` calls; runtime `ollama` accepted `execution=local`, `require_isolation=False` and simulated top-up; a non-sample issue example ran as `local (process)`. The four unsafe cases were then flipped in the same change and keep the baseline observation in their docstrings. |
| M1.2 | [policy.py](systemfactory/v2/control/policy.py) called by `Orchestrator.submit`; record stored as `options.policy` plus an event; `coding` and `StepContext.backend` re-check. Pydantic declared in `requirements.txt` and `pyproject.toml`. `python -m systemfactory.v2.config [--check]` regenerates the schema. | [Policy tests](tests/v2/test_policy.py) (34) and [schema tests](tests/v2/test_config_schema.py) (30): unknown or contradictory runtime/coder/reviewer/option combinations, duplicate reviewers, top-up rules, trust, labels, identical decisions for identical inputs; JSON parsing, cross-field rules, structural rejections, committed schema byte-identical to the model. |
| M1.3 | [oracle.py](systemfactory/oracle.py) used by `evaluation/harness.py` and `scripts/real_demo.py` (container required). Git helper disables repository hooks, fsmonitor and external diff/textconv; repositories whose local configuration is outside an allowlist are refused at submit and at the workspace step. | [Isolation tests](tests/v2/test_m1_isolation.py): oracle refuses process backends before executing, three-valued outcomes, sentinel against early exit, oracle inside the container as UID 65534 in `/work`. Negative controls on this machine: without the change a repository `pre-commit` hook ran on the host and `git diff` ran a configured `diff.external`; with it neither ran. Full container suite executed with Docker 29.6.1 and image `systemfactory-sandbox:1`: all 9 previously skipped container tests passed. |
| M1.4 | [reproduction.py](systemfactory/reproduction.py) classifies the base run; `reproduce` blocks on inconclusive evidence; the record (node, example, failure kind, signature, test blob) is carried to the gate, which re-checks the blob. | [Reproduction tests](tests/v2/test_m1_reproduction.py) on real pytest runs: mismatch, target-code exception and multi-line message reproduce; missing module, broken example, syntax error, environment error, collection error, foreign failing test, timeout, exit 5/125/137 and `failed + error` are inconclusive. Baseline copy (`git archive 458d50b`): an example failing with `ModuleNotFoundError` was accepted, then coding spent 3 attempts and 33 candidates before failing. |
| M1.5 | [worktrees.py](systemfactory/worktrees.py): ownership marker in the worktree's Git admin directory, per-data-directory installation identity, `-b` instead of `-B`, intent persisted before Git effects, narrow adoption for interrupted creation and pre-M1 rows. | [Worktree tests](tests/v2/test_m1_worktrees.py): colliding branch, foreign repository, unmarked worktree on another branch, second installation and forged marker all stay untouched and block; reuse, recreation without reset and adoption work. Baseline copy: a pre-existing `sf/wf-1` was force-reset and its foreign commit left the branch; a foreign repository at the worktree path survived only because `reset --hard` failed on a missing object. |

**Independent review.** A security reviewer and a correctness reviewer examined the diff separately. No critical findings. Fixed with [regression tests](tests/v2/test_m1_review_fixes.py): the real runtime with an empty reviewer list fell back to simulated host reviewers; repository configuration could still start programs (`diff.external`, textconv, filters, includes); evidence export ran unhardened `git`; policy-less rows with a model coder could use the host backend; an oracle candidate could exit 0 early; multi-line exception messages were misparsed; partial `models` overrides lost disclosure; `runtime` and `options.runtime` could disagree; pre-M1 worktrees would block forever; an empty installation identity was permanent.

**Intentional compatibility differences.** Non-sample issues (CLI `--title`, `POST /api/issues`, other repositories) now require Docker in every mode and block with a recorded reason when it is unavailable. A host `SF_REVIEWERS` naming a real reviewer makes even built-in samples untrusted. Unknown option keys are rejected. Three existing tests that drove a scripted model double with `execution=local` now pass `trust="trusted-fixture"`; their assertions are unchanged. Workflows stored before M1 keep their recorded options.

**Open risks carried forward.**
- `submit(trust="trusted-fixture")` with a real runtime still permits host execution for Python callers; it is labelled and logged as a warning. The CLI and API cannot set it.
- Owned-branch recreation after an interrupted creation trusts the persisted intent; a host actor creating the same branch in that window would be checked out. Record and compare the branch tip in M2.
- A candidate that reads its own command line can forge the oracle sentinel. Feed the oracle through a channel the candidate cannot read before using oracles on adversarial candidates (M7). (Closed before M7: the oracle runs in a separate process and never appears in a command line.)
- The repository-configuration allowlist refuses Git LFS and other filters; registration from a clean System Factory–owned clone is the durable answer (M5.1).
- The trusted demo repository is recognised by path, not by content hash.
- Untrusted submissions without Docker are accepted and block at the first execution step instead of at submit. No submit-time probe was added, to keep submit free of Docker calls.
- Moving the repository or data directory between retries blocks a workflow (ownership compares resolved paths).
- The ablation message for features still says "simulated coding runtime" for Ollama (pre-existing, unchanged).

## M1.6 · Hardening · Complete 2026-12-21

Scope: close the two M1 risks the owner named before M2. No commit, push, model load, inference or provider call.

| Change | Implementation | Evidence |
|---|---|---|
| Model output always runs in the container | The policy refuses `trust="trusted-fixture"` when any role is a real model. `StepContext.backend` refuses a host or unisolated backend when the recorded policy *or* the options show model involvement (`context.executes_untrusted`), so edited records and pre-M1 rows cannot bypass it. `evaluation.run` accepts only `--execution docker`; `Materialised(model_generated=True)` refuses the host before creating anything. | [Hardening tests](tests/v2/test_m16_hardening.py) (59): policy refusals, backstop over edited and legacy records, evaluation refusal, simulated fixtures still allowed. |
| Oracle completion independent of candidate output | [oracle_driver.py](systemfactory/oracle_driver.py): trusted parent runs the oracle, the candidate is imported in a child process, only plain data crosses a JSON channel with request ids; candidate objects are opaque and refuse truthiness/comparison; exit codes 0/10/11/12 decide the outcome. The oracle source travels in `SF_ORACLE` (Docker `-e NAME`, value not in argv), removed before the child starts; the parent is non-dumpable. Only worktree modules are proxied. | Adversarial matrix on both the process and container backends: early `exit(0)`, forged `SF-ORACLE` lines, always-equal objects, `str` subclasses, swallowed `SystemExit`, exception subclasses, `sitecustomize`, `/proc` probing of the oracle, corrupt and out-of-order channel replies. All are scored violated, unverifiable or inconclusive, never passed. |

Independent security review of M1.6 found the oracle source readable through `/proc/1/cmdline` (fixed by the environment channel), optional stdlib modules being proxied (restricted to worktree roots), the backstop trusting the policy over options (now either), a swallowed `RecursionError` (now inconclusive) and a truthy opaque value (now refused). **Compatibility difference:** tests that drive a scripted model double now need Docker (`needs_docker`); without Docker they skip, never pass.

## M2 · Durability · Complete 2026-12-21

Scope: migrations, ownership, accounting, decision binding and evidence, on the v1 control plane. No commit, push, model load, inference, Basalt start or provider call: model traffic in tests goes to a scripted local HTTP stand-in ([fake_ollama.py](tests/v2/fake_ollama.py)) whose replies are synthetic fixtures. Docker 29.6.1 with `systemfactory-sandbox:1` was running for every run below. Decisions D24–D30, port deviations and the D19–D23 constraints are in [DECISIONS](docs/v2/DECISIONS.md).

| Task | Implementation | Evidence |
|---|---|---|
| M2.1 | [migrations.py](systemfactory/migrations.py): six numbered migrations (`PRAGMA user_version` + `schema_migrations`), each one `BEGIN IMMEDIATE` transaction after a verified backup (integrity check and row counts under one read snapshot); newer schemas refused unwritten; WAL switch retried under contention. `python -m systemfactory db status\|backup\|restore --from FILE --yes`. | [Migration tests](tests/v2/test_m21_migrations.py) (10) on a **real v1 database produced by the baseline commit 458d50b** ([fixture](tests/v2/fixtures/legacy_v1_458d50b.sql), workflows in approved, awaiting, cancelled, failed and crashed-running states): upgrade keeps every row and the approval, legacy counters become the opening balance; an injected failure rolls back to version 2 and a retry completes; a process killed with `os._exit` mid-migration (at 1 and at 4) leaves the previous version intact; restore rehearsal round-trips and keeps an aside copy; a corrupt backup is refused; concurrent first opens (40/40 stress runs) succeed. |
| M2.2 | Fenced leases: each claim increments `lease_generation`; the worker binds its lease and every store write checks owner, generation and state inside the transaction. `LeaseKeeper` renews during blocking I/O and stops 60 s past an attempt deadline. Git commit/reset persist intent, re-check the lease just before mutating and close as done/failed. After a claim, effects and reservations from earlier generations are reconciled and logged. Recovery uses lease expiry (v1 rows: heartbeat age). | [Ownership tests](tests/v2/test_m22_ownership.py) (9) and [review fixes](tests/v2/test_m2_review_fixes.py): a fenced-out worker can write nothing (seven write kinds); a stale worker finishing a step persists nothing and the new owner completes; losing the lease stops a 60 s command (host process backend, trusted sample) within 15 s; renewal across 3× TTL; reconciliation of a made commit, a lost commit and a missing worktree; a crashed v1 `running` workflow is recovered, retried (exact wall-clock delta) and completes. |
| M2.3 | [ledger.py](systemfactory/ledger.py) and the call path in [llm.py](systemfactory/llm.py): reserve before dispatch (refused before sending), settle exactly once as settled/unsent/uncertain with the call row in the same transaction, integer micro-USD, unreported usage `null` but budgeted at its reservation, malformed replies settled and counted, abortable calls on a helper thread (cancel, deadline, lease loss), retry shows the exact budget delta and never raises token or cost limits. The cloud reviewer reserves a declared upper bound before its request ([review_spend.py](systemfactory/review_spend.py)). Migration 6 makes review usage nullable. | [Accounting tests](tests/v2/test_m23_accounting.py) (19, two run workflows in Docker): idempotent settlement and conflicts, unsent/uncertain/unreported rules, rounding, opening balance, budget refusal and passed deadlines send nothing, a 20 s generation ends at the deadline, cancellation one second into a 30 s generation returns within the 4 s test bound and the server sees the disconnect, lease loss mid-generation leaves the spend for recovery, malformed coder and reviewer replies are charged once and counted, budget exhaustion escalates and a retry resets nothing. |
| M2.4 | [artifact.py](systemfactory/artifact.py): entering the gate freezes base and candidate commits, gated diff SHA-256 (diff kept as evidence), policy SHA-256, gate reference (support: draft SHA-256) and a decision version in the same transaction as the state change. Decisions re-inspect HEAD, cleanliness, diff and draft; stale proposals can be rejected, not approved; state, approval row, step and event are one transaction with a version check. API and CLI approval must name the reviewed digest; the dashboard sends the digest it shows. | [Decision tests](tests/v2/test_m24_decisions.py) (15): frozen identity, atomic record, wrong digest refused, dirty worktree / moved HEAD / edited file can be rejected but not approved, eight concurrent threads and a CLI-versus-API race yield exactly one decision, a failing decision leaves nothing half-written, support draft bound, legacy awaiting workflow frozen at decision (missing worktree → reject only), cancel-versus-decision and cancel-just-before-gate races. |
| M2.5 | Export format `system-factory-evidence` v2 ([evidence.py](systemfactory/evidence.py)): frozen artifact, decisions with digests, ledger, per-check backend and image (`name@sha256:…`), provider identity as recorded (served model, digest, URL), no provider contact at export. Redaction ([redaction.py](systemfactory/redaction.py)) at write for events and errors and on every API workflow response; evidence content stays byte-exact. | [Evidence tests](tests/v2/test_m25_evidence.py) (9): versioned manifest, gated diff identical after deleting the worktree, pre-M2 export still works, container checks record the exact image, oracle results name it, a secret in issue, prompt, reply and provider error is absent from API, events, CLI and export; exports rewrite local paths. Review fixes add bearer/basic/JSON/`sk-proj-` shapes. |

**Independent review.** A correctness reviewer and an architecture reviewer examined M2 separately. Neither found a critical issue. Fixed with [regression tests](tests/v2/test_m2_review_fixes.py) (25):
- Redaction missed `Bearer` tokens, JSON header fields and hyphenated keys.
- The call row and its settlement could commit separately.
- A reservation could leak.
- `run_workflow` without a lease shared the owner's generation (it now re-claims with a new one).
- Cancel, retry and their races with a decision were not atomic.
- A cancel arriving just before the gate was lost.
- `uncertain`→`unsent` kept the counter.
- Unreported review usage would violate a NOT NULL column.
- Paid reviewers were charged only after the call.
- Approval did not have to name the reviewed artifact.
- The digest covered a machine path.
- A too-new database had its journal mode changed before refusal.
- Restored leases were not fenced.
- Cancellation and deadlines inside a reviewer were recorded as reviewer errors.
- Images were read after the run.
- A hung attempt kept its lease forever.

**Intentional compatibility differences.** API and CLI `approve` require the reviewed digest (409 / error otherwise; `show` prints it, a 12-character prefix suffices in the CLI); two v1 tests now send it. Retry returns and logs the exact budget delta. Exports no longer contact Ollama; `environment.ollama` is replaced by recorded identity. Budget refusals happen before a call is sent and name the limit (`llm_tokens`/`cost_usd`). Events, errors and API responses redact secrets. Unreported review usage is `null`, not 0.

**Open risks carried forward.**
- *Status 2026-12-22:* the Git lock, uncertain-spend resolution, older-writer barrier, retention, Linux cancellation and `roles.py` items below were resolved in M2.1 (see the section below and the remediation report). The decision-window, configuration and M1 items remain open.
- Git effects are fenced by a lease re-check, not by a cross-process lock: a worker that loses its lease between the check and `git commit` can still commit once; reconciliation and the decision-time inspection catch it. A per-worktree OS lock is the durable fix.
- `uncertain` spend has no audited human command to resolve it; each held call counts its full bound (24,576 tokens at the default context) until settled, which can block a workflow after repeated crashes.
- Nothing stops an older System Factory process from writing to a migrated database; restore is offline by instruction only; backups have no retention policy.
- An abandoned call relies on closing the HTTP client to wake the helper thread; on Linux this was not exercised (Windows passed the disconnect test). A warning is logged if the thread survives.
- Decision re-inspection runs just before the decision transaction; a worktree change in that window is not seen (no worker owns the workflow then).
- Bounds, `num_ctx` and `keep_alive` still come from environment variables; worker concurrency defaults to 2. Both must change with the generation slot (D19, see DECISIONS constraints).
- `roles.py` (903 lines) exceeds the 800-line ceiling, as it did before M2.
- Carried from M1: owned-branch recreation trusts the persisted intent; repository-configuration allowlist (M5.1); trusted demo repository recognised by path.

## M2.1 · Independent review remediation · 2026-12-22 (M2 reopened; M3 not started)

Trigger: the independent review returned NO-GO for M3 ([review](docs/v2/M2_REVIEW.md), [readiness](docs/v2/M3_READINESS.md)). Full finding-by-finding resolution, before and after results and limitations: [M2_REMEDIATION_REPORT](docs/v2/M2_REMEDIATION_REPORT.md). Decisions D31–D40. No commit, push, publication, model load or download, inference, Basalt start or provider contact.

- **Scope.** C1–C2, H1–H10, M1–M5 and L1 from the review. Then 24 further findings (R2-01 to R2-24) from two independent reviews of the remediation and the full suite, and 11 (R3-01 to R3-11) from a focused review of those corrections: a locked database treated as damaged by restore, quadratic redaction patterns, redaction hiding code from the approver, lost barrier state after an interrupted restore, and a review ledger dead end.
- **Outcome.** Each confirmed defect has a regression test under `tests/v2/test_m2r_*.py`. Those tests fail on the pre-remediation tree, either on behaviour or on a missing API, as the report states for each. They pass now.
  - Highlights: restore is staged, held and fenced; a migrated database refuses older writers, yet the rollback copy stays usable by them.
  - Step outcomes are single transactions; takeover is explicit; Git mutations hold OS file locks.
  - Each call has one dispatch right, an audited resolution path for uncertain spend and one overrun view.
  - The HTTP transport aborts on Windows and Linux.
  - Exports read one snapshot; redaction is field-aware, linear-time, and never rewrites code expressions in what a human approves.
  - `roles.py` is split below the 800-line ceiling.
- **Remaining risks.** Linux container cases need Docker reachable from WSL, which is an owner setting. Input size is reserved from the context bound, not estimated. Operator resolutions are recorded statements. Old processes must still be stopped before an upgrade or restore. No live provider was tested.
- **Next.** The owner's independent re-review of M2.1. M3 stays closed until it passes.

## M2.2 · Final remediation · 2026-12-22

The [independent re-review](docs/v2/M2_REREVIEW.md) set six blocking rows. Another session wrote the corrections and 36 regression cases; this one reviewed them, added one transport hardening, ran the full suite and corrected the setup of one older test. Details, results and open evidence: [report](docs/v2/M2_REMEDIATION_REPORT.md#m22-final-remediation-after-the-independent-re-review). Decision D41.

## M3 · Providers, offline · 2026-12-22

- **Scope.** M3.0 to M3.4 with synthetic transports and a loopback stand-in. Decisions D42–D49.
- **Outcome.** A workflow can be submitted with a v2 configuration file (`submit --config FILE`). The coder and both reviewers then run on their configured targets through one recorded path. Adapters exist for Ollama, Basalt and generic compatible endpoints. `config check`, `config legacy` and `config discover` support setup. v1 workflows use the same dispatch path.
- **Internal reviews.** Two read-only passes (correctness, security) reported 12 defects. All are fixed, each with a regression test. The most serious: a local Ollama server can forward `cloud` models to ollama.com, so those are now refused.
- **v1 differences.** An Ollama reply without a model name, or with another one, fails the call. Ollama cloud models are refused. All local generations in one process run one at a time.
- **Not active.** Fallback, escalation, router, planner and QA models validate and are labelled `inactive:*` (M4). Cloud, paid and command adapters are refused in v2. The HTTP API and dashboard cannot submit a v2 configuration.
- **Remaining risks.** No adapter has met a live server. The v2 workflow has run end to end in its container only with scripted replies. Two worker processes can still use the GPU together. The default input bound is conservative and may block small context windows that would fit.
- **Next.** See the end of this file.

## M4.1 · Shared device slot · 2026-12-22

- **Scope.** One local generation per machine across processes and data directories, GPU and host readings, recovery after calls with an unknown end, memory floors, the residency decision. Decisions D50–D53.
- **Outcome.** Two worker processes no longer overlap on the GPU. After a crash or a cut-off call nothing is sent until the GPU is seen idle or an operator clears it (`device status`, `device release --by --reason`).
- **Model selection.** Three Basalt packs are in the ignored `models/` directory ([record](docs/v2/MODEL_SELECTION.md)). None has been loaded.
- **Remaining risks.** Windows and WSL workers do not share the slot. Without `nvidia-smi` a timed-out call needs an operator. The planner is not acted on. The behaviour with a real generating model has not been observed.

## M4.2 · Routing and fallback · 2026-12-22

- The [router](systemfactory/v2/routing/router.py) assesses complexity from known facts (target files, prior revision, reproduction test) and picks a starting target by profile. It is pure: equal inputs give equal routes.
- The coder and both reviewers use it through their [session](systemfactory/inference.py). A failure that provably never ran may move the request to a named alternative. Every switch is recorded before the next request (D55–D57).
- Fixed on the way: a new configuration field would have made earlier stored workflows unusable (D58).
- Basalt models in `models/` (git-ignored): Qwen4 removed at the owner's request; Gemma 4 12B and Muse Glimmer 1.5 30B added. Muse needs a Basalt release after 0.10.0. See the [record](docs/v2/MODEL_SELECTION.md).
- Not done: escalation, the advisory router model, swap cost, any live call or measurement.
- Full suite on Windows with Docker: 898 passed, 0 failed, 1 skipped (POSIX only). Ruff, mypy (78 files) and the schema check are clean. CI coverage gate 94%, threshold 85%; router 99%.
- Linux, in a disposable `python:3.12-slim` container because the WSL distribution did not start: the eight configuration, provider, role and routing files, 281 passed, 3 skipped (no Docker inside the container).

## M6 · Dashboard, brought forward · 2026-12-22

Scope: the owner moved the dashboard ahead of M4.3. Existing work was first saved in a local commit; everything below is uncommitted. No push, model load, model server or paid call. Decisions D59 to D66.

- **Backend:** [runs](systemfactory/v2/api/runs.py), [event stream](systemfactory/v2/api/stream.py), [conversations](systemfactory/v2/api/conversations.py), [chat](systemfactory/v2/api/chat.py), [routes](systemfactory/v2/api/routes.py), [demonstration](systemfactory/v2/api/demo.py), [streamed replies](systemfactory/v2/providers/streaming.py) and [telemetry](systemfactory/v2/resources/telemetry.py). Approval, isolation and routing rules are unchanged. Chat cannot run code or start a workflow.
- **Frontend:** [dashboard](dashboard/README.md) at `/app/`, with the classic page kept at `/`. The classic page's wrong SIMULATED label now follows the recorded policy.
- **Independent review:** a backend and a frontend reviewer. Fixed with regression tests: one oversized question blocked its conversation for good; chat errors showed local paths; reasoning without an opening tag was shown; Stop could take two minutes on Windows; a dead process still showed as generating; an answer cut off at the limit was called complete; a split character lost the answer; replays carried a LIVE badge or stood still; a double click could approve; Reject had no confirmation; late answers overwrote newer state. Fixed without a dedicated test: replays showed current hardware values unmarked, a chat answer could stay "Answering", typed text was lost when switching modes, 3D geometry leaked, and server shutdown waited 3 s.
- **Left open from the review:** a restored database whose event numbers passed the browser's is not detected by the stream (the page reloads everything on reconnect). There is no frontend lint configuration and no frontend CI job.
- **Not verified:** chat, streaming and token figures with a real model server; behaviour on Linux or without an NVIDIA GPU in a real browser. Hardware readings are not stored, so a replay has none.

## M6.5 · Activity view, then visually frozen · 2026-12-23

- One connected, brain-shaped network with a form and two colours per model, lit only by observed events (D67–D70). Final refinement: impulses run along connections and branch, bridges carry work between the hemispheres, inner connections are visible, and links follow their neurons when the model changes.
- A model is identified by provider and name everywhere, so two providers may serve one name.
- Measured at 5120x1440: 60 frames a second, about 3 points of GPU use (5 with dense detail), up to 100 MiB of VRAM, no frame while idle. Measured without inference beside it.
- The dashboard is frozen (D75). Later changes need a functional reason.

## M4.3 · Loading and switching models, offline · 2026-12-23

- System Factory can load, unload and switch the models of a Basalt server on this machine, with the operator's permission (D71–D74). Coder and reviewers take turns through the one generation slot; `models status|load|unload` does the same by hand; an idle model is unloaded after a configured time.
- Only models it loaded itself in the present run of the server are unloaded. Memory is checked before the current model is given up. A failed load sends nothing and is reported. An interrupted one is followed to its end by the next call, also after a crash.
- An independent review found eight defects, one critical: stopping a chat during a load erased the record of that load. All are fixed, each behaviour with a test except the longer slot wait and the step allowance for alternatives.
- Remaining risks: Basalt does not say who loaded a model. Another client that changes models in the instant between the last look and our request can still lose its model. An interrupted load is taken as ours for two load limits (20 minutes by default). Two processes with different configurations can still take turns at swapping.
- **Nothing ran on a real server.** The scripted server follows the source of Basalt 0.10.0. No model was loaded.

## M4.3 · First real inference session · 2026-12-23

- With the owner's authorization three models ran on a real Basalt server on this machine: loading, unloading, switching, chat, reply schemas and nearly full contexts. All figures: [report](docs/v2/FIRST_REAL_SESSION.md).
- Two sample workflows ran with coder and both reviewers on three models, with every test run in a container. Both wait for a person's approval. In the first, the reviewers' executed checks found a second defect that their verdicts had missed, and the rules sent the work back.
- Gemma 12B did not load with 65,536 tokens beside the desktop; it runs with 32,768.
- Three display defects were found and fixed, with tests, and checked live. The appearance of the dashboard is unchanged.
- Afterwards M4.3 was completed: measured RAM and load times per model (D76), load time in the router's ranking, and a stop, a server crash and idle unloading on the real server. All recovered as designed ([addendum](docs/v2/FIRST_REAL_SESSION.md#addendum-later-on-2026-12-23-interrupted-loads-and-measured-needs)).
- An independent review of these changes found one serious display fault: a replay could show a model as loaded while the previous one was still being unloaded. Each call now records when its request was sent, and the views use that time.
- For publication, trailer lines were removed from old commit messages. Every commit got a new ID; [this table](docs/history-map.json) maps the old ones, which recorded evidence still names.
- The first run of the whole v2 suite on Linux (GitHub) had 1,007 passed and 16 failed. Those tests gave the sandbox pytest's private folder, which its unprivileged user cannot read there. Product code mounts Git worktrees and was not affected; the tests now use such a folder.
- For publication the model files are replaced by [download links](models/README.md).

## Verification record

| Check | Result | Scope |
|---|---|---|
| Before scaffolding | 204 passed, 10 skipped, one warning in 394.57 s | Existing deterministic suite on Windows with Python 3.12.14 and constrained dependencies |
| With scaffold present | 204 passed, 10 skipped, one warning in 381.62 s | Same command and environment, exit code 0. Existing tests exercise v1. The new contracts do not have dedicated tests yet. |
| Schema generation | Completed | Pydantic v2 generated the local JSON Schema. Python validators remain authoritative for cross-field rules. |
| M1 characterization before changes | 10 passed in 34.69 s | New characterization cases against unmodified v1 code, Python 3.12.12 venv with constrained dependencies |
| Baseline repeat (this session) | 204 passed, 10 skipped, one warning in 296.49 s, exit 0 | Before any M1 change; same command plus `--basetemp` (the default pytest temp directory is not writable in this sandbox); CPython 3.12.12 rather than 3.12.14 |
| M1 complete | **341 passed, 1 skipped, one warning in 321.60 s, exit 0** | 213 existing cases (the 9 Docker cases now ran, Docker 29.6.1, image `systemfactory-sandbox:1`) plus 128 new v2 cases. Skipped: the POSIX process-group test on Windows. Ruff and mypy as in CI: clean. Schema check: current. |
| M1 coverage (CI gate) | 95% combined statement and branch coverage on the seven CI core files, threshold 85%, exit 0 | Same 341/1 run under coverage. New modules: oracle 100%, policy 95%, reproduction 90%, worktrees 89%. The scaffold's `schema.py` had a mypy error (reused variable type) that was fixed without behaviour change. |
| M1.6 + M2 complete (2026-12-21/22) | **488 passed, 1 skipped, one warning in 582.30 s, exit 0** | Full suite under coverage, Docker 29.6.1 running, image `systemfactory-sandbox:1`; all Docker cases executed. Skipped: the POSIX process-group test on Windows (same as M1). Warning: Starlette TestClient httpx deprecation (same as baseline). 147 more cases than M1's 341 + 1: new files M1.6 59, M2.1 10, M2.2 9, M2.3 19, M2.4 15, M2.5 9 and review fixes 25 (146), plus one case added to an existing M1 file. Two v1 tests changed for the approval-digest requirement; assertions otherwise unchanged. Ruff and mypy (55 files): clean. Schema check: current. |
| M2 coverage (CI gate) | 94% combined statement and branch coverage on the seven CI core files, threshold 85%, exit 0 | Same run. New modules: artifact 88%, evidence 94%, ledger 93%, llm 90%, migrations 92%, oracle 100%, redaction 100%, review_spend 85%. `oracle_driver.py` runs inside subprocesses and containers, so in-process coverage under-reports it (38%); its behaviour is covered by the adversarial matrix. |
| M2.1 remediation complete (2026-12-22) | **627 passed, 1 skipped, one warning in 909.81 s, exit 0** | Full suite under coverage, Docker 29.6.1, image `systemfactory-sandbox:1`; all Docker cases ran. Skipped: the POSIX process-group test on Windows. CI coverage gate 94% (threshold 85%). Ruff and mypy (59 files) clean; schema check current. Linux (WSL2) subset: 164 passed, 5 skipped (container cases: Docker is not reachable from WSL). Details: [report](docs/v2/M2_REMEDIATION_REPORT.md#validation). |
| M2.2 (2026-12-22) | 625 passed, 1 failed, 38 skipped; the failed case passes after its setup was corrected | Five parallel shards, before any M3 change. Skipped: 37 container cases (Docker could not start) and the POSIX process-group test. CI coverage gate 93% combined. |
| M7 without real models (2026-12-24) | **1193 passed, 0 failed, 2 skipped** | Full Python suite with Docker in seven parallel shards on a copy of the final code, container file apart. Skipped: the POSIX process-group and file-permission tests. 92 unit tests of the dashboard passed, and 32 browser tests passed. ruff, mypy (116 files) and the schema check are clean. Coverage was not measured. No real model run. |
| M6 complete (2026-12-24) | **1119 passed, 1 failed, 2 skipped; the failed case passes after its setup was corrected** | Full Python suite with Docker in seven parallel shards, container file apart. The failure was a test that still passed a bare configuration where a `ConfigStore` is expected; only that test file changed afterwards. Skipped: the POSIX process-group and file-permission tests. Frontend: 88 unit and 32 browser tests passed. Ruff, mypy (98 files) and the schema check are clean. Coverage was not measured. |
| M5 complete (2026-12-23) | **1095 passed, 0 failed, 1 skipped, exit 0** | Full Python suite with Docker on the final code in seven parallel shards, container file apart. Skipped: the POSIX process-group test. Frontend: 71 unit and 15 browser tests passed. Ruff, mypy (95 files) and the schema check are clean. Coverage was not measured in this run. |
| M4.3 complete, before publication (2026-12-23) | **1022 passed, 0 failed, 1 skipped, exit 0** | Full Python suite with Docker on the published files, in six parallel shards, container file apart. Skipped: the POSIX process-group test. Frontend: 71 unit and 14 browser tests passed. Ruff, mypy (95 files) and schema check clean. Coverage not measured again. |
| After the first real session (2026-12-23) | **1017 passed, 0 failed, 1 skipped, exit 0** | Full Python suite in seven parallel shards, container file apart; afterwards only two module descriptions changed. Skipped: the POSIX process-group test. Frontend: 69 unit and 14 browser tests passed. Ruff, mypy (95 files) and schema check clean. Coverage not measured again. The live session itself is in the [report](docs/v2/FIRST_REAL_SESSION.md), not in these counts. |
| M6.5 and M4.3 (2026-12-23) | **1016 passed, 0 failed, 1 skipped, exit 0** | Full Python suite on the final code in seven parallel shards, container file apart, Docker 29.6.1. Skipped: the POSIX process-group test. Core coverage 94% (gate 85%), new lifecycle modules 91–100%. Frontend: 66 unit and 14 browser tests passed. Ruff, mypy (95 files) and schema check clean. Scripted servers only. |
| M6 dashboard (2026-12-22) | **944 passed, 0 failed, 1 skipped, exit 0** | Full Python suite in ten parts, containers apart from the rest, Docker 29.6.1. Skipped: the POSIX process-group test. Core coverage 94% (gate 85%), new modules 91%. Frontend: 25 unit tests and 12 browser tests in Chrome passed. Ruff, mypy and schema check clean. Chat used scripted servers only. |
| M4.1 (2026-12-22) | **850 passed, 0 failed, 1 skipped, exit 0** | Full suite on the final code, Docker 29.6.1, five parallel shards. Skipped: the POSIX process-group test. An earlier full run had three failures from readings created at import time in the new test file, corrected there. CI coverage gate 94% combined, measured on that earlier run; afterwards only the idle threshold (15 to 25%) and the test file changed. Linux (WSL2) before those two changes: 312 passed, 5 skipped (Docker not reachable). Ruff, mypy (77 files) clean. |
| M3 with containers and Linux (2026-12-22) | **812 passed, 0 failed, 1 skipped, exit 0** | Same code as the row below, Docker 29.6.1, image `systemfactory-sandbox:1`, four parallel shards. All container cases ran, including the v2 end-to-end workflow. Skipped: the POSIX process-group test. CI coverage gate 94% combined, threshold 85%. Linux (WSL2): the ten-module subset plus `test_m22_final_spend`, `test_m3_dispatch` and `test_m3_providers`, 273 passed, 5 skipped (Docker is not reachable from WSL). |
| M3 offline (2026-12-22) | **774 passed, 0 failed, 39 skipped, exit 0** | Full suite in six parallel shards on a copy of the final code. Skipped: 38 container cases (Docker could not start) and the POSIX process-group test. CI coverage gate 93% combined, threshold 85%; `execution.py` 79% without its container paths. New v2 modules 94–100%, `coders.py` 69%. Ruff, mypy (71 files) and schema check clean. Linux subset not run (WSL2 could not start). |
| Earlier M2 run (superseded) | 486 passed, 2 failed, 1 skipped | Before the final fix: two v1 review-loop tests showed that reported spend from reviewers labelled `simulated` was no longer charged. Fixed (the label concerns honesty of labelling, not spend); the final run above includes them. |
| Documentation review | 134 local link targets resolved | File existence checked across the seven discovery documents, five handoff files and three directory guides |

Discovery baseline note (2026-12-20, before M1): the Docker Desktop Linux daemon was unreachable at discovery time. Nine container tests and one POSIX-only test were skipped. Every later row above ran with Docker available. The warning concerns Starlette TestClient's httpx integration. No inference performance, Docker integration, browser behavior or new protocol implementation has been verified.

## M5 · Projects, proposals and evidence · Complete 2026-12-23

Scope: a second registered project, planner and tester proposals, coder limits, check receipts and review inputs. Details and demonstrations are in the [report](docs/v2/M5_REPORT.md), decisions D77 to D82 in [DECISIONS](docs/v2/DECISIONS.md). No model was loaded and nothing was sent to a provider: the model replies in the tests are scripted.

**Independent review.** One reviewer read the diff and reported three high, three medium and three low findings. All were fixed with tests, except that `SF_SANDBOX_IMAGE` stays an operator setting. The high ones: an edited sample could start in the wrong project, a tester could cite a rule that the requirement does not contain, and a check could contradict the issue's example by using other quotation marks.

**Remaining risks.** No real planner or tester model has been tried. A project with its own dependencies needs its own reviewed image. The browser tests take their ports from `SF_E2E_PORT`, because Windows may reserve the default ones.

## M6 · Dashboard completed · 2026-12-24 (approved by the owner)

Scope: M6.2 and the configuration part of M6.3, decisions D83 to D87 in [DECISIONS](docs/v2/DECISIONS.md). New: narrow layouts, light and system themes, side-by-side changes, workflow filters, addresses for findings with the recorded result of their check, configuration editing, and an evaluations page with the recorded v1 report. No model was loaded and no provider was contacted.

**Independent review.** Two reviewers read the diff and reported one high, eleven medium and six low findings. All were fixed. The high one: the new approval view left out renames, mode changes and binary files. Also fixed: decisions wait until everything was read again after a reconnection, a comment written for another result is marked, saving names a model that would leave the file, and a change with withheld lines says so.

**Remaining risks.** On Windows, saving replaces the file, so special access rights set on that one file are not carried over. The live 3D views were checked in Chrome only.

## M7 · Evaluation, rollout and rollback · 2026-12-24 (built and rehearsed, no model measured)

Scope: M7.1 to M7.3, decisions D88 to D92 in [DECISIONS](docs/v2/DECISIONS.md). New: 20 frozen held-out cases and two held-out tasks, evaluation runs with receipts, rescoring without a provider, comparisons on matched trials, `python -m systemfactory evaluate`, a page that shows runs, and a rollout rehearsal. All 236 published v1 decisions come out the same, the 198 published files are unchanged, and 13 of 13 rehearsal steps hold. Details and gaps are in the [readiness report](docs/v2/M7_READINESS.md).

**Independent review.** Three reviewers reported 15 high and 26 lower findings, some of them twice. All high ones were fixed with tests. The most important: two wrong labels among the held-out cases, a way to ask real models without permission, and lost denominators when scoring an interrupted run again.

**Remaining risks.** The current models are not measured on these cases (M7.4). The cases are small and have the same author as the system. A v1 result that is still waiting at the upgrade cannot be approved by version 2.

## M8 · Cloud providers and feature work · 2026-12-24 (built, tested with scripted replies only)

Scope: M8.1 and M8.2, decisions D93 to D102 in [DECISIONS](docs/v2/DECISIONS.md). No provider was contacted, no money was spent and no model was loaded.

- **Cloud providers.** The Configuration page offers Anthropic, OpenAI, Google Gemini and Mistral. A person saves an API key in Windows Credential Manager, switches the provider on, agrees to send source code, and sets a limit for one workflow and for a month. Then its models can be chosen for each role. Every paid request is reserved at its highest possible price first.
- **Feature work.** A person starts a feature with examples that the agents see and checks that no agent sees. Both must fail on the unchanged code. The gate runs the held-back checks in a separate process.

**Verification.** 1,297 Python tests passed, 2 were skipped (POSIX only), 98 page tests and 34 browser tests passed.

**Independent review.** Four reviewers reported 27 findings, none critical. The most important: consent carried over to a newly added provider, workflows started earlier ignored a lowered limit, and held-back checks ignored cancellation. All were fixed except that disabling a pressed button moves the keyboard focus.

**Remaining risks.** Each provider still needs one small real request, with the owner's key and permission: formats, prices and model names come from their documentation of 2026-12-24. Amounts are list prices and can differ from an invoice. Chat and evaluations do not use cloud models. No real model has built a feature. A feature cannot create a new source file, and held-back checks handle plain values only.

## M9 · Desktop program for Windows · 2026-12-24 (built and rehearsed)

Scope: M9.1 to M9.3 and the strategy part of M9.4, decisions D103 to D108 in [DECISIONS](docs/v2/DECISIONS.md), [guide](docs/v2/DESKTOP.md). New: a native window around the dashboard, a per-user installer, a portable zip, a first-start check of Git, Docker and the sandbox image, and removal of containers whose process is gone. The version is now 2.0.0b1. No model was loaded and no provider was contacted.

**Verification.** `desktop/rehearse.py` drives the built program: start, a simulated workflow, orderly closing, a crashed backend, a killed window with a container left behind, a missing data folder, a portable copy that moves, and install, update and uninstall. All 24 checks hold. 1,314 Python tests passed, 2 were skipped (POSIX only), 98 page tests and 34 browser tests passed.

**Independent review.** Two reviewers reported 6 high, 10 medium and 4 low findings, some of them twice. All were fixed, except that Windows still gives the program only four seconds at logoff. The most important: the installer could have emptied folders of the same name in a folder that belongs to something else, containers of a copy inside WSL could have been removed, and closing during a restart skipped the orderly stop. The rehearsal itself found a crash of the window when the backend ended while it was being closed.

**Remaining risks.** The files are unsigned, so SmartScreen warns. The program was tried on one computer with Windows 11 at 100% scaling; other scalings, Windows 10 and a computer without WebView2 were not tried. Building the sandbox image from the setup window was not rehearsed. There are no automatic updates.

## M7.4 · First measurement of the local models · 2026-12-24 (permitted by the owner)

Two reviewers together caught 15 to 16 of 20 wrong patches and approved 4. Whole workflows solved 6 of 9 tasks and offered nothing wrong. Details and limits: [results](docs/v2/M7_RESULTS.md). One change came from it: Reviewer B now has a context of 20,480 tokens, because the larger one did not always fit beside other programs. A bug in a project added by the steps of the new [user guide](docs/v2/USER_GUIDE.md) was also fixed with the real models.

The desktop guide named the wrong place for the copy made before a database change; corrected. The owner decided not to sign the desktop program.

**Remaining risks.** The cases are few and small. A made-up rule with a real quotation can still block a correct patch. Reviewer B can run into its output limit and end a workflow.

## M9.5 and M9.6 · Fewer programs to start · 2026-12-25 (version 2.0.0b2)

Scope: the desktop program starts and stops Basalt (D109), and offers a protection built into Windows beside Docker (D110). Both are chosen in Setup, where the use and the risk of each protection are explained. Existing setups stay with Docker. The source version and evaluations still need Docker.

**Verification.** On the final code 1,355 Python tests passed, 2 were skipped (POSIX only), 98 page tests and 34 browser tests passed. The rehearsal of the built program, with install, update and removal, holds in all 34 checks. The first automatic run on GitHub failed: its Windows Server 2025 refuses locked-in programs the device `nul`, which pytest needs. They now get a file of their own there.

**With real models.** Docker was made unreachable and three sample bugs were given to the three local models. In the final form, two rounds solved all six workflows, 171 seconds a round; all 126 test runs were locked in by Windows, 0.17 seconds each on average. Before that, one workflow of a round failed: Reviewer B found too little graphics memory. A larger reserve made it worse and three of three failed. Its context is now 16,384 tokens and its reserve 256 MiB ([model selection](docs/v2/MODEL_SELECTION.md)); a nearly full request still leaves 564 MiB free. Who already uses the local models needs both new files from `models/`, or the same two numbers in their own. The measurements of M7.4 were made with 20,480 tokens. Basalt was ready 2.9 seconds after the window opened, and closing during a request took 9.3 seconds and freed the graphics memory.

**Independent review.** Basalt: 14 findings, 2 of them high. Setup window: 9 findings, one critical: choosing an existing data folder could have changed its protection from Docker to the weaker one unnoticed. The window now shows what the folder has, and the backend refuses a change of something the person was not shown. Windows protection: 9 findings, one critical and two high, all shown by experiment. The code being checked could open threads of the process with the hidden check; both now have different identities. Links in a circle could stop the time limit, and temporary files could be hidden from the size limit. Each of these attacks is now a [test](tests/v2/test_appcontainer.py). A second review of the corrections found one medium and four low points, fixed as well.

**Remaining risks.** The Windows protection shares the Windows kernel, and code in it can read Windows' own files. A file that the code closed to everybody ends the run, and nothing more runs with this protection until an administrator has deleted it. It was tried on one computer with Windows 11. On Windows, a process that outlives Basalt's launcher ends with the window, not with the backend.

## M9.7 · Projects of one's own · 2026-12-25 (version 2.0.0b3)

Scope: decision D111. **Add project** in the page and in the File menu opens a window: choose a folder, see what would be copied, add it. The program copies the folder, runs its tests locked in and offers the copy for work. It can be updated and removed. From the source, `add-project` and `remove-project` do the same with Docker. A project may now be without tests, and files that belong to tests are never changed by a repair.

**Verification.** 1,405 Python tests passed, 2 were skipped (POSIX only), 103 page tests and 34 browser tests passed. The rehearsal of the built program holds in all 38 checks. The new window was also driven by hand-written clicks in the built program: add, update, remove. That trial is not part of the repeated rehearsal, which runs the same commands without the window. Taking a change into a folder with Windows line endings was tried and is described in the [guide](docs/v2/USER_GUIDE.md).

**Independent review.** Three reviews found 27 points, one of them high: a project whose folder was moved could not be removed in the window. Others: files that only the person's own Git ignores were copied, a project's settings could hide a change from the person who decides, and an interrupted update could block the next one or lose work done by hand in the copy. All were fixed; most have a test. The new tests found two more faults in the corrections, also fixed.

**A test corrected.** The test of the Windows protection counted all programs ever started, not those that run at the same time, which is what the limit is about. Under load some had ended and made room. The limit itself held.

**Remaining risks.** Projects that need other packages, or keep their code in `src`, cannot be added. A task still needs an example that can be run; a plain sentence is not enough (M9.8). No real model has worked on a project added this way. The person's list of ignored files for all repositories is not used.

## Next action

2026-12-25: 2.0.0b3 is released as a pre-release once the automatic tests of its commit have passed, as the owner permitted. After that: M9.8, and one small paid request for each cloud provider, each with the owner's key and permission.
