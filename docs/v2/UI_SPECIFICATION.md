# Local dashboard specification

The first screen should answer three questions quickly. Which workflow needs attention? What evidence supports its current state? What action can the operator safely take? Keep the existing dashboard available through migration. This document proposed a new client without selecting a frontend framework.

**As built, 2026-12-22.** The owner's dashboard brief replaced the layout below: a sidebar (project, conversations, workflows, agents, pages), a conversation in the centre, a live panel (agent network, neural activity, hardware, timeline) and a status bar, in a dark theme. See [the dashboard guide](../../dashboard/README.md) and decisions D59–D66. The rules on decisions, honest data and accessibility below still apply. Since 2026-12-23 the activity view is one connected network whose form follows the model and whose light follows events (D67–D70, [meaning and sources](MODEL_TELEMETRY.md)). Since 2026-12-24 narrow layouts, the light and system themes, side-by-side changes, list filters, addresses for findings and configuration editing exist too (D83–D86). Endpoints and credential references are changed in the file only. Not built: comparing two iterations with each other, and comparisons of new evaluations (M7).

## Desktop layout

Use a compact left navigation rail for Workflows, Providers, Resources, Evaluations and Settings. A top status strip shows worker connectivity, active model, GPU memory, available RAM and last update. A searchable queue occupies the left pane of Workflows. The main pane holds the selected run. A collapsible inspector shows the selected event, finding or call. Preserve selection and scroll in deep links using stable workflow, iteration and artifact IDs.

| View | Required behavior |
|---|---|
| New workflow | Select a registered project and revision, enter the issue, choose explicit mode and profile, preview roles, fallback order, context, limits and Docker readiness. Show the data destination before a cloud request. Keep sample faults and ablations in a labeled demo section. |
| Queue | Filter by project, state, mode and attention needed. Show elapsed time, last step, iteration count and a short reason. Separate waiting for resources from waiting for a human. |
| Workflow | Persistent state, project, branch, reviewed revision, actual execution labels, sandbox and budget remaining. A horizontal step graph expands the coding/test/review/feedback cycle. Keep failures and previous iterations selectable. |
| Activity | Chronological rows for attempts, tool actions, provider requests, queue waits, route changes, cancellation and gate outcomes. Filter by agent or iteration. Show duration, actual provider/model, usage and links to sanitized details. Show proposal summaries and evidence only. |
| Diff and review | File tree with changed lines, unified and side-by-side modes, base-to-final and iteration-to-iteration comparisons. Separate reproduction test from source edits. A finding opens the relevant hunk, reviewer, expected and actual output, requirement reference, execution backend and evidence state. Present raw verdict and verified result separately. |
| Resources and usage | Show timestamped VRAM used/total, host available/total RAM, queue depth, active device lease, load and generation time. Break down input/output tokens, throughput, reserved and settled cost by role and iteration. Display unknown values as unavailable and label estimated values. |
| Providers and settings | Separate reachability, model inventory, residency, capabilities and verification date. Edit named endpoints, credential references, profiles, per-role assignments and ordered fallback conditions. Validate without generating. Show effects on future workflows only. Lifecycle actions require verified support and ownership. |
| Evaluations | Compare only matching case sets by default. Show denominators, raw versus verified decisions, errors, skipped pairs, latency distributions, usage and fee basis. Distinguish new inference, replay and simulation by text and icon. |

## Human decision

A waiting workflow opens the exact reviewed artifact. Show its commit, gate status, inspection coverage, remaining concerns, test receipts, usage and route changes. Require an actor and provide space for a comment. Label actions **Approve reviewed revision** and **Reject**. Explain that approval records a decision and leaves the branch for manual handling. Support replies use a draft preview and never send automatically.

The server supplies eligible actions. Disable approval on stale, disconnected or incomplete data. Submit the expected state version, decision ID and artifact reference. On conflict preserve the draft, refresh and identify what changed. Do not retry approval automatically. Show blocked workflows with the specific evidence or resource needed. Preview any additional budget before retry. Display cancellation requested until the server confirms the final state.

## Interaction and visual system

- Use local system sans text at 14–16 px and monospace for code and metrics. Use an 8 px spacing scale, subtle separators and restrained surfaces. Reserve strong color for action and state. Provide system, light and dark preferences persisted locally.
- Pair every status color with a label and icon. Target WCAG AA contrast, visible focus, keyboard navigation through graph and tabs, reduced motion and a quiet live region for state changes. Never steal focus during refresh.
- At wide desktop widths show three panes. Below 1100 px move the inspector into a drawer. Below 900 px show queue or detail with a back action and unified diff. Keep line scrolling inside the diff.
- Render untrusted output as text. Bound large payloads, load hunks and prompt details on demand, and redact before transport. Serve assets locally without external analytics.

## Live data acceptance

Use an initial sanitized snapshot with cursor, then same-origin server-sent events ordered by durable ID. Resume from the last ID, ignore duplicates, refetch after a gap and fall back to bounded polling with a visible stale indicator. Telemetry may expire independently. Opening the dashboard must never trigger model loading or inference.

Demonstrate an empty queue, missing Docker, disconnected provider, unknown tokens, review disagreement, successful revision, stalled loop and concurrent human decisions. A keyboard user must navigate from a failed check to its diff and back without losing selection. Reconnect must preserve a partially entered comment and prevent duplicate actions. Verify both themes at desktop and tablet widths.
