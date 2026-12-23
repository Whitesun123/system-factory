# Implementation plan for the next coding agent

Use [the backlog](TASKS.md) for individual work items and [the roadmap](docs/v2/ROADMAP.md) for dependencies and acceptance. The reference design is [ARCHITECTURE](docs/v2/ARCHITECTURE.md). P0 and P1 are complete. All numbered milestones below are future work.

## M1 · Effective policy and safe execution

**First change.** Trace `Settings.runtime_options → Orchestrator.submit → roles.coding / review_panel → reviewers.resolve → StepContext.backend`. Capture current behavior through CLI, API and direct Python calls. Add a single validated policy after merging options and before creating work. Treat caller-provided mode, trust and compatibility settings as inputs to validate. Retain the current CLI and sample paths. Keep trusted fixture exceptions narrowly scoped and visibly labeled.

| Input | Required outcome |
|---|---|
| Existing deterministic sample | Explicit simulation provenance and reproducible result |
| Real request with missing provider | Recorded failure or block, no simulated reviewer top-up |
| Unknown coder, duplicated reviewer identity or inconsistent runtime | Validation error before dispatch. Two named independent roles may use the same disclosed model |
| Untrusted issue, candidate, check or oracle without Docker | Block before Python executes |
| Missing dependency, collection failure, timeout or unrelated base failure | Inconclusive evidence, no verified reproduction |
| Scoped failing assertion then passing candidate | Carry the exact test and checkpoint through the final gate |

Move code execution in `scripts/real_demo.py` and `evaluation/harness.py` behind the existing backend. Preserve hidden labels and oracle independence. Identify one owned repository, branch and worktree before any reset. Keep fixture and live paths separate. Record the first intentional compatibility differences.

### Legacy configuration mapping for M1 and M3

The existing process reads environment variables. Phase 1 adds no environment or file loader. Keep old entry points in legacy mode until a user opts into v2. For an explicit import, produce a preview of the effective policy and unresolved fields. Avoid mixing a complete v2 file with implicit environment overrides.

| Existing source | Proposed mapping and compatibility check |
|---|---|
| `SF_RUNTIME` or `--runtime` | Map `simulated` to an explicit simulation with no model assignments. Map `ollama` to real mode with one named Ollama provider and three assignments. Unknown values fail validation. |
| `SF_OLLAMA_URL` | Separate origin from a deployment prefix, verify trust and reject embedded credentials. Do not copy it to other providers. |
| `SF_CODER_MODEL`, `SF_REVIEWER_A_MODEL`, `SF_REVIEWER_B_MODEL` | Preserve exact requested IDs for coder, reviewer A and reviewer B. Empty alternatives preserve the current real-mode refusal to substitute. Record any missing output bounds for configuration before activation. |
| `SF_OLLAMA_NUM_CTX`, `SF_OLLAMA_KEEP_ALIVE`, `SF_OLLAMA_TIMEOUT`, `SF_CODER_MAX_TURNS` | Preserve the Ollama context request within observed capacity. Carry the remaining native and step settings into a separately versioned adapter policy before cutover. Flag values the scaffold cannot yet express. |
| `SF_REVIEWERS`, explicit reviewer options and `SF_REVIEWER_CMD_*` | Reconstruct the actual selected panel under legacy precedence. Require explicit mapping of custom reviewers. Never import arbitrary shell commands into workflow configuration. |
| `SF_EXECUTION`, `SF_SANDBOX_IMAGE`, `SF_DOCKER` | Keep executable and image settings in trusted host configuration. Pin the resolved image identity. Legacy trusted local fixtures stay separate from v2 Docker workflows. |
| `SF_DATA_DIR`, `SF_ALLOWED_HOSTS` | Keep as host settings. Preserve absolute path resolution internally and the local service boundary. Exclude machine paths from shared exports. |
| `SF_ALLOW_PAID_INFERENCE`, optional API keys | Import no secret values or blanket permission. Configure credential references and obtain explicit v2 destination and spending consent. |
| Workflow budget and usage JSON | Map wall and loop seconds, candidate evaluations, Python runs, tokens, iterations and stall window. Convert decimal USD to micro-USD with conservative rounding for limits and debits. Preserve the legacy raw record. New configurations default to zero paid spend. |

## M2 · Durable ownership, accounting and approval

Introduce schema version tracking and a backup/restore rehearsal before adding records. Use SQLite transactions for state plus event plus related rows. The current Store opens short-lived connections, so factor transaction-aware helpers before composing commands. Extend `claim_next`, heartbeat and stale recovery with owner generations. Handle long calls without allowing stale workers to persist results. Persist intent and completion for Git effects and requests. Resolve ambiguous state before retry.

Implement [control ports](systemfactory/v2/control/ports.py). Reserve both tokens and integer micro-USD by stable call ID. Use workflow, loop, step and provider deadlines together. Distinguish definitely unsent, settled and uncertain. Count malformed responses and retain pending amounts across restart. Human retry must show the exact budget delta. Preserve existing legacy counters during migration.

Freeze the final artifact and inspect its identity again when a decision arrives. Ensure only one human decision can win across CLI and API. Record actor, comment, gate or draft reference, step and state atomically. Keep a stale proposal reviewable while disallowing approval. Validate interrupted migration and restoration before enabling writes.

## M3 · Recorded inference

Use [provider ports](systemfactory/v2/providers/ports.py) and [provider strategy](docs/v2/PROVIDER_STRATEGY.md). Introduce a single call service between roles and adapters. It persists intent, validates policy and identity, invokes the adapter once, records transport and parsing outcomes, settles the reservation and returns typed data. Treat model responses as untrusted. Keep secret resolution and logging redaction outside adapter payloads.

Wrap Ollama first with captured synthetic HTTP fixtures for tags, errors and chat. Preserve the existing schema, seed, digest and native timing fields. Move coder and reviewer calls one role at a time. Next share compatible chat encoding between generic endpoints and Basalt while retaining different capability discovery. Require route-specific tests for unavailable endpoints, unsupported schema, absent usage, rejected requests and mismatched returned IDs. No provider choice happens inside a transport. Keep lifecycle controls disconnected until M4.

## M4 · Resources and selection

Implement [monitor and scheduler](systemfactory/v2/resources/ports.py) using host and GPU measurements and a device lease visible across workflows. Queue with bounded cancellation-aware waits. Reconcile capacity after requests with uncertain termination. Use a single device slot initially. Device reservations and provider residency are separate.

Add a trusted catalog of eligible models, measured capabilities, price versions and profile rankings. Extend [router contracts](systemfactory/v2/routing/ports.py) for catalog lookup and complexity evidence as needed. Classify complexity, preserve mandatory context, filter unsupported or unaffordable candidates and record selection reasons. A named fallback may follow only its configured failure reasons with fresh admission. Revalidate exact effective input after tool output and before every retry.

## M5 · Project and agent integration

Add explicit registration of a second controlled Python project with pinned base, approved test command and known dependency image. Restrict host tools to managed paths. Split large role functions by responsibility while retaining the existing state machine. Wire [agent proposals](systemfactory/v2/agents/ports.py) and [receipts](systemfactory/v2/evidence/ports.py) to the current loop. A planner proposes targets and a QA role proposes checks. The controller validates both. Preserve independent reviewer inputs and count distinct inspected roles per artifact across retries. Link every check to a backend, requirement and result. Extend no-progress detection to repeated invalid actions. Leave feature coding blocked pending M8.

## M6 · Operator interface

Add versioned projections alongside the current FastAPI endpoints. Use [the run view](systemfactory/v2/api/runs.py), event cursors, bounded artifact reads and optimistic concurrency. Stream only sanitized data. Start the [dashboard](dashboard/README.md) with fixture-driven views, then wire live local events, model assignment, memory, costs, diff and decisions. Follow [UI acceptance](docs/v2/UI_SPECIFICATION.md#live-data-acceptance). Preserve the current client until parity is demonstrated.

## M7 · Evaluation and cutover

Implement a new [trial sink](systemfactory/v2/evaluation/ports.py). Freeze hidden cases, prompts, model IDs, limits, repeated trials and artifact provenance. Separate provider-free rescoring from fresh calls. Compare matched cases and review false approvals individually. Rehearse opt-in rollout and rollback on a copied database and artifacts. Confirm historical packages still pass integrity checks. Present evidence and outstanding limitations to the owner.

## M8 · Independent optional increments

Cloud support requires per-destination data consent, spend enforcement, recorded provider identity and a verified price source. Feature delivery requires reviewed test authorship, a feature-specific baseline and deterministic acceptance without the bug-only checkpoint assumption. Neither increment enables automatic publication or removes human review.
