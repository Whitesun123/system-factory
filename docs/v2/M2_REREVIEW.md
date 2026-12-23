# System Factory v2 · Independent M2.1 decision

**NO-GO for M3 · 22 December 2026 · fresh verification of `v2-development` at `458d50b` plus local work**

A crash changed the result of a two-attempt support review from failed to awaiting approval. In a separate run, both reviewers completed but only one charge survived. An interrupted migration admitted a legacy review without its usage update. These violate the existing [M2 exit criteria](ROADMAP.md). The [readiness decision](M3_FINAL_READINESS.md) lists the checks required to reopen M3.

Both requested files already contained untracked reviews. This assessment supersedes their conclusions and preserves their complete text under **Earlier review** below. I used the earlier findings as test hypotheses. All results in the current sections are from this pass unless explicitly attributed.

## Scope and reproducibility

I read the [original review](M2_REVIEW.md), [prior readiness criteria](M3_READINESS.md), [remediation report](M2_REMEDIATION_REPORT.md), [decisions through D40](DECISIONS.md), [tasks](../../TASKS.md) and [progress](../../PROGRESS.md). I inspected the tracked changes and inventoried every Git-visible modified and untracked file, including the untracked implementation, v2 contracts, schemas, SQL fixture, tests and documentation. I parsed all Python inputs and traced the affected paths against the assertions. The working tree began with 30 modified paths, 85 untracked files including these two reports, and nothing staged. Git warned that the user's global ignore file was unreadable.

The input fingerprint excluding these two reports was `5a4cd61676f9fd8cdd34dd83310bb2873d76a2efc3ea117d18a5851d8617449f`. It is SHA-256 over sorted relative Git paths encoded as UTF-8, each followed by a zero byte and the binary SHA-256 of that file. Base revision was `458d50bce4a64fabbba17f7927fb7be6796f25db`. Intermediate remediation snapshots were unavailable. “Regression” below identifies behavior introduced by a remediation path. I cannot assign it to an intermediate commit.

### Independent checks

| Check | Result in this pass |
|---|---|
| Full Windows suite under coverage | **589 passed, 1 failed, 38 skipped, 1 warning** in 1,256.85 s, exit 1. Docker engine unavailable for 37 cases. The POSIX process-group test also skipped. Starlette warned about TestClient using httpx. The reported 627 passes were not reproduced here. |
| Windows failure and controlled rerun | `test_m22_ownership.py:107` took 60.08 s against a 15 s bound. A disposable child probe showed `taskkill` returned access denied in the restricted environment. Outside it, that same test and three HTTP cancellation and deadline cases **all passed in 7.40 s**. I classify the failure as environment-dependent. `sandbox.py:82–114` ignores kill failure and waits for exit, an operational risk on restricted hosts. |
| Additional Windows loopback check | A second Store cancelled after the fake server observed a POST. The recorder raised Cancelled in 0.313 s with one peer disconnect, zero surviving `sf-inference` threads and an uncertain 32-token hold. |
| Ubuntu WSL2 | The ten-module command failed before pytest with `HCS_E_HYPERV_NOT_INSTALLED`. Docker Desktop's Linux engine pipe was also absent. The earlier **164 passed, 5 skipped** and Linux disconnect result remain historical. |
| Fresh CI coverage | **92.13% combined**, 1,791/1,917 statements and 515/586 branches (87.88% branches alone). The 85% threshold passed. No rerun results were merged. |
| Existing coverage data | Reading the checkout's existing `.coverage` independently yielded **93.69% combined**, displayed as **94%**, with 1,820/1,917 statements and 525/586 branches (89.59%). This verifies the arithmetic of the saved result, without establishing its execution environment. |
| Static validation | Ruff 0.17.1 `check --no-cache .`, mypy 2.4.0 `systemfactory evaluation` with 59 files, `python -B -m systemfactory.v2.config --check` and tracked `git diff --check HEAD` passed. |

I used Python 3.12.14 with pytest 9.1.1 and coverage.py 7.16.2. The Windows command was `python -B -m coverage run -m pytest -q -rs -p no:cacheprovider --tb=short --basetemp=<fresh path>` with a separate temporary coverage file. The CI filter covers orchestrator, statemachine, loop, execution, sandbox, store and context. It excludes the ledger, migrations, transport, panel, artifact, Git effects and export. The report's description of 94% as branch coverage is inaccurate.

All probes below used disposable databases and repositories, synthetic adapters, subprocesses or in-memory doubles. No live inference, model loading, Basalt traffic, cloud call, change to host virtualization or change to production or test files. The probes were transient. File references below are relative to `systemfactory/` unless stated otherwise.

## Confirmed defects and remediation regressions

### Storage and rollback

**F1 · Critical · Incomplete restore validation remains.** In two separate v7 backups I dropped `ledger.reserved_output_tokens` or replaced `idx_llm_calls_call_id` with a nonunique index on `model`. Both restores replaced the two-workflow destination with a one-workflow snapshot. The first then failed its next reservation with a missing-column error. The second reported uniqueness flag 0. Both asides retained the two rows. `migrations.py:275–287,533–564` checks selected columns and the index name. Require complete layout and real uniqueness checks on the migrated stage, plus a rollback-only application smoke test before installation.

**F9 · High · New retention path.** A newer manual backup missing the call-ID index was refused on restore. Preview with `keep=1` still proposed deleting the older valid manual copy. I ran preview only. `migrations.py:779–834` uses physical integrity as the eligibility test. Use the same application checks as restore for retention. Keep unverified copies outside the count.

**F14 · High · New writer barrier has a gap during upgrade.** I loaded the real baseline Store from Git, added 20 tokens and USD 0.10 to the legacy fixture, then stopped a child process with `os._exit(47)` in the migration 7 pre-commit hook. At version 6, status reported a barrier but the rebuilt reviews table had zero triggers. Baseline `add_review` inserted a 7+2 token review. Baseline `add_usage` failed with `no such function: sf_writer`. After retry, the review remained and committed spend was still 20 tokens. A subsequent baseline review was refused. Rebuilding reviews drops the triggers at `migrations.py:194–216`. Only the last migration reinstalls them at `917–940`. Restore coverage of all protected tables in each transaction that rebuilds them. Check coverage per table and operation instead of testing for any trigger. This requires an overlapping older writer, which the offline operating procedure explicitly discourages.

**F19 · High · A second restore failure can clear an earlier hold.** In a legacy fixture, take a backup, change the destination title, and kill the first restore at `copied`. Maintenance was active. Rerun from the same backup and inject an exception at `copied` before verification. Neither attempt completed verification, yet Store opened on the backup title with no maintenance flag. I also reproduced flag loss following a first kill at `staged`. `migrations.py:703–712,736–747` deliberately unholds the human rollback aside, then uses that same unheld image for automatic rollback. Restore the inherited maintenance and origin when aborting a rerun. `tests/v2/test_m2r_third.py` uses invalid bytes on rerun, which are refused before the hold or rollback code runs.

**Positive control.** I restored a migrated legacy fixture from its original backup after adding nonzero usage before upgrade. Across all 12 legacy tables, original columns excluding transformed usage matched except for the expected clearing of workflow 5's crashed owner. The 30 attempts, 118 events, 36 evidence rows, six reviews and approval survived. No foreign-key violations, maintenance cleared, nullable review usage, and 390 tokens plus 212,345 micro-USD became 420 and 212,355 with a test reservation.

### Ownership, handoff and recovery

**F2 and F4 · High · Incomplete ownership checks.** Restoring a snapshot predating workflow 1 twice and reclaiming the reused ID with the same owner recreated the identical lease three times. The first lease renewed in both later databases. The epoch in `migrations.py:554–561` is absent from the identity checked in `store.py:38–41,186–197,234–242,494–508`. Bind an epoch or fresh claim nonce to all checks. Separately, with two live workflows, A's bound lease settled B's call, marked it malformed and abandoned another of B's dispatches. B gained four tokens, four micro-USD, a malformed count and an uncertain count. Compare `ledger.py:210–264` and `store.py:163–207,385–394,610–613`. Scope write targets inside the transaction. This was an internal API probe. The normal UI was not observed selecting another workflow's call.

**F15 · High · Expiry during SQLite contention.** Claim for 0.5 seconds, hold a separate `BEGIN IMMEDIATE`, start renewal in a thread, and release the lock after 0.8 seconds. While locked, `lease_current` returned false. Renewal then returned true and the lease became current again. `store.py:234–242` samples time before waiting for write access. Take the write lock first, then test expiry and set the next deadline using fresh time. Test with and without a competing claim.

**F3 · High · New release paths recreate stranded cancellations.** With cancellation committed through a second Store just before the drain release, and separately immediately before raising a reconciliation lock timeout, both runs returned queued with `cancel_requested=1`. Two stale sweeps found nothing and the next claim returned None. `orchestrator.py:140–144,197–201` and `store.py:494–499,529–543,723–727` need an atomic choice between terminal cancellation and release, plus recovery for existing flagged queue rows.

**F16 · High · Exhausted attempts can restart after a crash.** Submit the support sample with `faults={"answer_review": 2}` and the default two attempts. The control failed twice and ended failed. Interrupt immediately after the second `finish_attempt` commit, recover and run to idle twice. The step and workflow had both remained running. Attempt 3 succeeded and reached awaiting approval. A successful checklist did run on that extra attempt. The original permanent-failure skip is fixed. `orchestrator.py:270–333` grants a fresh range on every restart and commits final retryable failure separately from exhaustion. Persist the remaining automatic attempts across recovery and close the final failure atomically. Preserve deliberate human retry.

### Accounting and request lifetime

**F5 · High · New completed-review reuse loses reported spend.** Two synthetic shipping reviewers with no declared bound each reported 10 input and 5 output tokens plus 10 micro-USD. Interrupt immediately after the first real `add_review` returns, force recovery, then run to idle twice. Each reviewer ran once. Both successful rows remained. Only the second had a ledger entry. Ledger and export showed **15 tokens and 10 micro-USD instead of 30 and 20**. The synthetic reviews lacked inspection work and the workflow later blocked. `review_panel.py:77–88,125–161`, `review_spend.py:73–92` and `ledger.py:248–264` split persistence from settlement. Commit review, charge link, settlement and eligibility for reuse together. Make evidence recoverable. Preserve recorder-backed charges exactly once.

**F17 · High · A losing bounded reviewer can release the winner's hold.** In independent two-process tests, the last 10 tokens and 10 micro-USD admitted one reservation. One dispatch won for a shared ID, and conflicting resolutions produced one audit row. At the panel boundary two threads using the same lease, role, bundle and attempt both observed the reserved ID. I paused both before dispatch, let the winner enter its synthetic adapter, then released the other caller. The loser caught `AlreadyDispatched` as a generic error and settled the winner's active 10-token, 30-micro-USD reservation as unsent. The winner's 7+2 token, 15-micro-USD response hit `LedgerConflict`. Final committed spend was zero. This exercises the internal concurrent contract. The ordinary panel iterates sequentially. `review_panel.py:93–130` and `review_spend.py:77–84` must distinguish observing another dispatch from an owner proving its own call unsent. A loser must never settle or abandon the winner's entry.

**F18 · Medium · Exact-limit disagreement and unknown usage.** Settle 100,000 and 200,000 micro-USD against USD 0.30. The ledger reports no overrun. `StepContext.charge(test_runs=1)` raises because `0.30000000000000004 > 0.3` at `context.py:174–184`. Remove floating-point admission decisions. Separately, a bounded timeout without a usage object left the correct uncertain hold but wrote 0/0/USD 0 to the review. `review_panel.py:117–124` omits those keys and `store.py:894–908` defaults them to zero. Persist nulls and verify exports. The hold itself was conserved.

**F6 · High · Send and return checks remain incomplete.** A socket-free HTTP double triggered cancellation in `connect()`. Another delayed connect 70 ms against a 50 ms deadline. Both recorded one POST attempt. A separate synthetic adapter returned after 280 ms against a 200 ms workflow deadline and 10 s step timeout. The real context recorder returned the action and counted eight tokens. No file edit was attempted. `llm.py:206–238,375–403` polls after starting the sender. The final callback at `context.py:145–172` checks only the step deadline and cancellation. Recheck ownership, cancellation and remaining time after connection, immediately before sending, and after recording usage before returning actionable content. Release proven-unsent holds and preserve ambiguous ones.

### Git, approval and evidence

**F7 · High · Reset without a known prior tip.** On a disposable managed checkout I removed the expected tip from the context view and intercepted the ensuing reset to base before it ran. The correct branch and marker sufficed despite a different HEAD. `gitops.py:118–153` skips the comparison for None. `worktrees.py:164–176` checks no tip on an existing checkout. Require the recorded base for first use or a provable legacy checkpoint. Block ambiguous adoption. The lock protects participating writers and cannot exclude an external Git command.

**Positive controls.** Five three-way races between bound approval, rejection and cancellation produced one winner each with matching decision counts. A fresh approved support export gave identical sets of 13 members in ZIP and directory, matching answer, gate, patch, review, test and ledger bytes, and the correct delivered answer hash.

**F8 · High · Approval and export can disagree with the evidence.** I separately deleted and contradicted the support checklist referenced by the frozen proposal. Both full-digest approvals succeeded and both exports showed no evidence problems. Changing the live draft between inspection and `Store.decide` also succeeded. The immutable draft remained intact. A shipping checkout switched to a different branch at the same commit was approved. Appending a later unrelated gate report made the export display it without a warning. `artifact.py:46–65,131–169`, `store.py:444–464` and `evidence.py:163–204,333–337` check a populated reference or select a latest row. Resolve the specific gate by workflow, ID, kind, candidate and outcome. Verify the current stored artifact and draft in the decision transaction. Check the symbolic branch or clearly separate the approved commit from current branch readiness. The dashboard Diff tab at `static/index.html:415–417` selects latest diff or patch while its button sends the digest at lines 470–473. Render the verified frozen evidence and label sanitization. Browser behavior was inspected in source only.

## Operational limits and non-blocking improvements

* **Overlapping maintenance.** I paused restore A at staged, completed B against the same destination, wrote a workflow, then resumed A. B had cleared the flag. The intervening workflow was absent from the final database and both asides. This is a confirmed limitation outside the documented single-operator offline procedure. Use a single exclusive maintenance owner across the whole operation before permitting concurrent operators.
* **F10–F13.** Re-export to the same folder after removing frozen support content kept a stale `answer.md` there while the ZIP omitted it. Use a fresh directory or stage managed files. A real generated doctest expecting 5 for `math.sqrt(4)` after importing an unused project function still classified as reproduced. `1/0` was correctly inconclusive. Track project provenance in `reproduction.py:86–122`. Code redaction turned `+token=compute_value()` into `+token=<redacted>`. Distinguish source from environment lines. Refresh the outdated combined-bound and recorder-counter notes in D28's follow-up text. The demo oracle still drops `OracleResult.image` in `scripts/real_demo.py:36–45`. Exported checks still join by iteration and reviewer, which can attribute checks to superseded rows.
* **Assignment compatibility.** The original H8 path is repaired. In a separate submit-only probe, host Ollama reviewers under the simulated runtime produced a new mixed row without reviewer model IDs. `role_snapshot` then blocked it. A constructed legacy Ollama row with names and models but no coder adapter selected simulated repair at `context.py:65` and `roles.py:232–235`. No evidence the shipped release normally emitted the latter row. Reject contradictory or incomplete assignments early and snapshot the merged configuration in M3.1.
* **Internal accounting contract.** `Ledger.resolve` requires an audit trail. Direct `Ledger.settle` can still turn an uncertain hold into unsent with no resolution row, as existing compatibility tests expect. Separate automatic late settlement from human intervention and clarify D35. The CLI's audited command did not accept live dispatches.
* **Unverified.** Host settings prevented a fresh Linux run and live container checks. I did not repeat the optional 96-position sweep, force disk exhaustion, drive a browser or establish live model identity, server shutdown, billing, latency or residency. Closing a client socket proves only client-side interruption and the fixture's observation. Hardware and provider validation are outside this review.

## Finding-by-finding resolution matrix

“Closed” refers to the reported mechanism. “Partial” identifies a related remaining defect. M1–M5 in this table are finding IDs. The historical matrix in the preserved review below has the earlier platform results.

| Original | Current result | Basis |
|---|---|---|
| C1 | Partial | Invalid-source refusals improved. F1 and F19 leave dangerous restore paths. |
| C2 | Partial | Queue creation, permanent failure, triage and loop repair improved. F16 changes exhaustion after recovery. |
| H1 | Partial | Normal expiry, sweep and explicit takeover work. F3, F4 and F15 remain. |
| H2 | Partial | Locks, marker and known-tip checks improved. F7 omits the initial comparison. |
| H3 | Partial | Baseline writer refused after full migration. F2 and F14 expose incomplete fencing. |
| H4 | Partial | Windows blocked-read and process checks pass with permissions. F6 remains. Linux rerun unavailable. |
| H5 | Original duplicate send closed | Durable ordinals and single-winner dispatch. F17 exposes a separate settlement race. |
| H6 | Partial | Paid timeout replay blocked and manual resolution audited. Completed review reuse is unsafe at F5. |
| H7 | Partial | Split bounds, wire limit and unknown-cost holds work. F5, F17 and F18 still contradict accounting. |
| H8 | Original case closed | Stored panel, pinned named models and conservative trust. See assignment limits above. |
| H9 | Partial | Digest, content, policy, one-winner decision and legacy proposal checks improved. F8 remains. |
| H10 | Partial | One read snapshot, distinct endpoints and frozen content improved. F8, F10 and F18 remain. |
| M1 | Partial | Direct example exceptions fixed. F11 counts unrelated imports. |
| M2 | Partial | Nullable conversion works. F9 and F14 affect retention and migration integrity. |
| M3 | Partial | Pinned launch, probe receipts and distinct reviewer counting improved. Oracle image and retry attribution remain. |
| M4 | Original examples closed | Synthetic field and title protections hold. F12 affects fidelity. |
| M5 | Partial | Error handling, drain, health and restart improved. F3 remains. |
| L1 | Closed | Registry preserved, roles reduced to 492 lines, demo digest and handoff corrected. |

### Internal R2 and R3 checks

“Pass” covers the specific reported case in the available Windows tests or cited code. It does not certify external services. The tests are in `tests/v2/test_m2r_*.py` unless indicated.

| ID | Current result | ID | Current result |
|---|---|---|---|
| R2-01 | Pass for handled failure and writable release copy. F14 concerns abrupt death. | R2-13 | Pass for recording a verified reset after cleanup failure. |
| R2-02 | Pass for audited resolution on uncertain entries only. | R2-14 | Partial. Physical damage detected, F9 still possible. |
| R2-03 | Pass for reported markers. The “either export form” test reads only a directory. | R2-15 | Pass for null content normalization and settlement. |
| R2-04 | Pass for command adapter default and explicit simulation. | R2-16 | Pass for mutated arguments. F11 is separate. |
| R2-05 | Partial. Invalid reported values become null. F18 covers absent usage on error. | R2-17 | Pass for recount of distinct non-error reviewers. |
| R2-06 | Pass for a single restore holding off ordinary writes. See overlapping maintenance. | R2-18 | Pass for elapsed loop check. F18 concerns monetary checks. |
| R2-07 | Partial. Missing index refused. Wrong definition and missing split column accepted, F1. | R2-19 | Pass for restart after completed drain. |
| R2-08 | Pass for forced recovery of unreadable destination. | R2-20 | Code uses splitlines. No dedicated spaced-path regression found in cited file. |
| R2-09 | Pass for SDK retry setting and unknown price with a double. | R2-21 | Pass for missing legacy reviewer models. See new mixed rows above. |
| R2-10 | Partial. Requeues after lock wait, strands cancellation in F3. | R2-22 | Pass for tested receipt ordering and redacted event. |
| R2-11 | Pass for interrupted bounded review held without automatic replay. | R2-23 | Pass for refusal before launching unresolved image. Actual Docker unavailable. |
| R2-12 | Pass for release before any dispatch right. | R2-24 | Missing flag handled in code. Docker end-to-end rerun skipped. |

| ID | Current result |
|---|---|
| R3-01 | Pass. Locked destination distinguished from corruption under force. |
| R3-02 | Pass for timed cases. General linear complexity is unproven. |
| R3-03 | Partial. Spaced expressions preserved, compact assignment hidden in F12. |
| R3-04 | Partial. Original state restored on successful rerun. Post-copy failure loses inherited hold in F19. |
| R3-05 | Pass for readable-header page damage and raw aside. |
| R3-06 | Partial. Bounded failure before insert is resolvable. F5 follows successful insertion. |
| R3-07 | Partial. Failure before one's own dispatch can release. F17 releases another caller's dispatch. |
| R3-08 | Pass for malformed supplied values. Missing error usage is distinct in F18. |
| R3-09 | Pass for the eight additional marker forms. |
| R3-10 | Partial. Physically damaged files excluded, F9 still counts a refused copy. |
| R3-11 | Installer guard present. Existing rollback test does not simulate two failing migrators. |

## Test integrity and architecture

The tracked tests still assert meaningful results. API and CLI tests use the published digest and retain terminal checks. Separate negative cases reject missing and stale digests. The stale-heartbeat test now proves live ownership before expiry and recovery after it. The moved iteration helper still exercises an illegal transition. Command classification covers both defaults. The feature test retains the blocked state and handoff checks. Scripted model doubles accept transport arguments. Three tracked scenarios now explicitly require Docker, so a host without Docker loses those end-to-end checks. Keep them enabled in a Docker-capable job.

Current untracked tests retain checks for nullable usage, version progression, stale triage, retry balances, pinned image, approval rollback, branch recreation and snapshot coherence. I cannot reconstruct previous untracked revisions. The export race uses collection and ZIP, without a repeated directory write. The default sampled crash comparator checks state, steps, iterations, diff and gate, omitting attempt count and review charges. A test that checks only a timeout flag also passed while Windows denied child termination. Add elapsed and cleanup assertions. Use F5, F15–F19 as deterministic regressions alongside the existing samples.

Keep one deterministic controller and SQLite transaction authority. The split into gate, panel, Git operations and role helpers improved readability. The main maintenance problem is shared ownership of one transition across functions. Centralize review completion, lease-scoped writes and final attempt outcomes. Share one validation routine across staged restore and retention. Store and migrations are now 1,017 and 949 lines respectively. Extract by responsibility while repairing those boundaries. Keep the current CI threshold and add reporting for the extracted durability modules. See [final readiness](M3_FINAL_READINESS.md) for provider work after M2.

## Earlier review

<details>
<summary>Preserved pre-existing report from a separate run on 22 December 2026</summary>

# System Factory v2 independent M2.1 re-review

**NO-GO for M3 · 22 December 2026 · v2-development · 458d50bce4a64fabbba17f7927fb7be6796f25db plus local work**

The original failed-checklist crash and duplicate dispatch reproductions are closed. The Linux disconnect regression passes. **A recovered review can still lose reported spend, restore can install an unusable database, and a pending cancellation can still strand a workflow.** These are existing [M2 exit criteria](ROADMAP.md). See [final readiness](M3_FINAL_READINESS.md) for the finite set of repairs and retests. No provider, router, GPU scheduler or live validation is needed to reproduce them.

## Scope and independent validation

I compared the [original findings](M2_REVIEW.md), [prior sign-off criteria](M3_READINESS.md), [remediation report](M2_REMEDIATION_REPORT.md), [decisions through D40](DECISIONS.md), [backlog](../../TASKS.md) and [progress](../../PROGRESS.md) with the working files. The input comprised 30 modified tracked files (+2,110 / −1,009), no staged changes and 83 Git-visible untracked files. I inventoried and hashed the inputs, parsed all 88 Python files in that set, checked the schemas and fixtures, inspected the tracked test diff and traced the affected paths across implementation and tests. Git warned it could not read the user's global ignore file. The inventory uses the repository view available here. The original untracked implementation and intermediate remediation passes have no separate Git snapshots. Attribution below distinguishes a new failure path in the remediation from an independently established historical regression.

| Check run independently | Result |
|---|---|
| Windows Python 3.12.14, full pytest under coverage, fresh temporary base and separate coverage file | **627 passed, 1 skipped, 1 warning**, exit 0 in 1,456.93 s. Only the POSIX process-group test skipped. Container tests ran. |
| Ubuntu WSL2 Python 3.12.3, copied sources in a new temporary directory, same ten modules as the report | **164 passed, 5 skipped, 1 warning**, exit 0 in 120.59 s. POSIX process-group, disconnect and file-lock cases ran. Docker was unreachable in this distribution. Both runs warned about Starlette TestClient using httpx. |
| CI seven-file coverage filter with branch measurement and 85% threshold | **93.69% combined**, displayed as **94%**. Statements 1,820/1,917 (94.94%). Branches 525/586 (89.59%). The report's “94% branch coverage” label is inaccurate. |
| Additional coverage from the same run | The eleven modules listed separately in the report reproduced their displayed scores, 89% combined as a group. Examples include artifact 82%, llm 85%, migrations 87%, ledger 90%, gitops 91%, review_spend 94%. All eleven lie outside the seven-file gate. |
| Ruff 0.17.1, mypy 2.4.0, schema, whitespace | Ruff passed both the reported scope and the whole checkout. Mypy passed 59 source files. Schema current. Tracked diff passed whitespace checks. |

Windows used `coverage run -m pytest -q -rs -p no:cacheprovider --tb=short` with a disposable base. Coverage included orchestrator, statemachine, loop, execution, sandbox, store and context. WSL used the same pytest options on `tests/v2/test_m2r_{spend,git,storage,reporting,followup,third}.py`, `tests/v2/test_m23_accounting.py`, `tests/test_llm_offline.py`, `tests/test_security_regressions.py` and `tests/v2/test_m1_isolation.py`. The first WSL environment lacked FastAPI. The existing project environment ran the subset successfully. Skips were accounting lines 274 and 289, offline line 40, security regressions line 121 and isolation line 132. Static commands were `ruff check --no-cache .`, `mypy systemfactory evaluation` with a temporary cache, and `python -m systemfactory.v2.config --check`.

Additional probes below used temporary SQLite files, temporary demo repositories, synthetic adapters, a socket-free connection double and Git spies. No models, inference, Basalt, external providers, paid calls or publication. No production or test files changed. References without a directory prefix are under `systemfactory/`. Test references beginning with `test_m` are under `tests/v2/`.

## Confirmed defects and remediation regressions

Critical denotes an unsafe replacement of active data. High denotes a violated ownership, money, cancellation or approval guarantee. Medium denotes a more limited reporting or correctness problem. Each result names the exercised boundary. No observed test failure below implies actual loss of operator data or an actual provider charge.

### F1 · Critical · Restore can install an incomplete current schema

**Remaining C1, R2-07.** In a valid v7 backup I removed only `ledger.reserved_output_tokens` and added a second workflow to the destination after taking the backup. Restore returned success and replaced the two-row database with the one-row copy. The next split reservation raised `OperationalError: table ledger has no column named reserved_output_tokens`. The pre-restore aside remained available. No permanent loss was demonstrated.

`migrations.py:275–287,426–458,533–564,621–629,870–871` checks history, integrity, foreign keys and selected fields. Only two new ledger columns are checked. The call-ID index check also tests its name alone. The tests at `test_m2r_storage.py:372–386` remove that index or add a trigger or view. They miss valid SQLite layouts that cannot run the application.

Validate the complete required post-migration layout in staging, including column constraints and the actual unique index definition. Exercise representative Store reads and a rolled-back reservation before opening the destination. On refusal assert unchanged destination rows, history, barrier and maintenance state. Keep valid v1 through v7 fixtures.

### F2 · High · Restore fencing fails for workflows absent from the snapshot

**Remaining H3.** Back up a fresh migrated database, create and claim workflow 1 as owner `same`, force-restore the earlier backup, then create a different workflow and claim it as `same`. Both leases were `(1, same, 1)`. The old lease passed `lease_current` for the different workflow. This requires ID and owner reuse. Generated worker names reduce the probability. A surviving worker after a forced restore can retain its name.

`migrations.py:150–152,554–561` lifts existing rows and stores a restore epoch. `store.py:38–41,186–197,494–508` omits that epoch and starts newly inserted workflows from generation zero. `test_m2r_storage.py:157–175` covers an ID present in both databases. Bind the epoch or a fresh persisted claim nonce into every ownership and renewal check. Repeat with missing IDs, same-name owners, old handles and two restore cycles. Continue draining writers before restore.

### F3 · High · Release can recreate the unclaimable cancelled queue state

**New path in D33 and R2-10, original H1 symptom.** With a live claim, `Store.cancel` returned running. Calling `release` under that lease left `queued` with `cancel_requested=1`. The stale sweep returned an empty list and the next claim returned None. This is the precise ordering if cancellation commits after the poll and before a drain handoff, or while reconciliation waits on the Git lock.

`orchestrator.py:140–144,197–201` calls `store.py:723–727` without testing the flag in the write transaction. Claim excludes flagged rows and recovery only scans running rows (`store.py:494–499,529–543,595–608`). Atomically choose cancellation or release, return the actual state and repair existing flagged queued rows. Test both interleavings with barriers, including lock timeout, open attempts and restart.

### F4 · High · Several writes accept a lease for the wrong workflow

**Remaining H1.** With A and B running under different owners, I reserved and dispatched a 50-token call for B. Under A's bound lease, `Ledger.settle` recorded 1 input and 2 output tokens for B. B still had its live lease. This proves an internal write-contract failure. I found no normal UI path that selects another workflow's call.

`store.py:163–207` checks the workflow only when supplied or explicitly scoped. Compare `ledger.py:210–220` with unscoped settlement, malformed, abandon and external writes at `222–264,341–372`. The same omission exists in worker-facing `store.py:385–394,610–613`. Resolve row ownership and compare to the bound lease inside the same transaction, including call IDs and attempt references. Preserve the explicit unbound operator path. Exercise every write family against two active workflows and verify both histories and balances.

### F5 · High · Reuse can erase an already reported review charge

**Remediation regression in completed-review reuse, H6/H7, R3-06.** I ran the shipping sample with two simulated reviewers without a declared bound. Each returned 10 input tokens, 5 output tokens and 10 micro-USD. A synthetic process interruption immediately after the first real `Store.add_review` commit left one successful review. I forced recovery and ran to idle. Both reviewers ran once, both rows contained usage, yet **only reviewer B had a ledger entry**. Committed totals were **15 tokens and 10 micro-USD instead of 30 and 20**. This demonstrates lost known usage without a live command or paid API.

`review_panel.py:77–88,125–130,143–161` reuses a completed row before checking liabilities. `store.py:894–908` commits it before evidence and `review_spend.py:73–92` settlement. For an unbounded adapter no reservation yet exists. `ledger.py:248–264` also splits insertion and settlement. R3-06 tests failure before the review insert for a bounded adapter (`test_m2r_third.py:175–196`). A bounded hold provides protection that this path lacks.

Persist a durable review-to-call link and commit review, usage, settlement and the reusable marker together. Make evidence recoverable from that record. Reconcile already saved reviews before reuse without charging recorder-backed calls twice. Crash after each write with bounded, reported-only and recorder-backed doubles, recover twice and assert exact counts, costs, holds and one effective result. This repair concerns usage already reported under D28. Introducing a new external pricing service is unnecessary.

### F6 · High · Cancellation and deadlines still have gaps around send and return

**Remaining H4.** A socket-free HTTP double set the cancellation flag during `connect()`. Its request method was called once despite the flag. Separately, a synthetic adapter returned after 100 ms against a 60 ms workflow wall limit and a 10 s step limit. The real StepContext recorder returned the action after its own deadline. The response was accounted for. I did not observe a subsequent file edit.

`llm.py:206–238,333–346,375–403` checks before dispatch, connects synchronously, starts the sender, then polls only while the helper remains active. A fast completion can miss the poll. The final callback in `context.py:145–172` checks step time and cancellation, while the recorder deadline also includes wall and loop time. Recheck ownership, cancellation and remaining time after connect and just before sending. Bound discovery and connect waits. Recheck the earliest absolute deadline after recording known usage and before returning actionable content. Distinguish proven unsent from ambiguous send. Retain the passing disconnect tests on both systems.

### F7 · High · A missing expected Git tip permits an unverified reset

**Remaining H2.** An independent Git spy forced recovery immediately after add. The old owner raised LeaseLost, issued no commit and left one intent for reconciliation. The original race is substantially improved. A separate spy supplied the correct marker and branch, an outside tip and no recorded `workspace_tip`. The reset command was reached. The spy stopped it before mutation. No real branch loss was tested or observed.

`gitops.py:118–135,142–157` skips the comparison for None. `worktrees.py:164–176` checks an existing checkout's branch but skips its tip. `roles.py:159–172` and `role_support.py:54–71` can reach this on first-reset recovery or legacy adoption. The recreation check at `worktrees.py:183–187` already uses a base fallback. Seed the initial expected tip from the recorded creation base. For legacy rows derive the last provable checkpoint from durable history or block for inspection. Never adopt the observed head as proof of ownership. Test changed tips before first reset and at legacy resume. The OS lock coordinates participating workers only.

### F8 · High · Gate evidence and the human review view can diverge from the digest

**Remaining H9/H10.** I froze a successful support sample, removed just the checklist evidence row named by `gate_ref` and supplied the full digest with binding required. The workflow became approved. Export reported `evidence_problems=[]`. The separate draft was intact. This is acceptance with missing referenced evidence, not proof that the approved draft bytes changed.

`artifact.py:131–168` checks a populated reference. `store.py:454–464` compares the recorded digest field, policy and preserved content, without resolving the gate row. `evidence.py:163–193,333–337` likewise omits that validation. In the dashboard the Diff tab selects the latest diff or patch (`static/index.html:415–417`), while approval sends the artifact digest (`470–473`). Those rows normally agree, but their equality is unenforced. I inspected the selection logic without driving a browser.

Resolve the gate by workflow, evidence ID, kind and successful outcome. Bind its content and the candidate or draft to the record, recompute the stored identity inside the decision transaction and flag missing or inconsistent references on export. Display the frozen evidence ID on human review surfaces, flag sanitized content and refuse approval on mismatch. Keep stale rejection available. Preserve historical decisions without silently changing old digests.

### F9 · High · Pruning can select the last restorable manual backup for deletion

**New retention path, review M2, R2-14 and R3-10.** I made two manual backups and removed the required call-ID index from the newer one. Restore explicitly refused the newer file. `plan_prune(keep=1)` nevertheless protected it as the newest intact manual copy and proposed deleting the older valid manual copy. I ran preview only. A separate before-restore aside was also protected. This proves loss of protection for a label, without claiming every recovery option would disappear.

`migrations.py:486–492,779–834` equates SQLite integrity with restore eligibility. Count a copy toward retention only after the same application-level validation used by restore, including migration on a disposable copy when necessary. Preserve failed or unverified copies separately, keep history references and protect the most recent proven rollback set per label. Test the exact refused-index case and F1. The owner still chooses the age and count policy.

## Confirmed improvements still needed outside the blocking set

| ID | Evidence and consequence | Correction |
|---|---|---|
| F10 · Medium · stale support export | After exporting a support workflow I removed the frozen content row and exported again to the same folder. The manifest reported it missing, the ZIP omitted `answer.md`, but the directory retained its old answer. `evidence.py:344–346,400–420` writes only currently emitted files. | Build a fresh package or replace only known managed files after successful staging. Preserve unrelated user files. Compare directory and ZIP member sets across repeated exports. |
| F11 · Medium · reproduction provenance | Real pytest output from the generated fixture with `from m import f`, `import math` and an incorrect expectation of 5 for `math.sqrt(4)` was classified reproduced. The target function never ran. The original `1 / 0` case now returns inconclusive. `reproduction.py:68–80,86–122` includes every import in the target name set. | Restrict provenance to project modules and actual target frames. Retain the mutating-argument case. This probe establishes a false reproduction, not a passing final gate. |
| F12 · Medium · code presentation | `redaction.py:43,52–58` maps the ordinary Python diff line `+token=compute_value()` to `+token=<redacted>` in code mode. D40's expression-preservation claim is too broad. The spaced cases at `test_m2r_third.py:149–164` pass. | Distinguish environment files from source using known file context. Declare any redaction prominently and preserve verified originals. Test compact assignments and literal secrets together. |
| F13 · Low · documentation and test precision | `DECISIONS.md:60–66` still describes one bound and a per-recorder counter. `llm.py:306–313,361–370` uses split bounds and transaction-allocated ordinals on the Store path. R2-20 cites `test_m2r_git.py`, which has no dedicated interrupted commit with a space in its path. | Date the old deviation notes, correct the coverage label and add a real path-with-spaces intent test. |

## Original finding resolution matrix

“Closed” refers to the original failure mechanism in this tree. “Partial” means a specific residual condition is documented above. IDs M1 through M5 here are findings from the original review.

| ID | Resolution | Independent basis |
|---|---|---|
| C1 | Partial · F1 | Missing, empty, foreign, newer and invalid-history copies are refused. Staging and rollback tests pass. Required schema coverage is incomplete. |
| C2 | Closed for the reported step failures | `store.py:277–300,676–721,729–782` and `orchestrator.py:216–258` make intake and step outcomes atomic, reconcile partial pipelines and check prerequisite status. Failed support and interrupted triage cases pass. Review billing has its own F5 gap. |
| H1 | Partial · F3, F4 | Expired owners fail renewal and normal scoped writes. Explicit recovery and CLI stale sweep work. Release and unscoped writes remain. |
| H2 | Partial · F7 | `gitops.py:38–112,160–177,202–231` and whole-attempt guard at `orchestrator.py:361–367`. Process exclusion, post-add takeover and moved recorded tips pass. Missing tip remains. |
| H3 | Partial · F2 | Migration 7 reconciles outside spend and installs writer triggers. Actual baseline executable read, write refusal, failed migration and rollback-copy tests passed at `test_m2r_storage.py:201–249,314–339`. |
| H4 | Partial · F6 | `test_m23_accounting.py:162–214` and `test_m2r_spend.py:80–178` exercise disconnect, discovery, late cancellation, deadline and uncertain holds. Both operating systems passed the applicable tests. |
| H5 | Closed for duplicate dispatch | Two independent Python processes contending for one reserved ID produced one winner and one AlreadyDispatched. Distinct IDs against a final 10 tokens and 10 micro-USD produced one winner and one BudgetRefused. `ledger.py:162–220` serializes admission and dispatch. |
| H6 | Partial · F5 | `ledger.py:272–330` permits audited uncertain-only resolution. Bounded timeout, partner reuse and repeat-resolution tests pass. A successful review can be reused with no charge link. |
| H7 | Partial · F5 | `ledger.py:53–141`, `roles.py:413–418`, `gate.py:48–52,77–79` agree on conservative known and unknown totals, rounding and loop overrun. Missing ledger rows remain invisible. |
| H8 | Closed | `context.py:28–87,208–225` and `review_panel.py:59–64` use recorded assignments. Legacy simulated fallback, refusal of missing model assignments and isolation cases pass. |
| H9 | Partial · F8 | Diff read failure, policy change, missing preserved content, stale digest, legacy materialization and failed support verdict are covered. Gate-row integrity remains open. |
| H10 | Partial · F8, F10 | `store.py:146–160`, `evidence.py:144–228,263–290` give one read snapshot, distinct reviewed and live commits, verified frozen content, separate inspection and endpoint-aware model summaries. |
| M1 | Partial · F11 | Direct example exceptions and literal mismatches fixed. Non-project imports can still count. |
| M2 | Partial · F9 | Metadata-driven nullable conversion and v7 repair pass (`migrations.py:194–223,271`). Retention preview works but its eligibility check is weaker than restore. |
| M3 | Closed for original receipts and duplicate counts | `execution.py:115–164`, `context.py:235–261`, `gate.py:40–42`, `evidence.py:307–320`. Pinned launch, per-probe receipts and distinct final reviewers pass. Export still associates checks by reviewer and iteration, so retry rows can display the same checks. Link by effective review ID. |
| M4 | Closed for original leaks · F12 separate | Shared projections, structured fields, CLI, actor, error and export tests pass. Presentation may still hide ordinary code. |
| M5 | Partial · F3 | `orchestrator.py:549–646` now observes futures, reports health, retries polling, drains and restarts. Normal stop and restart pass. Concurrent cancel and release need one decision. |
| L1 | Closed for role split and examples | `roles.py` is 492 lines, down from 903. Git, gate, panel and support helpers are separate. Public imports and deterministic examples survive. Feature handoff and demo approval guidance are corrected. |

## R2 and R3 traceability

These assessments concern the current implementation and tests. The intermediate failure counts and the authors' historical review process cannot be independently replayed. Each ID is assessed below against the narrower case described in the [report](M2_REMEDIATION_REPORT.md).

| R2 ID | Result and evidence |
|---|---|
| R2-01 | Pass for handled failures and writable old rollback copies. `migrations.py:875–914`. A process kill can leave the live barrier installed until recovery. |
| R2-02 | Pass. Only uncertain rows allow manual resolution. Live dispatch settlement remains protected, `test_m2r_spend.py:322–346`. |
| R2-03 | Pass for reported markers, URLs, keys and multi-word values, `test_m2r_followup.py:37–58`. |
| R2-04 | Pass. Command reviewers default real and require explicit simulated opt-in, `reviewers.py:677–687`. |
| R2-05 | Pass for validation of reported amounts, `review_spend.py:54–70`. F5 concerns durability after validation. |
| R2-06 | Pass for normal writer exclusion during restore, `migrations.py:642–680`. Concurrent maintenance operators were not tested. |
| R2-07 | Partial. Missing index, foreign view and ordinary foreign trigger rejected. F1 accepted a missing required column. |
| R2-08 | Pass for unreadable destination with explicit force, `test_m2r_storage.py:401–416`. |
| R2-09 | Pass for SDK retry setting and unknown price, `reviewers.py:294–316`. Server fallback remains a legacy behavior. |
| R2-10 | Partial. Lock timeout returns work to the queue. F3 covers cancellation during that handoff. |
| R2-11 | Pass for interrupted bounded reviews, `review_panel.py:108–113` and `test_m2r_spend.py:367–376`. |
| R2-12 | Pass. Request identity distinguishes never-dispatched reservations from legacy holds, `review_spend.py:31–40`, `store.py:68–83`. |
| R2-13 | Pass for failed cleanup after a verified reset, `gitops.py:180–198`. F7 concerns a missing initial tip. |
| R2-14 | Partial. Physically damaged copies protected. F9 shows a logical failure. |
| R2-15 | Pass. Null content normalizes before settlement, `llm.py:163–173` and `test_m2r_followup.py:165–176`. |
| R2-16 | Pass for mutated arguments, `test_m2r_followup.py:104–116`. F11 is separate. |
| R2-17 | Pass. Approval recounts distinct completed reviewers, `artifact.py:71–87`. |
| R2-18 | Pass. Gate evaluates the implementation loop's elapsed span, `gate.py:48–52`. |
| R2-19 | Pass for completed shutdown and restart, `test_m2r_followup.py:149–164`. |
| R2-20 | Code correction present at `gitops.py:218–221`. Dedicated whitespace-path coverage unverified, F13. |
| R2-21 | Pass. Missing legacy reviewer model fails closed, `context.py:77–87`. |
| R2-22 | Pass for tested redaction ordering and resolution events, `test_m2r_followup.py:59–69`, `ledger.py:305–314`. |
| R2-23 | Pass for actual launch. The command builder still accepts a tag but execution refuses an unresolved ID, `execution.py:154–164`. |
| R2-24 | Pass on Windows Docker. Missing legacy isolation defaults safely and explicit false is refused, `context.py:208–225`, `test_m22_ownership.py:194–209`. |

| R3 ID | Result and evidence |
|---|---|
| R3-01 | Pass. Contention refused even with force, `migrations.py:572–581,671–678`. |
| R3-02 | Pass for measured cases at `test_m2r_third.py:140–148`. A timing test cannot prove a universal complexity bound. |
| R3-03 | Partial. Spaced expressions pass, compact expression still hidden in F12. |
| R3-04 | Pass for interrupted hold and rerun preserving prior barrier state, `test_m2r_third.py:75–110`. |
| R3-05 | Pass for readable-header page damage and force, `test_m2r_third.py:111–126`. |
| R3-06 | Pass for bounded insertion failure, `test_m2r_third.py:175–196`. F5 covers the next commit boundary and reported-only spend. |
| R3-07 | Pass. Failure before bounded dispatch releases as unsent and retry sends once, `test_m2r_third.py:199–214`. |
| R3-08 | Pass for malformed counts and NaN cost, `test_m2r_third.py:217–225`. |
| R3-09 | Pass for additional named secret forms, `test_m2r_third.py:157–164`. |
| R3-10 | Partial. Physical damage no longer consumes keep slots. A restore-ineligible database still does, F9. |
| R3-11 | Guard present by inspection, `migrations.py:878–891,904–914`. No independent proof for every overlapping migrator failure. |

## Test quality and architectural judgment

The tracked changes preserve meaningful checks. API and CLI tests now submit the displayed digest. Missing and stale handle refusals are separately asserted. The stale-heartbeat test first protects a live owner and then expires the lease. The command adapter verifies both classifications. Scripted model doubles accept transport arguments, and model-backed cases now require Docker. The Windows run exercised those cases. The workflow refusal test checks both handoff and reproduction guidance. Moving iteration closure to Store still tests the illegal state transition.

Current untracked tests retain assertions for a fenced triage leaving kind unset, legacy decision version progression, historical approvals, inspection outside the digest, format v3, immutable image identity, exact ledger units, policy-less isolation and branch recreation refusal. The export race guard prevents re-entry and still checks a coherent decision snapshot. A line-by-line comparison to earlier untracked test versions is unavailable.

The strongest tests use real SQLite, the baseline executable, synthetic HTTP disconnect observations, actual subprocess locks and controlled interruptions. `test_m2r_recovery.py:71–87,120–149` samples 11 first-crash positions on shipping by default, then interrupts recovery at a fixed offset. The comparator covers state, steps, iteration decisions, diff and gate. It omits spend, per-attempt history and review-charge links. I did not repeat the optional every-commit sweep. Even that sweep on an uncharged fixture would miss F5. Add assertions at the identified transaction boundaries before increasing aggregate coverage targets.

Retain the existing orchestrator, typed transitions and SQLite authority. The role split materially improves readability. Store (1,017 lines) and migrations (949) now carry most coordination complexity. Separate restore validation and retention from migration definitions. Put review completion and lease-scoped writes behind narrow transaction methods. Avoid another state machine or generic framework. Include the extracted durability modules in coverage reporting. Treat these refactors as maintenance unless needed for a specific fix.

**Unverified assumptions.** The original decision window between Git inspection and transaction remains open to external changes. A lock between participating processes cannot exclude a human Git command. No forced process kill at every SQLite or filesystem boundary, disk-full rehearsal, simultaneous restore operators, WSL container run or live provider billing reconciliation was performed. Worker shutdown with an indefinitely blocked adapter and real server activity after client disconnect remain operational risks. No inference speed, model fit or device capacity was measured.

</details>
