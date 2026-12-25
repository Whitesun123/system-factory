# Basalt model selection

**2026-12-22 · Selected from documentation. Nothing has been loaded or measured on this machine.**

Files are in `models/` at the repository root. Git ignores them; [download links](../../models/README.md). Hashes were compared with the ones published in the source repositories.

| Role | Model | File | Why |
|---|---|---|---|
| Coder | Inkling 2 Mini, 26B with 3.4B active | `Inkling-2-Mini-NVFP4-MX8.basalt`, 18.3 GiB, already installed, [source](https://huggingface.co/jesdga/Inkling-2-Mini-Basalt) | The owner's experience with it was the best of the installed models |
| Reviewer A | Gemma 4 26B A4B | `Gemma-4-26B-A4B-it-NVFP4-F8.basalt`, 17.2 GiB, [source](https://huggingface.co/jesdga/Gemma-4-Basalt) | Closest to Inkling in shape and size, from another vendor |
| Reviewer B | Muse Glimmer 1.5 30B, dense, STQ 3.0 bpw | `Muse-Glimmer-1.5-30B-STQ-3.00bpw-Attn3.50.basalt`, 13.9 GiB, [source](https://huggingface.co/florian862-art/Muse-Glimmer-1.5-30B-STQ-Basalt) | The owner's choice, and a third vendor (Meta). **Cannot be loaded by Basalt 0.10.0** |
| Reviewer B until then | Gemma 4 12B, dense | `Gemma-4-12B-it-F8.basalt`, 13.4 GiB, [source](https://huggingface.co/jesdga/Gemma-4-Basalt) | Smallest supported model; its 11.5 GiB of weights stay on the GPU, no experts in host RAM |

**Qwen4 35B A3B was removed at the owner's request** as too large for a 16 GB GPU with 32 GB of RAM (26.6 GiB on disk, 11.5–13.6 GiB of host RAM by its guide). No smaller Qwen runs on the released Basalt 0.10.0:

| Candidate | Why not |
|---|---|
| Qwen4 35B A3B at 2.0–2.75 bpw | Still 22.8–25.6 GiB, because about 10.7 GiB is a fixed table; measured quality falls with each step |
| Qwen3.8 27B, official pack | 14–16 GiB of weights on the GPU, no room for context |
| Qwen3.5 9B (community) | An altered "uncensored" model that needs a patched Basalt |
| Bonsai 2.5 27B, 2-bit (community) | Needs a fork of Basalt |

**Muse Glimmer waits for the next Basalt release.** The pack needs upstream commit `386cf02cf`, which is 210 commits after 0.10.0, the latest release on 2026-12-22. The 3.0 bpw tier is the publisher's recommendation for 16 GB on Windows without drafting (about 11.7 GiB of VRAM at 32K context). It was preferred to 2.5 bpw because its divergence from the original is about half (0.064 against 0.120, publisher's figures). `models/` holds two pairs of configurations: `basalt_config.json` with `system-factory.json` for today (Gemma 12B), and the `.muse.json` pair for later. Until then both reviewers are Gemma 4 and may share blind spots.

**The small-model targets cannot be met with Basalt 0.10.0.** Its smallest model is the 12B above. There is nothing of 1–9B for a router, planner or QA role, so none was chosen for them.

**Three models in one workflow (M4.3, [tried live on 2026-12-23](FIRST_REAL_SESSION.md)).** Basalt loads one model at a time on one GPU. With `manage_models` System Factory loads the model of each role when its turn comes and unloads its own previous one first. `models/basalt_config.managed.json` starts the server without a model (`lazy`), because a model the server loaded by itself is not System Factory's to unload. `models/system-factory.managed.json` allows loading, asks for 10,000 MiB of free VRAM and 8,000 MiB of free RAM before each load, and unloads after ten idle minutes. The two floors are cautious guesses: they did not foresee that Gemma 12B needs more. That model runs with 16,384 tokens of context: 65,536 do not fit beside the desktop, and neither 32,768 ([measurement](M7_RESULTS.md)) nor 20,480 always fitted. On 2026-12-25 it needed 626 MiB for 20,480 tokens and found 376 to 577 in four of nine attempts. Its reserve is now 256 MiB, because for a dense model the reserve is taken from what the context can use. The reserve of Gemma 26B is 1,536 MiB, because its expert cache otherwise fills the card. Without `manage_models` a workflow with three models stops at the first role whose model is not loaded.

**Still to measure:** memory beside heavier containers, and review quality against the oracle cases.
