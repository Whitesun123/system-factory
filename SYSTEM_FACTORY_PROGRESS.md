# System Factory v2 · Technical progress report

> Written before the dashboard was built. The dashboard (M6) now exists and the SIMULATED label is fixed: see [PROGRESS](PROGRESS.md).

**2026-12-22 · Branch `v2-development` · Base commit `458d50b` · All v2 work is uncommitted**

Covers the work since the previous session stopped during M2.2: the end of M2.2, M3 (providers), M4.1 (device slot) and M4.2 (routing).

## Status at a glance

| Label | Meaning |
|---|---|
| **Offline-tested** | Implemented; tests pass with scripted replies or synthetic readings. No model involved |
| **Live-tested** | Implemented and exercised against the real component on this PC |
| **Implemented, unproven** | Code exists; the part that matters has not been observed |
| **Planned** | Not built |

| Area | Status |
|---|---|
| Durable workflow store, leases, ledger, approvals (M2) | Offline-tested on Windows; the listed Linux subsets also pass |
| Docker isolation of untrusted code | **Live-tested** with real containers |
| GPU and memory readings through `nvidia-smi` | **Live-tested** on the RTX 5080 |
| Ollama, Basalt and generic adapters for v2 (M3) | Offline-tested only |
| One shared GPU slot (M4.1) | Offline-tested; never observed with a generating model |
| Routing and fallback (M4.2) | Offline-tested only |
| Any v2 model call | **None made** |
| Model loading and swapping, escalation, new dashboard, desktop release | Planned |

Version 1 was run with real Ollama models before this work. That evidence is in `examples/evidence/real` and does not validate v2.

## M2.2 remediation

All six blocking rows of the [independent re-review](docs/v2/M2_REREVIEW.md) are corrected. That session wrote the corrections and 36 regression cases. The following session reviewed them, stopped a connection from reopening after an abort, ran the full suite and corrected one older test's setup.

| Row | Corrected |
|---|---|
| Restore, upgrade, rollback | Copies are checked against a reference schema before they may replace anything |
| Ownership | Leases are tied to the database's restore epoch; every write checks its workflow |
| Cancellation and recovery | One transaction; the retry allowance survives a crash |
| Review accounting | Review, charge and evidence commit together; unknown usage stays unknown |
| Transport | Cancellation and deadline are checked again immediately before sending |
| Git and approval | A decision re-verifies the artifact, gate and branch in its own transaction |

**Remaining blockers: none known.** However, the reviewer's last written verdict is still NO-GO. No independent re-review has been done of M2.2, M3 or M4. Details: [remediation report](docs/v2/M2_REMEDIATION_REPORT.md#m22-final-remediation-after-the-independent-re-review).

## M3 and M4 breakdown

| Task | Delivered | Status |
|---|---|---|
| M3.0–M3.1 | Configuration schema, trusted loading, stored snapshots, endpoint and data policy | Offline-tested |
| M3.2–M3.3 | One recorded call path; Ollama, Basalt and compatible adapters | Offline-tested |
| M3.4 | Coder and both reviewers on configured targets; end-to-end run with real containers and scripted replies | Offline-tested |
| M3.5 | Show v2 targets on the dashboard; split `reviewers.py` | Planned |
| M4.1 | Machine-wide GPU slot, readings, recovery after uncertain calls, memory floors, residency planner | Offline-tested; readings live |
| M4.2 | Complexity, three profiles, shortlist, ordered fallback, context limits | Offline-tested |
| M4.3 | Load, unload and swap models with permission and ownership checks | Planned |

Two internal reviews of M3 found 12 defects. All were fixed with regression tests.

## Architecture

The deterministic controller decides every transition, retry, budget and gate. Models only propose. A person makes the final approval.

```text
CLI / HTTP API → orchestrator → step (role) → session → router → recorder → adapter → local model server
                      │                                             │
              store, ledger, gate                    budget → identity → GPU slot → send once → settle
                      │
              Docker sandbox (tests, oracles)
```

```text
systemfactory/            controller, store, ledger, gate, roles, sandbox, evidence, CLI and HTTP API
  static/index.html       the dashboard that is served today
  v2/config/              schema, loader, example configurations
  v2/providers/           Ollama, Basalt and compatible adapters, transport
  v2/resources/           readings, GPU slot, memory floors, residency planner
  v2/routing/             context limits, router
  v2/control/             effective policy (used); other ports are interfaces only
  v2/{agents,api,evidence,evaluation}/   interfaces only, no behavior
dashboard/                README only; the new client does not exist
tests/, tests/v2/         test suites
docs/v2/                  architecture, decisions D01–D58, reviews
models/                   model files and local configurations, ignored by Git
```

## Basalt integration

Target version: 0.10.0. The adapter has **never contacted a Basalt server**. Basalt's own offline check accepts the model configuration, which does not prove that any model loads.

| Capability | Status |
|---|---|
| Health and model list, loaded or unloaded state | Offline-tested |
| Chat with a required JSON schema, token counts, seed | Offline-tested |
| Refuse a missing, unloaded or wrongly named model | Offline-tested |
| Read context size; refuse a target larger than the server offers | Offline-tested |
| Load, unload, sleep, swap | Planned (M4.3); never called today |
| Streaming, tool calls, images, speculative-decoding control | Not used by System Factory |

## Models and roles

Nothing here has been loaded or measured. The reasons for each choice are in the [selection record](docs/v2/MODEL_SELECTION.md).

| Role | Model | File size | Quantization | Loads in Basalt 0.10.0? |
|---|---|---|---|---|
| Coder | Inkling 2 Mini, 26B (3.4B active) | 18.3 GiB | NVFP4 with MXFP8 layers | Supported |
| Reviewer A | Gemma 4 26B A4B | 17.2 GiB | NVFP4 / FP8 | Supported |
| Reviewer B, now | Gemma 4 12B | 13.4 GiB | FP8 | Supported |
| Reviewer B, later | Muse Glimmer 1.5 30B | 13.9 GiB | STQ 3.0 bpw, attention 3.5 | **No**, needs a later release |

- All are set to 64K context and 8K output. "Supported" comes from Basalt's documentation.
- Planning, reproduction, testing and gate steps use deterministic code. Planner, QA and router models can be configured but are inactive.
- Qwen4 is no longer configured. Its original file remains in the separate Basalt folder at the owner's request.

## GPU, VRAM and resources

Reading at report time: RTX 5080, 16,303 MiB VRAM (14,165 free, 9% busy); 31,904 MiB RAM (16,286 available); slot free.

- **One generation at a time** per PC and user, enforced by an operating-system lock.
- **Uncertain calls:** after a cut-off call, nothing is sent until three readings in a row show the GPU at or below 25%, or an operator releases it with a name and reason.
- **Memory floors:** optional minimums for free VRAM and RAM, checked just before sending. The current configurations set none.
- **Residency planner:** decides which models could stay loaded, but nothing acts on it. No memory footprints have been measured.

## Routing, fallback and escalation

| Behavior | Status |
|---|---|
| Rate a task low, medium or high from known facts | Offline-tested |
| Economy, balanced and quality profiles rank a shortlist | Offline-tested; no measurements exist, so the configured order decides |
| Fall back to a named alternative for a named reason, only if the first model never ran the request | Offline-tested |
| Record every switch before the next request; name the model that answered | Offline-tested |
| Escalate to a larger model when a task stalls | Planned (M5.3); accepted in configuration, labelled inactive |
| Advisory router model | Planned; labelled inactive |
| Cloud or paid models | Refused at activation (optional M8) |

The current model configurations list no shortlist and no alternatives. A failure therefore stops at the assigned model.

## Dashboard and telemetry

**The current dashboard works for v1 but is not ready for v2.**

- It refreshes by polling every 1.5 seconds. There is no event stream.
- It shows workflows, iterations, reviews, model calls, tokens, budgets and approval actions.
- It does not show GPU, VRAM, RAM, the GPU slot or Basalt status. Those readings are only available through `python -m systemfactory device status`.
- v2 workflows can only be submitted from the command line.
- **Defect:** the workflow header labels every runtime other than `ollama` as "SIMULATED". A real v2 workflow would carry the wrong label. This must be fixed before a live trial.

The new dashboard (M6) exists only as a [specification](docs/v2/UI_SPECIFICATION.md) and interfaces.

## Tests and coverage

| Check | Result |
|---|---|
| Full suite, Windows, Docker 29.6.1 | **898 passed, 0 failed, 1 skipped** (POSIX-only test) |
| Linux container, eight v2 test files | 281 passed, 3 skipped (need Docker). The full suite was not run on Linux |
| Coverage, seven core files (CI gate, 85% required) | **94%** |
| Coverage, everything measured | 87% |
| Router / session / Basalt adapter / GPU slot | 99% / 97% / 99% / 94% |
| Lint, types (78 files), schema | Clean |

Full-suite growth: 627 passed (M2.1), 812 (M3), 850 (M4.1), 898 (M4.2). The tested source is identical to the working tree. No tests were rerun for this report.

## Known limitations and open issues

1. **No live inference in v2.** Speed, memory use, output quality and schema behavior are unknown.
2. **Three Basalt models cannot share one workflow yet.** Basalt holds one model at a time, and System Factory cannot swap them until M4.3.
3. **Wrong "SIMULATED" label** for v2 workflows on the dashboard (see above).
4. **Both usable reviewers are Gemma 4** and may share blind spots until Muse can load.
5. **No small models.** Basalt 0.10.0 has no 1–9B option among the supported models found, so the small-model strategy is not met.
6. **Fit is uncertain.** Inkling and Gemma 26B files are larger than VRAM and may need to keep some experts in RAM. 64K context is untested.
7. **Slot boundary.** Windows and WSL workers do not share the GPU slot.
8. **WSL's Ubuntu does not start** at present (connection timeout). Docker works.
9. **No independent review** since the M2.1 re-review.
10. **Maintainability.** `migrations.py` (1,007 lines), `store.py` (1,091) and `reviewers.py` (810) exceed the 800-line guideline.

## Remaining milestones

| Milestone | Work | Status |
|---|---|---|
| M4.3 | Permitted model loading and swapping | Next |
| Live trial | First real Basalt calls; needs the owner's approval | Not authorized |
| M5 | Second project, planner and QA checks, escalation, blind-review proof | Planned |
| M6 | New dashboard: live feed, resources, provider settings, approvals | Planned |
| M7 | Held-out evaluation, migration and rollback rehearsal, readiness report | Planned |
| M8 | Cloud providers and feature coding | Optional |
| Desktop release | Installer or app, server lifecycle, updates, signing | **Not in the plan** |

**The desktop release needs a decision.** The roadmap ends with a local readiness report (M7) and defines no desktop application. A proposal is to add it as M9 after M7, once the dashboard is stable. Its scope, packaging technology and acceptance criteria are undecided.

## Git status

| Item | Count |
|---|---|
| Tracked files modified | 30 (2,592 lines added, 1,083 removed) |
| New untracked files | 118, including this report |
| **Total changed files** | **148** |
| Staged, committed or pushed | 0 |

These counts cover **all v2 work since `458d50b`**. Because nothing was committed between milestones, Git cannot separate the work done after the previous session stopped. The local branch has no upstream, and this folder holds the only copy known to this project, so a disk failure would lose everything. Model files are ignored and not counted.
