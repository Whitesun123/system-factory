# Delivery sequence

Phase 0 records discovery. Phase 1 provides contracts and an unconnected scaffold. The following milestones are proposed implementation work. Each exit requires evidence from the [test strategy](TEST_STRATEGY.md). No milestone authorizes publication or automated integration.

| ID | Depends on | Work and acceptance criteria |
|---|---|---|
| P0 Discovery | Existing branch | Trace implementation, preserve historical evidence, identify local capabilities and record offline baseline. Seven documents distinguish observed facts from proposed behavior. |
| P1 Contracts | P0 | Add isolated Python namespace, typed role/provider/control boundaries, configuration schema, offline fixtures and handoff. No new runtime path, database migration, inference or v1 behavior change. |
| M1 Safety and parity | P1 | Characterize v1 entry points. Enforce effective mode and sandbox policy for untrusted issue code, oracles and model-generated checks. Distinguish genuine reproduction from infrastructure errors. Prove valid demos still work, contradictory modes block, and required Docker never downgrades. |
| M2 Durable execution | M1 | Add versioned migration and backup rehearsal, artifact identity, fenced leases, crash reconciliation, cancellation, atomic human decisions and call reservations. Demonstrate two workers cannot finalize the same effect, stale approvals fail, late replies cannot mutate a cancelled workflow and retries preserve spend. |
| M3 Provider boundary | M2 | Normalize errors, capability observations and accounting. Migrate Ollama coder and reviewers behind the recorder. Add generic chat transport and Basalt-specific discovery. Offline contract cases cover missing identity, malformed output, unknown usage and no substitution. Require a separately authorized local smoke run before labeling an adapter live-verified. |
| M4 Scheduling and routing | M3 | Add host/device sampling, one shared device slot, context packing, profiles, price bounds and reason-specific fallback. Demonstrate identical inputs yield the same decision, concurrent workflows serialize inference, pressure queues safely and exhausted budgets prevent dispatch. |
| M5 Projects and roles | M4 | Onboard a second controlled Python repository. Bind proposed plans and QA checks to requirements. Preserve two blind reviews, mandatory Docker, deterministic gate and final human action. Demonstrate a real revision, a stalled loop, and an ambiguous claim on fixed fixtures. Leave unsupported feature requests blocked. |
| M6 Dashboard (brought forward, before M4.3, D59) | M2 for read views, M4–M5 for complete behavior | Serve local assets and versioned snapshots/events. Implement the [UI specification](UI_SPECIFICATION.md). Demonstrate reconnect, evidence navigation, keyboard approval, stale decision refusal, model configuration and truthful missing data in both themes. |
| M7 Evaluation and migration | M3 for harness, M4–M6 for release candidate | Freeze held-out cases before tuning. Compare identical inputs and disclose missing runs, errors and uncertainty. Demonstrate v1 export readability, backup/restore, offline parity and opt-in v2 on a clean database copy. Record unverified providers separately. |
| M8 Optional extensions | M7 | Add each paid provider only after explicit data and billing controls pass. Treat feature work as a separate increment requiring a scoped test-authoring policy and independent acceptance oracle. Either capability can remain disabled without impairing local bug workflows. |
| M9 Desktop release | M6, M7 | Package the dashboard and the Python backend as a Windows desktop application: a window host that evaluates WebView2-based options first, an installer, a portable distribution, start, stop and crash handling of the backend, first-run setup (Docker, Git, data folder), provider configuration with a safe place for credentials, updates and a signing strategy. No administrator rights for the portable form. Uninstalling keeps the person's data. Nothing is built yet. |

## Migration checkpoints

1. Keep the canonical repository and branch history. Preserve v1 CLI, API, demo assets and evidence paths. Capture characterization fixtures before changing behavior. Treat safety-related incompatibilities as explicit errors with guidance.
2. Start with a normalized read-only view of legacy settings. Map Ollama role variables and simulation explicitly. Flag unknown values and conflicting overrides. Never activate v2 from an existing environment accidentally.
3. Rehearse on an offline database copy. Compare workflows by ID, state, attempts, approvals, evidence and usage. Test interrupted migrations. Keep original artifacts immutable. See [rollback](ARCHITECTURE.md#compatibility-and-rollback).
4. Enable one opt-in workflow at a time after the relevant milestone passes. Keep pre-existing work under its original policy. Compare recorded decisions without duplicating live requests. Resolve parity differences before changing any default.
5. Present a local readiness report with known gaps and rollback evidence. The owner decides separately whether to release.

## Delivery risks

| Risk | Early signal | Mitigation |
|---|---|---|
| Evidence overfits examples | Good tuning-set scores but missed held-out defects | Freeze external cases, preserve raw and verified decisions and review false approvals individually |
| GPU contention or repeated swaps | Queue age, repeated loads, host paging | One shared lease, finite waits, bounded context, measured residency policy |
| Provider incompatibility | Schema rejection, missing counts, served ID drift | Version capabilities, block unsupported roles, preserve original error and reservation |
| Lost or duplicated work | Expired lease with active call, orphan worktree, missing decision | Renewal, ownership generations, effect reconciliation and transactional decisions |
| Scope expansion breaks the demo | Template assumptions in tests and plans | Keep ShopCart as a compatibility fixture and add one controlled project before generalizing |
| Large histories overload UI | Slow detail fetch, lost input or duplicate events | Cursor pagination, immutable artifact references and snapshot recovery |
