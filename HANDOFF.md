# System Factory v2 handoff

The next coding agent owns implementation from **M1**. The project is an existing public, local-first AI engineering orchestrator. Keep [Whitesun123/system-factory](https://github.com/Whitesun123/system-factory) canonical. Existing external references, original history and benchmark evidence must remain valid. Work on `v2-development`. The discovery baseline was `458d50bce4a64fabbba17f7927fb7be6796f25db`. The Phase 0 and 1 files were intentionally left uncommitted. Preserve them and any unrelated local work.

## First session

1. Read [PROGRESS](PROGRESS.md), [TASKS](TASKS.md), [implementation plan](IMPLEMENTATION_PLAN.md) and [decisions](docs/v2/DECISIONS.md). Inspect `git status --short --branch` and `git log -1`. Reconcile any newer changes before editing. A fresh clone of the baseline alone will lack this handoff.
2. Follow [CURRENT_STATE](docs/v2/CURRENT_STATE.md) into [orchestrator](systemfactory/orchestrator.py), [state machines](systemfactory/statemachine.py), [roles](systemfactory/roles.py), [loop](systemfactory/loop.py), [Store](systemfactory/store.py) and [execution](systemfactory/execution.py). Read the relevant tests before changing behavior. Treat historical status files as dated evidence.
3. Inspect the [scaffold](systemfactory/v2/README.md), [request schema](systemfactory/v2/config/schema.py) and [test fixtures](tests/v2/README.md). Nothing in v1 imports the scaffold. There is no v2 server, config loader, live adapter or database migration.
4. Begin M1.1 with the effective runtime and isolation matrix. Preserve explicit offline demonstrations. Follow with execution and reproduction hardening before any provider integration. Update the task list and progress log with concrete evidence.

## What to preserve

The existing controller, SQLite audit trail, typed transitions, separate worktrees, scoped edits, independently inspected reviews, executable evidence and human decision are the foundation. The real Ollama workflow already defaults to Docker. The supported automated path is small Python bugs with a failing issue example. Features still block. Support drafts are reviewed separately. Do not promise general coding coverage.

The strongest historical example is [Scenario B](docs/SCENARIO_B_VERIFICATION.md). Both raw reviewers approved an incomplete candidate. Executing their checks exposed the remaining defect and prompted revision. Keep that distinction visible. The [review benchmark](evaluation/results/REPORT.md) uses 23 synthetic cases, only 18 shared across configurations, and the tuning set influenced the verifier. Do not turn the results into a general success rate.

Immediate risks include caller overrides that can contradict runtime labels, host execution of demo oracles, inconclusive reproduction failures, stale gate decisions, interrupted writes, provider waits outlasting heartbeats and uncharged malformed replies. The [discovery table](docs/v2/CURRENT_STATE.md#findings-that-affect-v2) identifies the affected functions. No production fixes have been made.

## Working environment

Use Python 3.11 or newer. CI uses 3.12 and full Git history. In a disposable environment from the repository root use the following commands for the existing deterministic suite.

```text
python -m pip install -r requirements.txt -c constraints.txt
python -B -m pytest -q -rs -p no:cacheprovider --tb=short
```

[Verification strategy](docs/v2/TEST_STRATEGY.md) gives the measured baseline and skipped coverage. Offline tests construct temporary Git repositories. The Linux Docker engine was unreachable at discovery. Preserve fail-closed behavior. Use the existing pinned image for later integration. Do not run `scripts/real_demo.py`, model setup scripts or `evaluation.run` as offline checks.

The target is Windows with WSL2 Ubuntu, RTX 5080, Ryzen 7 7800X3D, 32 GB RAM and a Windows Basalt 0.10.0 distribution. [Provider strategy](docs/v2/PROVIDER_STRATEGY.md) lists verified release capabilities, memory constraints and unknown deployment settings. Do not assume the documented default listener or names of files on disk are active API configuration. No live model was tested here.

## Authority and scope

The owner requested architecture and scaffolding in this workspace. The next implementation assignment should follow the [roadmap](docs/v2/ROADMAP.md) and [UI specification](docs/v2/UI_SPECIFICATION.md). Human approval is mandatory. Never automatically merge, push or deploy. Do not commit, publish, rewrite history, alter the original README, add AI attribution or co-author trailers, expose private paths or credentials, or overwrite benchmark artifacts under this handoff. Treat live model loading, paid calls and fresh inference as separate work requiring explicit authorization.

Record exact checks, omissions and remaining risks. Never substitute simulation for missing real inference. When a capability is unknown, surface that fact and stop or queue according to explicit policy. No external service is needed to begin M1.
