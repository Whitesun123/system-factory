# Provider strategy and local capacity

## Discovery evidence

The inspected Windows distribution was **Basalt 0.10.0 x64**. Its bundled `docs/api.md`, `docs/configuration/index.md`, `docs/configuration/models.md`, `docs/metrics.md`, model guides, `data/flags.toml`, configuration schema and `serve/api/{openapi,structured,grammar}.py` establish the capabilities below. The [upstream project](https://github.com/jesdga95/basalt) and [overview](https://basaltllm.com/) provide context. Use the installed version's contract when releases differ.

Two model files were present. The bundled model catalog describes supported families. The configuration schema and flag defaults describe possible settings. No deployment JSON was found in the distribution or targeted configuration search, no Basalt environment overrides were visible and no matching active Windows process was observed. A separate WSL deployment or external launch configuration remains possible. **Actual listener, authentication, aliases, context, grammar settings and residency are unknown.** No server was started or queried, no model was loaded and no inference ran.

| Windows 0.10.0 documentation | Proposed use after discovery |
|---|---|
| Default host `127.0.0.1`, port `8080`, optional separate web listener. CLI overrides config then defaults. Optional Bearer or `x-api-key` authentication. | Require an explicit API origin. Confirm reachability from the worker environment. Never infer a Windows host address from WSL loopback behavior. Resolve credentials from a local reference only. |
| `GET /openapi.json`, `GET /health`, `GET /v1/models`, `GET /v1/models/{model}` | Check route support, readiness and exact advertised IDs. Router entries may report loaded/loading/unloaded/failed, `context_length`, reasoning tiers and KV options. Preserve missing fields as unknown. Do not select by filename alone. |
| `GET /v1/status` and `GET /metrics` | Read queue and available engine metrics separately from Windows host counters. Pool generation rate cannot be attributed to an individual request. `POST /v1/vram` changes the reserve and must never be used for polling. |
| `POST /v1/chat/completions` | Start with non-streaming text, explicit model and bounded output. Parse choices, finish reason, returned model and reported usage. Treat missing, truncated or malformed content as a recorded failure. |
| `response_format` supports JSON object and named JSON schema with object root and local references. Grammar enforcement depends on configuration. | Check the exact role schema against the deployment before enabling it. Validate locally even with constrained decoding. Do not silently drop constraints. |
| `POST /v1/load` and `POST /v1/unload` are documented controls. Router requests can themselves trigger swaps. Default maximum loaded models is one. Multiple loaded models cannot share one GPU. | Since M4.3 used only with `manage_models` (D71). Before: keep lifecycle operations disabled by default. Require verified capability, explicit management permission, an owned idle model and exclusive device lease. Recheck state afterward. Separate web port settings can affect control routes. |
| Idle unloading exists. Idle sleep and model parking in RAM are documented as Linux-only. Some token-count requests involving images can load a model. | Avoid Windows sleep/parking assumptions. Discovery is limited to approved passive reads. Do not use generation, tokenization, image requests or lifecycle controls as health checks. |

## Provider boundaries

- Preserve native [Ollama chat](https://docs.ollama.com/api/chat), version, tags, digest metadata, structured output, timing and keep-alive settings. Wrap the existing client first. Its default context request is 12,288 tokens. Basalt's bundled general default is 8,192. Neither value establishes actual available context.
- Share OpenAI-compatible chat encoding between Basalt and generic endpoints. Keep Basalt discovery and control extensions separate. Generic endpoints require an explicitly configured origin and API prefix, capability declarations or observed support, model IDs and usage semantics. Avoid duplicate version prefixes. A compatible response shape establishes no lifecycle, price or locality guarantees.
- Cloud is optional and disabled by default (as built: D93 to D98). Require endpoint and data-scope consent, explicit paid permission, bounded output, known rates and hard budget admission. Disable automatic SDK/server substitutions. Keep Claude and commands outside normal routing until they satisfy the same policy. Limit host command extensions to deliberately trusted configuration.
- Separate simulation, offline test doubles, replay, real local and real cloud provenance. A missing provider blocks or follows a preapproved route. Simulation is never a fallback destination. An endpoint labeled local must be validated against deployment policy before any source leaves the worker.

## Selection algorithm

1. Freeze a versioned per-role shortlist. Pin planner and QA to deterministic logic unless a model proposal is explicitly enabled. Record candidate provider, model, optional digest, capabilities, observation time, price version and locality. A digest may be unavailable. Never synthesize one from an alias.
2. Determine complexity from known inputs. Start low for a localized single-file change with a precise example, medium for multiple related targets or a prior revision, high for broad changes or conflicting requirements. Missing required scope or evidence blocks. Record the factors. Complexity cannot waive a gate.
3. Filter by consent, role schema, model readiness, lease availability and context. Reserve space for system instructions, tool schema, required evidence, output and a safety margin. Use a matching tokenizer or conservative upper bound. Drop duplicate logs and unrelated context first and record omissions. Block when mandatory evidence cannot fit.
4. Rank eligible models using versioned measurements for the same task class. **Economy** prefers lower bounded spend then lower measured latency. **Balanced** prefers the configured complexity tier then lower swap and latency costs. **Quality** prefers stronger held-out correctness with lower false approvals, then lower escalation rates. With insufficient data use the configured order and show that uncertainty. Break ties deterministically. Record the chosen route before dispatch.
5. On a transient error retry within policy. Switching requires a named ordered alternative and permitted reason. Recheck privacy, capacity, identity and budget, record the change and surface it in the UI. No automatic local-to-cloud switch, no silent model mismatch and no replay after uncertain billing. Empty fallback lists mean stop.

Reserve input and maximum output tokens and the worst-case charge using versioned integer monetary units. Deduct settled and outstanding amounts from remaining limits. Unknown paid pricing blocks. Keep estimated reservations separate from measured usage. Calculate decode tokens/s only from completion tokens and a matching decode interval. Label end-to-end throughput separately. Local provider fees may be zero while energy, time and memory still cost resources.

## Feasibility on the target workstation

The RTX 5080 reported 16,303 MiB total and 14,032 MiB free in one snapshot. The Ryzen 7 7800X3D and 32 GB RAM should support the control plane, SQLite and bounded Python tests comfortably. GPU memory, host spill, model swaps and WSL2/Docker memory pressure will govern inference. A single snapshot cannot predict sustained capacity.

| Installed pack | Evidence and consequence |
|---|---|
| Qwen4 35B A3B STQ 3.000 bpw, 16 GB tier | File about 26.55 GiB. Bundled `docs/models/qwen4-35b-a3b.md` lists 11.39 GiB expert VRAM plus roughly 4–4.5 GiB fixed overhead before KV. This exceeds the observed free VRAM if all experts stay resident. The guide describes expert spill and roughly 11.5–13.6 GiB host use with direct I/O. RAM-backed tables add about 10.73 GiB. Prefer direct I/O in later trials. |
| Inkling 2 Mini NVFP4 MX8 | File about 18.26 GiB. `docs/models/inkling2.md` documents page-locked host memory for spilled experts. File length cannot determine usable context or actual allocation. Validate host headroom before enabling it. |

Start with one device lease shared across providers and workflows, one generation at a time, short text contexts and sequential independent reviews. Keep optional model parking off. Sample free/total VRAM, host available RAM, WSL limits, provider queue and measurement age. Avoid double-counting guest and host memory. Queue under pressure with a finite deadline, stop on repeated allocation failures and report stale telemetry. Do not evict other applications' models.

**Feasibility judgment** — credible for sequential local engineering on bounded tasks. Simultaneous large model residency, very long contexts, general repository support and acceptable latency are unproven. In a later authorized run, measure cold load, warm inference, swaps, memory peaks and tails for each role first. Increase context or concurrency one variable at a time. No throughput or model-quality claim is made for this machine.
