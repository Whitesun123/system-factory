# System Factory v2 independent engineering review

**22 December 2026 · NO-GO for M3.** Reopen M2. A failed support review can be skipped after a crash, an absent backup can replace a working database, and a single reservation can admit two dispatches. Linux cancellation also failed twice. These are failures of the M2 exit criteria in [ROADMAP.md](ROADMAP.md), even with the Windows suite green. See [M3 readiness](M3_READINESS.md) for the order of repairs and exit tests.

## Scope and evidence

Reviewed the working tree on `v2-development` at `458d50bce4a64fabbba17f7927fb7be6796f25db`. Before the reports there were 25 modified tracked paths, 67 untracked files and no staged changes. The implementation spans both sets. Reviewing HEAD or the tracked diff alone misses the migrations, ledger, artifact, oracle, worktree ownership, v2 contracts and most regression tests. References below are repository-relative and refer to this working tree.

I compared the [handoff](../../HANDOFF.md), [backlog](../../TASKS.md), [progress log](../../PROGRESS.md), [implementation plan](../../IMPLEMENTATION_PLAN.md), [architecture](ARCHITECTURE.md) and [D01–D30](DECISIONS.md) with the controller, execution paths, storage, clients, evaluation changes, generated schema, fixture and tests. The handoff describes the discovery baseline. The later decisions and implementation supersede portions of it.

**Critical** means a recovery operation can replace valid state or bypass a required review. **High** means ownership, execution, cost, approval or evidence guarantees fail under a specific condition. **Medium** means an operational or reporting gap with a bounded impact. **Low** covers maintenance and guidance. **Reproduced** means a deterministic test or independent probe reached the result. **Inspection** means the path is present in source. **Risk** identifies an unobserved consequence or deployment condition. Probes used disposable SQLite files, in-memory doubles and controlled interleavings. Git spies recorded commands without mutating a real branch. No inference, model loading, Basalt contact, paid calls, live benchmark or publication occurred.

## Independent verification

| Check | Result | Interpretation |
|---|---|---|
| Full Windows suite with Docker available | **488 passed, 1 skipped, 1 warning in 718.97 s**, exit 0 | CPython 3.12.14, pytest 9.1.1, httpx 0.28.1, coverage.py 7.16.2. The only skip was the POSIX process-group test at `tests/test_security_regressions.py:145`. The warning was Starlette's TestClient deprecation for httpx. The installed sandbox image ID began `sha256:cff167c3e8e1`. |
| Seven CI files, threshold 85% | **93.534% combined, displayed as 94%**, exit 0 | 1,477/1,556 statements and 418/470 branches. Branches alone were **88.94%**. The seven files exclude roles, migrations, ledger, LLM, approval artifact and export. |
| Entire configured coverage scope | **84%** combined | Includes evaluation and unimplemented protocol modules. Individual results included roles 90%, migrations 90%, ledger 93%, LLM 90%, artifact 88%, evidence 94%, review spend 85%, oracle driver 38%. The log reports migrations 92%. The WAL contention handler at lines 316–319 was unexecuted here. Subprocess execution limits driver coverage. |
| Linux isolated subset | **1 failed, 2 passed, 16 deselected** in 12.25 s | In the existing Linux image, Python 3.12.15 and httpx 0.28.1, budget refusal and deadline passed. `tests/v2/test_m23_accounting.py:188` observed zero disconnects instead of one. See H4. |
| Other checks | Schema current, `pip check` clean, `git diff --check` clean | The Git whitespace check covers tracked changes. No full Linux CI, browser, Ruff, mypy or live provider verification is claimed. |

Windows commands used temporary coverage and pytest paths. The local provider URL was set to a closed loopback port and paid inference disabled. The suite's scripted loopback HTTP server supplies synthetic replies.

```text
python -B -m coverage run -m pytest -q -rs -p no:cacheprovider --tb=short --basetemp=<fresh-temp-directory>
python -B -m coverage report --include="systemfactory/orchestrator.py,systemfactory/statemachine.py,systemfactory/loop.py,systemfactory/execution.py,systemfactory/sandbox.py,systemfactory/store.py,systemfactory/context.py" --fail-under=85
python -B -m coverage report
python -B -m systemfactory.v2.config --check
```

For the Linux check I used the existing `systemfactory-sandbox:1` image with external networking disabled, read-only source, tests and Python dependencies, and writable temporary storage. The first run invoked the selected test functions directly with a disposable Store. The POSIX grandchild timeout and HTTP deadline passed. Cancellation left the helper alive and an uncertain ledger row. I then ran pytest on `tests/v2/test_m23_accounting.py -k "cancellation_interrupts or call_ends_at_the_step_deadline or budget_refusal_sends_nothing"` with only demo repository initialization replaced by a no-op in memory. The image lacks Git and those tests create database rows directly. This reproduced the same failure. The container checks are separate from the Windows totals.

## Critical defects

### C1 · Restore accepts a missing or incompatible source — reproduced

`systemfactory/migrations.py:211–214,253–302,323–334`, `systemfactory/cli.py:72–90`, `tests/v2/test_m21_migrations.py`

Opening a missing source with SQLite's create-capable connection creates an empty database. Integrity checking accepts it, restore copies it over the destination and compares the resulting empty counts with the empty source. On a one-workflow scratch database, a nonexistent sibling file became a zero-byte file and the destination became version 0 with no user tables. The aside retained the original row, so recovery was possible. A version 7 backup was also accepted, leaving a destination the version 6 Store refuses to open. The corrupt-bytes test covers neither case.

**Correction.** Open the source in read-only, must-exist mode. Reject self-restore, empty or unrelated schemas, unsupported versions and incompatible migration histories before writing anything. Verify a staged snapshot, including required tables, identities, foreign keys and counts. Keep the verified aside until a successful reopen. Test missing, empty, wrong application, future schema, interrupted restore and a valid legacy restore. Verify the destination remains unchanged on every refusal.

### C2 · A crash can skip a failed step or strand a workflow — reproduced

`systemfactory/orchestrator.py:93–104,181–227,279–304`, `systemfactory/store.py:185–199,380–408,466–486`, `systemfactory/roles.py:726–762,855–864`

The worker selects the first pending step. Step outcome, workflow data, pipeline expansion, loop reset and the enclosing workflow transition are separate commits. Recovery only resets running steps and unfinished attempts.

* I injected a permanent checklist failure and interrupted immediately after the failed `answer_review` step was persisted. Recovery left that step failed and advanced to `awaiting_approval`. A digest-bound approval succeeded with no review reference. A human was still required. The required checklist never succeeded.
* I persisted completed triage and its data before adding the rest of the pipeline, then expired the lease. Recovery failed with `no approval step`. Manual retry produced the same error.
* Inspection also shows a queued row is visible before triage is inserted, a succeeded step can lack its corresponding workflow data, and a revision can leave only some loop steps rearmed. A closed feedback iteration can be re-entered as aggregating. These additional windows were not individually crashed.

**Correction.** Create the queue entry and first step atomically. Commit attempt completion, step, data, iteration result, next-step scheduling or terminal transition and event as one command per logical transition. Keep external I/O outside the transaction. Reconcile partial legacy states before selecting work. Require every prerequisite and its evidence at the gate. Interrupt after each boundary, recover twice and compare attempts, decisions, budget and evidence with an uninterrupted run.

## High-severity findings

### H1 · Lease expiry does not fence writes and cancellation can strand work — reproduced

`systemfactory/store.py:101–158,345–359,380–408,421–449`, `systemfactory/orchestrator.py:116–144,426–514`, `systemfactory/cli.py:188–190`

* An already expired lease passed `lease_current`, wrote an event and renewed successfully before a sweeper ran. Both validation and renewal omit expiry. Recovery also applies heartbeat age to leases that have an explicit expiry.
* Request cancellation on a running row, expire it, then recover. The result was `queued` with `cancel_requested=1`. Claims exclude it, recovery only scans running rows, and human retry excludes queued rows. A second cancel can finish it. A separate CLI-style `run_until_idle()` returned an empty list with an expired row still running.
* A lease-less `run_workflow` can reclaim a healthy worker's generation without normalizing its running step. A bound transaction checks the bound workflow, without verifying that every target row belongs to it. These are API hazards by inspection, beyond normal Worker usage.

**Correction.** Use a single ownership predicate including the target workflow, state, generation, owner and unexpired deadline. Apply it inside renewal and write transactions. Use heartbeat fallback only for legacy rows. Complete pending cancels in recovery with attempts and iterations closed. Share recovery between CLI and background workers. Restrict forced takeover to explicit recovery. Test expired-but-unswept, cancel plus crash, wrong workflow and concurrent takeover.

### H2 · Worktree ownership does not cover the whole mutation — reproduced with Git spies

`systemfactory/roles.py:94–146,282–300`, `systemfactory/worktrees.py:106–111,128–180`, `systemfactory/sandbox.py:32–33,143–152`, `systemfactory/orchestrator.py:149–179`, `systemfactory/coders.py:219–225`

A spy reclaimed ownership during `git add`. It recorded `add` under a current lease, then `commit` under a stale one. Only the database completion raised `LeaseLost`, leaving an open intent. A second spy with a valid marker and a different symbolic HEAD received `reset` and `clean` without any branch check. No real branch was changed by these probes.

The process-local lock covers creation and commit, excludes ordinary reset/clean and file writes, and cannot coordinate other processes. The reuse check in `ensure` does not protect later resets. A previous intent can authorize recreation without comparing the current branch tip. Reconciliation trusts changed HEAD plus matching message, and resumes even when an effect is ambiguous. A late mutation after inspection is possible. Decision-time inspection cannot recover discarded changes. The existing lease-loss test steals ownership **before** the last check.

**Correction.** Serialize all participating writers and recovery with a cross-process per-worktree lock outside the mutable tree. Coordinate shared ref creation separately. Under the lock revalidate lease, installation, registration, symbolic branch, recorded parent and expected tip before each destructive phase. Include edits, staging, commit, reset, clean and adoption. Reconcile commit parent, tree and scoped paths against durable intent. Block ambiguity. Test two processes paused after add, between reset and clean, and during recreation with a changed tip. Preserve foreign files and refs.

### H3 · Mixed database writers and restore can invalidate accounting and fencing — reproduced

`systemfactory/migrations.py:142–159,282–302,323–365`, `systemfactory/store.py:84–112,151–158`, `systemfactory/ledger.py:59–75`, baseline `458d50b:systemfactory/store.py`

I loaded the baseline Store from Git into memory. It wrote 20 tokens and USD 0.10 before migration. The opening balance was correct. The still-running old Store then added 70 tokens and USD 0.10. The new Store saw 90 tokens and USD 0.20 in usage, while ledger admission still counted 20 tokens and 100,000 micro-USD. A successful old read or write does not establish semantic compatibility.

In a separate probe, I backed up owner A at generation 1, recovered and claimed generation 2 under A, then restored. Restore incremented the old generation to 2. The pre-restore lease validated and renewed, and recovery found nothing. This requires an overlapping process, contrary to the offline instruction, which the implementation does not enforce.

**Correction.** Require exclusive maintenance for migration and restore and shared participation by new processes. An older executable cannot honor a newly introduced lock. Drain old processes and isolate the upgraded copy by path or enforce a versioned writer barrier. Use a fresh restore epoch or unpredictable claim token, invalidate all restored claims and reconcile external effects before reopening. Preserve matching worktrees, refs and installation identity. Reconcile post-snapshot charges and decisions before any rollback.

### H4 · Cancellation and deadlines do not cover the full request — reproduced on Linux and with a stub

`systemfactory/llm.py:86–111,133–158,169–202,257–309`, `systemfactory/context.py:80–100`, `systemfactory/coders.py:154–172,219–225`, `tests/v2/test_m23_accounting.py:151–190`

On Linux the caller abandoned a 30-second scripted request. The warning at `llm.py:197` fired, the helper remained alive and the peer observed zero disconnects after the test's additional five-second wait. The uncertain hold was correct. Windows passed this test. No conclusion about a live server stopping can be drawn from either platform.

A stub delayed metadata lookup by 100 ms and requested cancellation with a 50 ms deadline. Dispatch still occurred after both conditions, and the reply was recorded as OK. The limit is computed before reservation and lookup. Polling only runs while the helper remains alive. There is no final acceptance check before role code uses the reply. The loop deadline is absent from `call_deadline`. Reviewer discovery, SDK and command paths have separate waits.

**Correction.** Propagate the earliest workflow, loop, step and provider deadline through discovery, admission, transport and parsing. Use monotonic remaining time for local waits. Recheck cancellation, ownership and remaining time at send and before applying output. Use a cancellable transport with bounded cleanup on both platforms. Preserve known usage, discard late actions and keep unknown termination separate from client abandonment. Require the existing Linux test to pass without relaxing its assertions.

### H5 · One reservation can authorize two requests — reproduced at the recorder boundary

`systemfactory/llm.py:232–248,275–289,311–323`, `systemfactory/ledger.py:96–123,167–185`, `systemfactory/migrations.py:144–151`, `systemfactory/store.py:636–642`

Two recorder instances for one workflow, generation, step, role, iteration and attempt each allocated counter 1. I synchronized them in the metadata stub after reservation. Both dispatched, each reported 8 input and 8 output tokens, and two call rows carried the same ID. The ledger had one entry for 16 tokens against a 20-token limit. The current sequential role loop usually avoids this interleaving. The recorder itself does not enforce single dispatch.

**Correction.** Allocate a durable call ID and ordinal against the actual attempt row. Validate the entire immutable request and bound on replay. Give only one caller the right to move the reservation from pending to dispatching. Duplicate callers must observe or join that result. Enforce uniqueness for non-null call IDs and test equal and conflicting replies, retries, crashes and two simultaneous processes. A unique constraint at settlement alone is too late.

### H6 · Ambiguous calls are automatically repeated and lack an audited resolution path — reproduced

`systemfactory/roles.py:625–677`, `systemfactory/review_spend.py:18–56`, `systemfactory/orchestrator.py:149–163,268–278,381–414`, `systemfactory/ledger.py:156–198`, `systemfactory/store.py:410–419,600–613`

Two bounded synthetic reviewers each raised a timeout without usage. The normal two-attempt review policy produced **four uncertain reservations**, with both reviewers invoked twice. The review rows showed zero tokens and zero cost. A previous settled reviewer can also be rerun when its partner fails. The controller preserves the holds but does not prevent possible duplicate billed work. No real fee was incurred.

The ledger can resolve an uncertain row programmatically. There is no operator command recording actor, evidence, reason and before/after amounts. Retry leaves token and money caps unchanged, which is correct, but cannot resolve a hold. Recovery can leave only a ledger entry without model identity or a matching call record.

**Correction.** Block automatic replay of ambiguous potentially billed operations. Separate definitely unsent, answered with unknown usage, and uncertain termination. Retain the bound until evidence supports a change. Provide a version-checked, idempotent reconciliation command with an append-only event, explicit amounts and evidence reference. Keep original reservations and call links. Test concurrent conflicting resolutions, repeated recovery, retry and an independently completed partner review.

### H7 · Budget checks disagree about committed spend — reproduced and inspected

`systemfactory/ledger.py:41–75,167–206`, `systemfactory/llm.py:135–143,250–255`, `systemfactory/review_spend.py:39–56`, `systemfactory/roles.py:627–634,799–826`, `systemfactory/loop.py:453–487`, `systemfactory/context.py:102–111`

| Probe or path | Observed behavior | Required change |
|---|---|---|
| 50 reserved tokens, 90 reported input tokens, unknown output, limit 100 | Usage showed 90, committed showed 50, another 50 was admitted. A second stub reporting 50 against a 20-token reservation and limit 25 settled as OK. | Enforce actual output caps on the wire, verify input fit, preserve actual overruns and block further work. Never count less than a known component. Split input and output bounds. |
| Bounded review with 100 micro-USD reserved, known tokens and missing cost | The settlement helper converted unknown cost to zero. This exercises the adapter contract, without claiming the current SDK returned such a reply. | Keep unknown cost null and retain the bound. Validate finite, nonnegative counters and amounts at every adapter boundary. |
| Monetary conversion near integer boundaries | A limit of 0.0000009999999 USD became 1 micro-USD and a debit of 0.0000010000001 became 1. Conservative results are 0 and 2. | Parse decimal amounts exactly, floor limits and ceil debits once. Use integer amounts for every decision. |
| Green feedback after loop time and tokens exceeded | `assess_progress` returned pass. The final gate checks iterations and floating-point cost only. A separate `charge` check can catch some overruns during later tests. | Enforce all hard limits at admission and gate using one accounting view. Keep measured, reserved, uncertain and unreported amounts separate. |
| Zero paid limit with a free real reviewer | By inspection, `committed.microusd >= limit` blocks even at 0/0. The loop can also refuse revision at 0/0. This conflicts with the v2 default. | Compare the incremental bounded charge with the remaining limit. Test a complete zero-cost workflow including a revision. |

The default 24,576-token reservation assumes an output bound equal to context when none is supplied. Coder sends a seed, reviewers omit limits and the request body does not enforce that assumed output cap. Whether a particular live model would exceed it is unknown.

### H8 · Legacy rows can resolve a different panel from the one checked for isolation — reproduced at selection

`systemfactory/context.py:27–40,135–150`, `systemfactory/roles.py:605–622,726–735`, `systemfactory/config.py:30–54`, `systemfactory/v2/control/policy.py:105–125,214–246`

With a pre-M1 row containing only `runtime=simulated` and current settings naming two Ollama reviewers, the backend resolved to local while panel selection inherited the two real names. The backstop examines stored reviewers only. Policy-less simulated rows also lack proof that their issue is a trusted fixture. This is a D03/D24 gap. The probe stopped at selection. No model or generated code ran.

**Correction.** Resolve one immutable role and execution snapshot for every resume. When the original assignment or fixture provenance is missing, block for explicit migration or keep the run on its isolated original engine. Never infer fixture trust from an absent policy. Cover legacy rows with missing and empty lists under changed host settings. Preserve completed records for read-only inspection.

### H9 · Approval can accept incomplete identity — reproduced with stored rows and a Git double

`systemfactory/artifact.py:41–58,67–115`, `systemfactory/orchestrator.py:345–376`, `systemfactory/store.py:284–338`, `systemfactory/api.py:49–53,185–193`, `systemfactory/static/index.html:369–375,470–475`

A clean HEAD with a failing diff command froze the hash of empty text. The same failure on inspection matched it. Changing the stored policy after freeze was also undetected. The comparison checks the record's own digest, without recomputing the policy or requiring a complete gate reference and gate commit. The final transaction checks state and version, without checking the current stored artifact or content.

On a legacy awaiting support row, approval with `require_binding=True` and no digest succeeded as `bound=false`. The legacy freeze branch skips the binding check, throws away the content and leaves no workflow artifact. D29 allows optional binding for direct Python callers, but promises binding on CLI/API. The current legacy test verifies rejection on a missing worktree only.

**Correction.** Make failed reads explicit and refuse approval on incomplete evidence. Materialize a versioned legacy proposal and content before requesting a decision. Require the displayed digest on human surfaces. Compare the current policy, gate, candidate, branch and content references again under the decision transaction and coordinated worktree lock. Expose a stale proposal for rejection. Treat outside edits between inspection and commit as a residual risk and keep approval strictly attached to the immutable commit.

### H10 · Exports can mix states and misidentify the decision — reproduced and inspected

`systemfactory/evidence.py:106–115,126–174,184–258,311–332`, `systemfactory/artifact.py:31–38`, `systemfactory/store.py:329–336`

* I completed a decision between the first workflow read and the iteration read. One manifest contained `awaiting_approval` and an approved decision. Collection uses multiple independent connections.
* A support approval claimed “quality gate SUCCESS” while the gate file said “not reached”. The frozen draft was absent from the returned documents. Recomputing `artifact.digest` over the decision's nested artifact failed because `inspection` was added inside the hashed record. The original workflow artifact can still be checked.
* For code the frozen patch survives worktree removal, but both `final_commit` fields use live HEAD or null. Missing frozen evidence silently falls back to live or other content. `patch_sanitized` reports a transformation, without verifying the source against the frozen hash.
* Two synthetic providers serving the same alias collapsed into one entry attributed to the first. Two calls with input counts and missing output produced zero unreported calls. The raw rows retained the distinction.

**Correction.** Read all database components in one snapshot with a cursor. Derive reviewed identity from the frozen record and label any live observation separately. Verify stored content, report missing or inconsistent evidence, include the sanitized draft and checklist, and keep inspection metadata outside the canonical artifact. Export the frozen and delivered hashes. Key model summaries by provider and target identity, preserve missing fields and test both ZIP and directory exports during decisions.

## Other confirmed gaps and residual risks

| ID and severity | Evidence and scope | Recommended correction |
|---|---|---|
| M1 · Medium · Reproduction classification | `systemfactory/reproduction.py:20–26,47–73,85–117`. Real pytest runs of generated trusted fixture tests containing only `1 / 0` or `int("invalid")` were classified as reproduced. Neither entered target code. The example-frame exclusion covers only two exception types. | Require target-frame evidence for an exception and a scoped failing expectation for a mismatch. Add both direct failures to `tests/v2/test_m1_reproduction.py` alongside true target exceptions. |
| M2 · Medium · Schema drift and retention | `systemfactory/migrations.py:174–192,253–270,323–356`. A copy of the v1 fixture with only lowercase `integer` in the input token declaration reached version 6 with input still NOT NULL. The exact shipped fixture migrated successfully and its foreign-key check was clean. Backups have unique names without pruning. Concurrent opens and retries can create extra copies. Disk exhaustion is a risk, not an observed loss. | Validate layout with SQLite schema metadata and explicit postconditions. Use a corrective migration for already-upgraded variants. Enforce an operator-configurable age, count and space policy. Protect the last verified rollback set, active migration references and unresolved restore asides. Report sizes, preview deletions, verify recovery before pruning and test low disk. |
| M3 · Medium · Receipts and review retries | `systemfactory/context.py:152–178`, `systemfactory/roles.py:366–373,619–681,793–815`, `systemfactory/evidence.py:234–242`, `systemfactory/execution.py:86–146`, `scripts/real_demo.py:36–45`. Pytest rows have backend/image, direct probes lack individual receipts, and the demo drops the oracle image. Image lookup is cached while execution uses a tag. Review rows from retries are counted together and matched to checks by reviewer and iteration. Feedback has its own inspection check, so a false approval from duplicate rows alone is unproven. | Run by resolved immutable image ID. Persist artifact, attempt, role, check, requirement, backend, image and outcome per execution. Keep attempt history but count one effective inspection per distinct reviewer role and candidate. |
| M4 · Medium · Redaction and reporting | `systemfactory/cli.py:27–69`, `systemfactory/redaction.py:23–36`, `systemfactory/store.py:600–613,689–694`, `systemfactory/evidence.py:61–76`. A synthetic key in the issue title appeared in CLI detail. A structured `api_key` field with an ordinary marker survived recursive redaction. Review errors and event actors have raw write paths. The current secret test uses a benign title. | Use shared field-aware safe projections for CLI, API, logs and export. Distinguish protected original content from safe presentation. Test synthetic markers in titles, actors, nested fields, errors and both export forms. |
| M5 · Medium · Worker lifecycle | `systemfactory/orchestrator.py:477–514`. By inspection, shutdown stops polling and returns without waiting for active futures. Recovery and claim exceptions can end the polling thread, while `api.py:104–112` reports the startup flag. The live impact of a hung worker or busy database was not measured. | Drain or cooperatively stop active work, maintain leases until handoff, observe future failures, bound retries on transient store errors and report actual worker health. |
| L1 · Low · Maintenance and guidance | `systemfactory/roles.py` grew from 809 to 903 lines, above the documented 800-line ceiling. Its introduction still calls all roles deterministic. The feature refusal at lines 421–424 is inaccurate for Ollama. `DEMO.md:84` omits the required digest. `PROGRESS.md:115` carries a discovery-era Docker statement directly below later passing results. | Extract Git effects, reproduction, panel orchestration and gate verification behind the existing role registry. Retain evaluation imports through small stable interfaces. Update examples and date the baseline notes in a separate change. |

## Architecture and remaining risk assessment

The single deterministic controller, transition tables, short SQLite transactions, isolated execution backend, independently aggregated inspections and human-only terminal decision remain sound boundaries. The M1 effective policy is the first wired v2 component. D24 closes the explicit real-role trusted-fixture override for new work. D25 moves oracle completion into a separate driver with a plain-data channel. `evaluation/run.py:63–68,92–96`, `evaluation/harness.py:51–66,112–120` and `systemfactory/oracle.py:33–59` preserve the container requirement and distinguish inconclusive execution. The tested oracle cases support those improvements. They do not certify every future candidate type.

The remaining M1 risks in [PROGRESS.md](../../PROGRESS.md) deserve separate treatment. The demo exception checks repository path and sample body, without verifying the template revision (`orchestrator.py:107–113`, `demo.py:15–24`). Pin a trusted fixture revision or use Docker. Keep the Git configuration allowlist until M5 registration can supply a controlled clone. A moved data directory should continue to block until an explicit ownership rebind. Delayed Docker refusal is fail-closed and a submit-time hint can wait for M6. Branch recreation needs H2 now.

The v2 protocols remain design boundaries. D19–D23 still need per-target limits, measured residency, deterministic routing, separate escalation and held-out verification. A two-workflow barrier probe using the default Worker reached the same synthetic transport simultaneously on both threads. This proves overlap is possible in the application, without measuring any GPU work. Hardware scheduling is M4 scope. The M3 boundary must support it from its first dispatch. See [the provider and scheduling gates](M3_READINESS.md).

## Test quality and compatibility judgment

The migration kill tests, end-to-end Docker samples, stale-owner takeover, rollback inside a decision, concurrent human decisions and offline frozen-patch checks are valuable. The old fixture contains five states but all five opening balances were zero. The separate old-writer probe tested a nonzero balance. `tests/v2/test_m22_ownership.py` mostly exercises owners after recovery. `tests/v2/test_m2_review_fixes.py` exercises pre-mutation theft and a restored generation different from the first lease. Neither covers the interleavings above. Coverage of imported protocol declarations does not establish a working adapter.

Keep the explicit Docker requirement for untrusted submissions, refusal of contradictory options, digest-bearing CLI/API approval, nullable usage and provider-free exports. These are intentional compatibility changes. Preserve historical packages and original rows. Add old-reader smoke tests, round-trip fully populated legacy records and matching Git artifacts, and reject concurrent old writers. The v1 interface and its historical data are useful compatibility targets. Shared mutable operation across versions is unsafe.

The independent probes described here were transient. They are reproducible test designs, not new committed tests. Only the two requested review documents were added to the workspace.
