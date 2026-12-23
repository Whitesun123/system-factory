# Verification and evaluation

## Phase 0 baseline

Windows, 2026-12-21, clean tracked checkout at `458d50bce4a64fabbba17f7927fb7be6796f25db`, CPython 3.12.14 in a temporary environment. Installed [requirements](../../requirements.txt) using [constraints](../../constraints.txt). Executed from the repository root before adding the scaffold.

```text
python -B -m pytest -q -rs -p no:cacheprovider --tb=short
204 passed, 10 skipped, 1 warning in 394.57s (0:06:34)
```

Exit code 0. Nine live Docker checks skipped because the Docker Desktop Linux daemon was unreachable. One POSIX process-group test skipped on Windows. The Starlette TestClient emitted an httpx deprecation warning. The three Docker policy/default tests ran. Live container enforcement remains unverified on this checkout. No benchmark, paid call, model load, inference, browser run, CI run or coverage measurement was part of this baseline.

The Phase 1 repeat with the scaffold present used the same command and environment. It finished with 204 passed, 10 skipped and one warning in 381.62 s, exit code 0. This establishes parity for the existing deterministic cases. The new fixtures supply no additional test cases and the new contracts still need dedicated validation.

[Existing fixtures](../../tests/conftest.py) clear runtime and paid settings and point Ollama at a closed loopback port. Workflow tests create disposable repositories in temporary directories. Preserve full Git history for evidence ancestry checks. [CI](../../.github/workflows/ci.yml) uses Python 3.12 on Ubuntu and Windows, builds the sandbox on Linux, runs Ruff, mypy and branch coverage and enforces 85% on selected core files. That threshold applies to the listed files only. [Real evaluation](../../.github/workflows/real-model-eval.yml) is a separate manual workflow restricted to main and a trusted runner.

## Regression map

| Existing tests under [tests](../../tests/) | What to retain and extend |
|---|---|
| `test_statemachine_store`, `test_orchestrator_paths`, `test_workflows` | Legal transitions, claims, retry, crash recovery, concurrency, CRLF and terminal behavior. Add lease generation races, expiry during I/O and atomic approval. |
| `test_review_loop`, `test_review_findings`, `test_evidence_states` | Confirmed probes, grounding, disagreement, inspection, progress and ablation. Add duplicate reviewer retries, same model disclosure and incorrect conditions with matching literals. |
| `test_sandbox_repair`, `test_docker_sandbox`, `test_security_regressions` | Scope, cleanup and backend refusal. Include oracles, new QA paths and untrusted issue examples in isolation coverage. |
| `test_llm_offline`, `test_quality_regressions`, `test_release_audit` | Provider errors, JSON shape, runtime labels and CLI defaults. Add recorded protocol fixtures for every provider and every failure class. |
| `test_api`, `test_evidence_integrity`, `test_reviewer_eval_dataset` | Local policy, provenance, redaction, labels, cache and report correctness. Add cursor recovery, old export readers and mixed provider identifiers. |

## Proposed suites

1. **Offline by default.** Use synthetic messages, fake monotonic time, explicit provider doubles, resource snapshots, fixed costs and temporary stores. No provider SDK initialization or network dependency during collection. Test each profile, context boundary, fallback refusal, impossible budget, unknown usage and malformed response. A fake has its own execution label.
2. **Crash and concurrency.** Interrupt after claim, after external dispatch, after Git write, after feedback and during a decision. Resume twice and compare effects, reservations, audit rows and final state. Exercise duplicate event IDs, cancellation while queued and delayed replies. No second billing attempt on ambiguous completion.
3. **Isolated integration.** Run the pinned Docker image with trusted synthetic fixtures on Linux and Windows/WSL2 when available. Require the nine container checks to execute for sandbox sign-off. Verify no host execution for generated code or auxiliary oracles. Confirm clean cancellation, admission limits and per-check backend identity.
4. **Migration.** Copy a populated legacy store and artifacts. Test dry run, interruption, rerun and restore. Compare IDs, terminal states, decisions, usage and historical exports. Check CLI/API compatibility and explicit errors for unsafe legacy combinations.
5. **Dashboard.** Drive fixture events for disconnect, duplicate delivery, large diff, partial evidence and conflicting human action. Check keyboard navigation, responsive layouts, themes, no leaked configuration and no background generation.
6. **Optional live validation.** Keep separate from default pytest and ordinary pull requests. Require an explicitly selected endpoint, model, privacy policy, resource window and budget. Start with one bounded task. Record unavailable models as unexecuted. Never contact an endpoint during fixture setup.

## Comparable measurements

Preserve [dataset](../../evaluation/dataset.py), [labels](../../evaluation/labels.json), [cache](../../evaluation/results/cache.jsonl) and [reports](../../evaluation/results/) byte-for-byte. The existing [runner](../../evaluation/run.py) keys cached work by case, role, model, digest and prompt hash. Add provider identity, configuration, sampling, context, template, sandbox and tool versions to a new run namespace. Re-score recorded responses offline without provider discovery. Require a new run ID for fresh inference. Keep oracle code and labels hidden from agents.

Freeze a held-out split before tuning. Compare the same repository snapshot, task, allowed tools, role prompt, limits and oracle across candidates. Change one variable at a time, repeat trials and record seed support, warm/cold state and execution order. Separate coder success, reviewer accuracy, verified panel outcomes and human decisions. Publish denominators for planned, attempted, completed, failed, escalated, skipped and shared cases in the local report.

Report false approvals and false blocks, defect recall, correct approvals, inspection rate and oracle pass rate. Include median and p95 queue, load and total latency, measured decode throughput where available, memory peaks, input/output tokens, rate version and settled fees. Flag estimates and partial accounting. Do not rank providers on disjoint cases or extrapolate from the small tuning set. An unexplained new false approval on a fixed regression case blocks promotion pending review.
