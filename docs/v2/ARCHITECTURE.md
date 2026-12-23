# Proposed v2 architecture

Keep one local Python application, one SQLite store and the existing state machines. Introduce typed boundaries inside [systemfactory/v2](../../systemfactory/v2/) and migrate individual call sites behind them. The application remains useful on a disconnected machine with preinstalled dependencies and models. [Current behavior](CURRENT_STATE.md) is the compatibility reference.

## Ownership

```mermaid
flowchart TD
    UI[CLI and dashboard] --> API[Local application commands and read views]
    API --> O[Existing orchestrator and state machines]
    O <--> DB[(SQLite and immutable artifacts)]
    O --> A[Planner, coder, review A, review B, QA]
    A --> R[Policy and context selection]
    R --> S[Resource lease and budget reservation]
    S --> P[Recorded provider call]
    P --> L[Ollama, Basalt or approved endpoint]
    A --> V[Validated actions and evidence]
    V --> D[Workspace tools and Docker execution]
    D --> G[Deterministic aggregation and quality gate]
    G --> O
    O --> H[Await human decision]
    H --> API
    DB --> E[Local event feed and evidence export]
```

| Boundary | Owns | Must defer to |
|---|---|---|
| `config` | Immutable versioned settings, endpoints by ID, role assignments, fallback order, resource and budget limits | Application for trusted loading, secret resolution and per-run consent |
| `providers` | Capability observations, model identity, typed requests, replies and failures. Lifecycle is optional | Policy for selection. No provider makes its own substitution |
| `routing` | Reproducible candidate filtering, complexity, prompt fit, cost ranking and decision reasons | Scheduler for actual resource admission |
| `resources` | Timestamped host/device snapshots, queue and exclusive device lease across workflows | Caller for deadlines and cancellation |
| `control` | Budget reservations, durable workflow ownership, cancellation and approval contracts | Existing orchestrator, transition tables and Store for implementation |
| `agents` | Role-specific input and typed proposals tied to a checkpoint | Restricted tools for edits, verifier for outcomes |
| `evidence` | Executable check receipts, provenance, immutable gate inputs and export references | Existing aggregation and quality gate for decisions |
| `api` and dashboard | Sanitized projections, cursor-based event delivery and human commands | Server for all transition eligibility |
| `evaluation` | Comparable task identities, attempt provenance and outcomes | Same adapters, execution policy and verifier as live workflows |

Shared values live in `contracts.py`. Protocols depend inward on values. Keep transport clients, FastAPI, SQLite connections, host tools and UI code out of shared contracts. Wire implementations explicitly at application startup. Never initialize providers, threads, models or databases on package import.

## One bug workflow

1. Validate the project, pin its base revision, normalize the requested policy and store a sanitized configuration snapshot with a schema version. Resolve model identities when possible. Record unknowns. Keep simulation an explicit execution mode.
2. Run deterministic triage and requirements. A planner may propose scoped targets, risks and acceptance criteria. The controller checks paths against the pinned tree and binds criteria to deterministic checks. Missing evidence or unbounded scope blocks.
3. Create a uniquely owned worktree. QA verifies a clean baseline and a specific failing issue assertion in Docker. Save the reproduction checkpoint independently of the coder. A collection error, dependency failure or timeout cannot prove reproduction.
4. For each model turn build the smallest complete context, select an eligible route, reserve budget atomically, acquire the hardware lease, recheck cancellation and deadlines, then dispatch once (D42). Record the attempt first. Never hold a SQLite write transaction over I/O. Validate the served identity and reply shape, settle usage on every outcome and release the lease when work has stopped or capacity is reconciled.
5. The coder submits scoped actions. Host tools validate paths and edits, then run target code only through the approved backend. QA reruns tests and carried probes. Seal the candidate revision and diff before review.
6. Review A and B receive identical frozen evidence and distinct instructions in separate sessions, without each other's current outputs. Execution can be sequential. Count one completed inspection per role and candidate. A retry replaces that role's effective result while preserving all attempts.
7. Validate and execute proposed checks independently. Persist the requirement reference, actual observation, backend and artifact for each. Reuse `loop.aggregate` and `assess_progress`. Keep confirmed failures, unresolved expectations, inspection gaps and infrastructure errors distinct. Preserve repeated patch and failure detection. Add bounded repeated invalid-action and identical tool-result detection within a turn sequence.
8. On revision carry confirmed checks forward. On pass reverify the final artifact and all budgets, then wait. A human sees the exact diff, tests, findings and any route changes. Revalidate the artifact and state version before approval. A changed artifact needs fresh verification. Approval only records the decision. Rejection and cancellation stay available under the existing legal transitions.

Keep support drafts separate. Feature work remains explicitly blocked until a feature-specific acceptance baseline, allowed test changes and final gate exist.

## Persistence and failure semantics

Extend the existing Store with numbered migrations. Keep the current workflow and iteration state strings. Use events for queue reasons, provider waits and cancellation requested. Introduce records incrementally.

| Proposed addition | Key and invariant |
|---|---|
| Run policy and artifact | Workflow ID, schema version, source and target revisions, normalized policy hash, prompt versions, test image identity and content-addressed diff. No secrets. |
| Ownership and effects | Monotonic lease generation per workflow, renewal time and effect ID. Every mutating completion checks generation. Persist intent before Git or provider work and reconcile the observed result before replay. |
| Route and call ledger | Stable call ID per dispatch, parent attempt, selected and served identities, alternatives and reasons, request hash, timestamps, validation status, nullable token counts, currency and rate version. |
| Reservations | Unique reservation per call, bounded input/output and spend, settled or uncertain state. An uncertain debit holds its maximum until reconciled. |
| Evidence and decision | Workflow, iteration, candidate, role and check ID. Gate binds content hash, reviewed commit and policy. One transaction records decision, audit event, approval step and terminal transition. |
| Event projections | Monotonic event ID and a projection version. Derive a sanitized snapshot at a known cursor. Retain the ability to rebuild from durable records. |

Use monotonic clocks for local elapsed time and durable UTC timestamps for restart accounting. Renew ownership independently of a blocking provider. During cancellation stop admitting calls, interrupt supported transports, clean up containers, record uncertain charges and discard late outputs. A client disconnect alone does not demonstrate server termination. After a crash, check worktree ownership, HEAD, pending attempts and reservations. Block ambiguous effects for reconciliation. Never automatically repeat a potentially billed request with unknown outcome.

## Compatibility and rollback

Follow the [milestone order](ROADMAP.md). Preserve CLI commands, v1 HTTP response fields, environment mappings, old state strings and evidence readers. Keep the new path opt-in until parity. Copy a consistent SQLite snapshot with the SQLite backup facility while workers are stopped. Preserve the matching artifact directory and refs. Dry-run migrations on the copy, compare row identities and representative exports, then switch one writer at a time. Drain old runs or keep them on the old engine. Never reinterpret an in-flight workflow under a new policy.

Rollback before new writes by selecting the previous runtime and original store. After new writes, pause workers, preserve the new store for recovery and reconcile new decisions and charges before restoring the backup. Never run two versions against the same working set. Version new exports alongside the historical ten-file packages. Keep original benchmark inputs, reports, cache and Git ancestry intact.
