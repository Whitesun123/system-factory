# Implementation backlog

Check an item only when its exit evidence is recorded in [PROGRESS.md](PROGRESS.md). [Implementation plan](IMPLEMENTATION_PLAN.md) explains the change sequence. [Roadmap](docs/v2/ROADMAP.md) defines dependencies. Work begins at M1.1.

## Completed preparation

- [x] P0 Inspect control flow, evidence, execution, providers, UI, tests, historical measurements and installed Basalt materials. Record seven discovery documents and deterministic baseline.
- [x] P1 Create opt-in namespace, immutable contracts, configuration and JSON Schema, offline test infrastructure, dashboard boundary and handoff. Preserve v1 entry points.

## M1 · Safety and parity

- [x] M1.1 Add characterization tests across local CLI, API and Python option precedence. Include simulated defaults, stubborn sample, no-feedback experiments, unknown coder, missing reviewer and contradictory overrides.
- [x] M1.2 Validate effective runtime, roles, explicit simulation and execution trust before creating work. Verify no real request silently switches mode. Cover v2 schema parsing, cross-field checks and schema regeneration. Declare Pydantic v2 directly when integrating.
- [x] M1.3 Route target, issue, probe and oracle execution through approved backends. Demonstrate fail-closed behavior and run the complete container suite with Docker available.
- [x] M1.4 Require a genuine base assertion failure. Exercise collection failures, unrelated errors, timeouts and clean reproduction.
- [x] M1.5 Verify managed worktree ownership before reset or cleanup. Prove a colliding branch or foreign tree remains untouched.

- [x] M1.6 Hardening: model-generated code always executes in the Docker sandbox, for Python callers too (policy refusal plus execution backstop; evaluation is container-only). Oracle completion is the exit code of a trusted driver that imports the candidate in a separate process, never candidate output; the oracle travels in an environment variable the candidate cannot read.

- M1 follow-ups carried forward (see [PROGRESS](PROGRESS.md) open risks): repository registration with a clean SF-owned clone (M5.1), branch-tip check on owned-branch recreation, submit-time Docker readiness hint for untrusted issues (M6.2). The oracle-channel follow-up was closed by M1.6.

## M2 · Durability after M1

- [x] M2.1 Number migrations, make a consistent backup and rehearse interruption, retry and restore on a copied legacy database.
- [x] M2.2 Fence stale owners and renew during blocking I/O. Reconcile partially persisted step transitions, Git operations and outstanding requests after restart.
- [x] M2.3 Implement reservation and settlement, nullable usage, deadlines and cancellation. Prove retries and malformed responses cannot reset usage or double-charge.
- [x] M2.4 Bind the human decision to versioned evidence. Exercise concurrent decisions, missing approvals, dirty worktrees and changed HEAD. Preserve support draft review.
- [x] M2.5 Version evidence exports. Preserve the gated diff without provider access. Record per-check backend, image and actual provider identity. Verify redaction across API, logs and exports.

- M2 follow-ups carried forward (see [PROGRESS](PROGRESS.md) open risks): cross-process Git effect fencing (per-worktree OS lock), audited human command to resolve `uncertain` spend, data-directory lock against a still-running older process and backup retention, generation slot and target identity on ledger rows (M3/M4, see DECISIONS constraints), split `roles.py` (over the 800-line ceiling, pre-existing).

### M2 reopened · Independent review remediation (named "M2.1" by the owner; not the migration task above), 2026-12-22

The independent review returned NO-GO for M3 ([review](docs/v2/M2_REVIEW.md), [readiness](docs/v2/M3_READINESS.md)). Resolution per finding: [M2_REMEDIATION_REPORT](docs/v2/M2_REMEDIATION_REPORT.md).

- [x] Database restore safety and legacy writer protection (C1, H3, M2): staged, fenced restore with rollback; writer barrier; retention preview.
- [x] Crash recovery and approval correctness (C2, H1, H9, M5): atomic step outcomes, explicit takeover, complete artifact identity, worker drain and health.
- [x] Concurrent spend accounting (H5–H7): ordinals, single dispatch right, audited resolution, one overrun view, exact money.
- [x] HTTP cancellation on Windows and Linux (H4): owned socket shut down on cancel, lease loss or deadline.
- [x] Worker ownership during Git mutations (H2): OS file locks, branch and tip checks, tip recorded with the effect.
- [x] Role trust from the row (H8), coherent exports (H10), reproduction classification (M1), receipts and effective reviews (M3), redaction (M4), maintenance (L1, including the `roles.py` split).
- [x] Corrections from two internal review passes over the remediation (R2-01…R2-24, R3-01…R3-11; D39, D40).
- [x] [Independent re-review](docs/v2/M2_REREVIEW.md) identified six groups for final remediation.
- Carried forward: input-size estimation for reservations (M3 call service); per-target slot and residency (D19–D23, M3/M4); Linux container cases need Docker reachable from Linux (WSL integration is an owner setting); backup retention period is the owner's choice.

### Final M2.2 remediation · Local single-user scope

This label refers to the final pass after M2.1 remediation. The original milestone numbers above remain unchanged. The six acceptance rows in the [M2.1 readiness review](docs/v2/M3_FINAL_READINESS.md) define the scope. Only confirmed unresolved P0 (data loss or fundamentally incorrect behavior) or P1 (significant correctness issues in normal use) can block M3.

- [x] Six acceptance rows corrected, each with a deterministic regression (`tests/v2/test_m22_final_*.py`), full Windows suite and coverage rerun. [Record](docs/v2/M2_REMEDIATION_REPORT.md#m22-final-remediation-after-the-independent-re-review).
- [x] Rerun the container cases and the ten-module Linux subset (done on the combined M2.2 and M3 code, after the hypervisor was enabled).

#### P2 · Edge cases and non-blocking improvements

- [ ] F10–F13. Prevent stale optional files when exporting repeatedly into an existing directory. Improve doctest attribution, code redaction and precision of older validation notes.
- [ ] Keep the oracle image in demo reports and associate individual check receipts with their exact review, including superseded attempts.
- [ ] Clarify the distinction between automatic late settlement and audited operator resolution. Improve diagnostics for hosts that deny child termination.
- [ ] Flag contradictory legacy role assignments earlier. Continue using one offline maintenance operator and a fresh export directory.

#### P3 · Future enhancements

- [ ] Carry configuration snapshots, target identity, provider routing, context fit and local model validation into the existing M3 and later tasks. Keep device scheduling in M4.
- [ ] Consider concurrent maintenance coordination only if simultaneous maintenance becomes supported. Revisit module boundaries as future work touches them.

## M3 · Providers after M2

- [x] M3.0 Extend configuration for the small-model strategy (D19–D22): `router` role, per-target quantization and variant, escalation ladders separate from fallback, measured footprint in capabilities. Regenerate the schema.
- [x] M3.1 Implement immutable policy loading and legacy mappings with endpoint validation, credential references, explicit data policy and safe summaries.
- [x] M3.2 Implement one recorded dispatch path and native Ollama adapter. Preserve model digest, token accounting and failure behavior with injected offline transports.
- [x] M3.3 Add compatible chat transport and Basalt inventory. Verify passive discovery, route prefixes, capabilities, schema refusal, usage gaps, identity mismatches and timeouts with fixtures.
- [x] M3.4 Migrate coder and both reviewers. Keep unverified command and cloud adapters disabled for v2. Record opt-in live validation separately if authorized.
  - Done and tested offline: both roles use the configured target through the recorded path; unverified adapters are refused.
  - The configured workflow runs end to end in its container with scripted replies. No live provider has been contacted.
- [ ] M3.5 Follow-ups: show v2 targets and `inactive:*` labels on the dashboard; split `reviewers.py` (810 lines, just over the soft ceiling) when it is next changed.

## M4 · Routing after M3

- [x] M4.1 Add host/device sampling, stale-data handling, one shared device slot, bounded queue and cleanup. Prove two workflows cannot overlap local inference by default. Add the residency planner of D19: several small models resident when measured footprints fit, generation still through one slot, unload only System Factory–loaded models.
  - The planner decides only; nothing acts on it before M4.3. The slot covers one user account on one operating system: a worker in WSL and one on Windows do not see each other.
- [x] M4.2 Implement catalog, complexity factors, context bounds, three profiles and recorded ordered fallback. Reject silent substitution, unknown paid costs and oversized mandatory inputs.
  - Offline only. No measurements exist yet, so in practice the configured order decides. Escalation (D21) and the advisory router model (D22) stay inactive; swap cost joins the ranking with M4.3. Paid providers cannot be activated at all.
- [x] M4.3 Gate optional lifecycle operations on capability and ownership. Measure cold/warm runs and swaps only in an authorized trial. Keep unknown measurements explicit.
  - Done offline (D71–D74): permission, ownership, load, unload, switch, idle unload, memory checks, recovery, live figures, `models status|load|unload`.
  - Done live on 2026-12-23: [first real session](docs/v2/FIRST_REAL_SESSION.md), with load times, memory, speed, polling cost and a workflow on three models.
  - Done afterwards (D76): measured memory needs per target, load time in the router's ranking, and interrupted loads and idle unloading on the real server.

## M5 · Roles after M4

- [x] M5.1 Register a second controlled Python project with pinned base and reviewed test image. Preserve the original demo.
- [x] M5.2 Validate planner and QA proposals. Restrict edits, tests and tool budgets. Detect repeated invalid actions.
- [x] M5.3 Verify blind reviewer sessions, one effective result per role and candidate, per-check receipts, escalation and replay of confirmed probes. Demonstrate revision, stall and unresolved evidence.

## M6 · Dashboard, brought forward before M4.3 (D59), complete after M5

- [x] M6.1 Serve sanitized snapshot, cursor feed and bounded artifacts. Recover after gaps without duplicate actions.
- [x] M6.2 Build queue, timeline, diff, findings, gate and human actions. Exercise keyboard navigation, stale decisions, narrow layouts and theme switching.
  - Completed 2026-12-24: narrow layouts, light and system themes, side-by-side changes, workflow filters, addresses for findings (D84–D86). Not built: comparing two iterations with each other.
- [x] M6.3 Add provider configuration, resource status, rates, cost and evaluation comparisons. Distinguish stale, unavailable, simulated and measured values.
  - Done: provider and model state, configuration editing (D83), hardware, rates, honest labels, the recorded v1 report. Comparisons of evaluations (M7). Cost and limits of paid providers (M8.1).
- [x] M6.5 Activity view as one connected network with a form per model, confirmed model changes and event-only light (D67–D70). Live figures from a real provider: [checked](docs/v2/MODEL_TELEMETRY.md#checked-with-a-live-server).
- [x] M6.4 Owner's visual and functional review: approved on 2026-12-24. The classic page stays until the owner asks for its removal.

## M7 · Evaluation after M3, cutover after M6

- [x] M7.1 Freeze held-out cases and version fresh results independently. Verify offline rescoring and original package integrity.
- [x] M7.2 Report matched task outcomes, error and skip denominators, false approvals, latency, throughput, memory and costs. Preserve raw receipts.
- [x] M7.3 Rehearse old and new readers, opt-in migration and rollback. Present a local readiness report with gaps to the owner.
  - [Readiness report](docs/v2/M7_READINESS.md), D88 to D92.
- [x] M7.4 Measure the current models on the held-out cases ([results](docs/v2/M7_RESULTS.md)).

## M8 · Optional after M7

- [ ] M8.1 Qualify each cloud provider independently with destination consent, billing caps and explicit identity.
  - Done: catalog, keys, consent, limits, reservation and identity (D93 to D98), tested with scripted replies. Open: one small paid request for each provider, which needs the owner's key and permission.
- [x] M8.2 Design and verify feature-specific acceptance, QA ownership and independent oracles before enabling feature coding.
  - Done: D100 to D102, with scripted models in the container. No real model has built a feature yet.

## M9 · Desktop release after M6 and M7

- [x] M9.1 Choose the window host and define how it starts, watches and stops the Python backend. No orphaned worker, container or model request after closing.
- [x] M9.2 Windows installer and portable distribution with the built dashboard inside. No administrator rights for the portable form; uninstalling keeps data.
- [x] M9.3 First-run setup: check Git and Docker, choose the data folder, configure providers, keep credentials out of files.
- [x] M9.4 Updates and code signing: strategy, key custody, rollback to the previous version, database backup before a migration.
  - Done: strategy, rollback, the copy before a migration, and a build that can sign (D107, D108, [guide](docs/v2/DESKTOP.md)). The owner decided not to sign.
- [x] M9.5 Start and stop Basalt with the desktop program (D109).
- [x] M9.6 Offer a protection built into Windows beside Docker in the desktop program, chosen and explained in Setup (D110).
- [x] M9.7 Add, update and remove a project of one's own from the window or the command line (D111).
- [ ] M9.8 Let a model draft the example that can be run from a plain description, for the person to confirm before the workflow uses it.
