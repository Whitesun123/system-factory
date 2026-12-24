# Dashboard

The local dashboard of System Factory v2. React and TypeScript, built by Vite into static files that the Python server serves at `/app/`. It sends no data anywhere except to that server. The classic dashboard stays at `/`.

## Run it

```bash
cd dashboard && npm ci && npm run build && cd ..
python -m systemfactory serve --demo                 # labelled demonstration
python -m systemfactory serve                        # live, simulated models
python -m systemfactory serve --config FILE          # live, with your configured local models
```

Then open `http://127.0.0.1:8765/app/`. Node is needed to build, not to run. While developing, `npm run dev` serves the page with reloading and forwards `/api` to the server on port 8765.

## Three kinds of data

| Label | Meaning |
|---|---|
| LIVE | Recorded by this server, now. A lost or silent connection is shown as such, with the time of the last reading. |
| REPLAY · RECORDED | A real workflow at an earlier moment, from its recorded times. Hardware readings are not recorded, so none belong to a replay. |
| DEMONSTRATION · SYNTHETIC | One invented workflow with invented readings. No model, container or repository is used. It never stands in for missing live data. |

A value nobody measured is shown as unavailable or a dash, not as zero.

## Where things are

| Path | Content |
|---|---|
| `src/store.ts` | State, commands and the live connection |
| `src/lib/run.ts` | What a run looked like at a moment; every view uses it |
| `src/lib/stream.ts` | Event stream: order, duplicates, reconnection |
| `src/lib/route.ts`, `diff.ts`, `filter.ts` | Addresses of workflows and findings, reading a change, the workflow filter |
| `src/live/` | Agent network, activity view, hardware monitor, timeline |
| `src/neural/` | The activity network: `topology` builds it from a model's `shape`, `signals` and `lifecycle` turn events into light and model changes, `moment` is all the renderer (`live/BrainScene`) knows. What it means: [model telemetry](../docs/v2/MODEL_TELEMETRY.md) |
| `src/views/` | Sidebar, conversation, composer, workflow cards, findings, changes, approval, configuration, pages |
| `../systemfactory/v2/api/` | Server side: run view, stream, chat, conversations, demonstration |

## Rules to keep

- The server decides which actions are possible and checks every one again. An approval names the exact result that was shown.
- Nothing can be decided while the page is disconnected.
- The configuration page only recombines what the operator's file allows. It needs a server started with `--config FILE`.
- Colours are tokens at the top of `src/styles.css`, one set per theme. `src/theme.test.ts` checks their contrast.
- Chat never runs code or starts a workflow.
- Prompts, workflow replies and model reasoning are not sent to the page.
- Model output is rendered as text and Markdown without HTML or remote images.

## Tests

```bash
npm test                                             # state, stream, labels, approval
SF_PYTHON=path/to/python npm run e2e                 # real browser; starts its own servers with empty data
```

The browser tests use the installed Chrome. One of their servers talks to a scripted stand-in for a model server; no model runs.
