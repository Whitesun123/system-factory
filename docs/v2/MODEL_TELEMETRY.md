# Model telemetry: what the activity view shows and what it could show

Written 2026-12-23 from the documentation and server source of the installed Basalt 0.10.0 for Windows, and from the headers of the four local model files. **No server was started, no model was loaded and no live reply was read.** Every statement about Basalt below still needs a live check in M4.3.

## What the picture means

The network is an artistic picture. Its light shows workflow events and provider reports. It does not show neuron activations, and no source for those exists today. Places, neurons and connections are invented; only the numbers in the next table come from a model.

| Reported fact | What it changes | When it is missing |
|---|---|---|
| Architecture | Size of the folds and proportions | Taken from the model's name |
| Content identity, else the model name | Exact folds, placement and the two colours | Provider and name are always known |
| Layers | Number of slices from front to back | 32, shown as "Neutral" |
| Attention heads | Long-range bundles, one each, beside the fixed workflow pathways | 16, neutral |
| Key-value heads | Number of places where the bundles meet; links for each neuron | Same as heads; three links |
| Embedding width | Share of the neurons that is visible | Neutral |
| Experts, experts used | Surface clusters, and how many are brighter | No clusters |
| Quantization | Neuron size, when the format names its bits | Neutral |
| Parameters | Nothing; listed only | "Not reported" |

The model card in the view lists every fact with its source, and says "Not reported" for the rest. Parameters are never computed from other figures.

**Where facts come from.** `python -m systemfactory model-facts FILE.basalt --model NAME [--provider ID]` reads the header and metadata section of a Basalt file (about 0.1 s, weights untouched), checks that section's digest, and stores the facts without the path under the data directory. The operator thereby states which configured name the file belongs to; nothing verifies that link. A model is identified by provider and name: when two configured providers serve one name, facts stored without `--provider` are applied to neither. Otherwise an Ollama server's own model list (family, parameters, quantization, digest) or the configuration is used, each labelled.

## What Basalt 0.10.0 offers

| Information | Where | Genuine internal data? | Used |
|---|---|---|---|
| Model states, load percentage | `/v1/models`, `/health` | Server state | States when a person presses "Check now". Percentage: while System Factory loads a model |
| Prompt tokens read, tokens generated, speed, context use per slot | `/slots` | Request counters | While one of our requests runs |
| Expert lookups for about 576 slices of all (layer, expert) pairs, with the memory tier of each | `/metrics`, `experts_map` | **Yes.** Measured routing in a model with experts | While one of our requests runs |
| Placement of a dense model's weights | Same field, kind `weights` | Placement only; its activity is always zero | Never drawn as activity |
| Hit rates, draft acceptance, decode gaps | `/metrics`, `/slots` | Engine statistics | No |
| Engine event recording | `POST /v1/trace` with `--trace-ring` | Timing of engine events, written to a file | No: a control request, and not live |
| Stage timing | `--profile`, `--stage-timing`, `--gpu-stages` | Stage totals, mostly for one architecture | No |
| Routing and residual dumps | `--dump-routing`, `--dump-residual` and similar | Yes, but files from command-line runs, mostly one architecture | No |

**Not available without changing the engine:** live time per layer, activation statistics per layer or neuron, attention weights, and routing by token. These would need counters on the GPU at each layer and a way to read them without slowing decoding.

`/status`, `/api/logs` and the request lists can contain prompt or answer text. They must not be read for telemetry. The readers in `providers/basalt_telemetry.py` pick numbers by field name, so text in a reply is never passed on.

## How a source connects

```
provider reply ──reader──> ModelActivity ──server-sent events──> feed.ts ──> Moment ──> renderer
                           observe / progress / cells             momentNow()
```

- `app.state.models` is the `ModelActivity` of the server. `observe` takes a confirmed model state, `progress` request counters, `cells` measured engine activity: up to 4,096 values in layer order.
- `Moment` (`dashboard/src/neural/moment.ts`) is the only thing the renderer knows. It already has a `cells` field; values light neurons by layer position in gold, a colour used for nothing else, with the source named under the picture. A browser test sends such values through the whole chain.
- Another engine needs a reader that returns the same three shapes, nothing in the renderer.

## Checked with a live server

Every step of a load, unload or switch is reported by `resources/lifecycle.py`. While one of our requests runs, `resources/watch.py` reads `/health` every second during a load, `/slots` twice a second and `/metrics` every two seconds during generation. On 2026-12-23 the real replies had the expected form, and the polling cost nothing measurable ([report](FIRST_REAL_SESSION.md)). Basalt supplies an expert map for Inkling, none for Gemma 26B, and for a dense model only where the weights lie.

`ModelActivity` lives in the memory of one process. The dashboard also follows the shared register, so it learns within about two seconds what another process of System Factory loaded or unloaded. What another program does to the server is seen only at the next call or provider check.
