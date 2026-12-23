# First real inference session · 2026-12-23

Three models ran on a real Basalt server for the first time, one after the other and then together in one workflow. The owner authorized the session. Everything was local: no download, no cloud call, no publication.

**Result.** All three models load, answer, follow a reply schema, read a nearly full context and unload. A workflow with all three fixed a real defect in a disposable repository, in containers, and stopped for a person's approval. One model did not fit with the planned settings and needed a smaller context. Three display defects were found, fixed and checked against the live server.

## Setup

| Item | Value |
|---|---|
| Machine | GeForce RTX 5080 (16,303 MiB, limit 400 W), 32 GB RAM, Windows 11, driver 621.47 |
| Server | Basalt 0.10.0, one GPU, started with nothing loaded (`lazy`), loopback only |
| Before the first load | about 2,230 MiB of VRAM used by the desktop, 58 W, 41 °C, 18.7 GB of RAM used, 13 GB free |
| Recording | hardware four times a second, first tokens from arrival times, speeds from the server's own figures |

| Role | Model | Context | KV | Reasoning |
|---|---|---|---|---|
| Coder | Inkling 2 Mini, 26B, NVFP4 | 65,536 | int8 | low |
| Reviewer A | Gemma 4 26B A4B, NVFP4 | 65,536 | fp8 | none |
| Reviewer B | Gemma 4 12B, FP8 | 32,768 (planned: 65,536) | fp8 | none |

## Loading and unloading

| | Inkling | Gemma 26B | Gemma 12B |
|---|---|---|---|
| First load | 21.2 s | 7.9 s | 5.5 s |
| Later loads | 13.6–14.0 s (3) | 7.8–7.9 s (3) | 5.5–5.7 s (4) |
| Unloading | 1.8–3.4 s (4) | 1.4–1.9 s (4) | 0.6 s (2 timed) |

Only Inkling's first load read a file that was probably not in the file cache. The other first loads are not known to be cold.

## Memory, temperature and power

Totals for the whole machine, over all of a model's individual tests including the pauses between them.

| | Inkling | Gemma 26B | Gemma 12B |
|---|---|---|---|
| VRAM, peak / average | 15,509 / 15,393 MiB | 14,962 / 14,593 MiB | 15,938 / 15,705 MiB |
| Weights in system RAM (server's figure) | 8,289 MiB of experts | 4,594 MiB of experts | 1.9 GiB |
| System RAM used, peak | 29.1 GB (2.8 GB free) | 25.1 GB (6.8 GB free) | 21.6 GB (10.4 GB free) |
| GPU temperature, peak / average | 67 / 51 °C | 68 / 57 °C | 68 / 59 °C |
| GPU power, peak / average | 292 / 148 W | 274 / 185 W | 327 / 231 W |
| Power during long answers, average | 191–222 W | 209–226 W | 219–223 W |

RAM figures are thousands of MiB. Basalt fills free VRAM with copies of experts, so for the two expert models the peak shows what was available, not what the model needs.

## Speed

| | Inkling | Gemma 26B | Gemma 12B |
|---|---|---|---|
| Generation, long answers | 146–166 tokens/s | 220–233 tokens/s | 124–148 tokens/s |
| Generation, short answers | 106–123 tokens/s | 179–196 tokens/s | 123–135 tokens/s |
| First token, short question | 0.28–0.30 s | 0.15–0.17 s | 0.07–0.09 s |
| First visible text, short question | 0.67–0.84 s (it reasons first) | the same | the same |
| First token, first request after a load | 0.94 s | 1.14 s | 1.08 s |
| Reading a long prompt | 6,480 tokens/s | 5,950 tokens/s | 5,050 tokens/s |

Two long and three short answers per model: enough to see the order of magnitude, not a ranking. All models draft tokens ahead, so speed depends on the text.

## Context

| | Inkling | Gemma 26B | Gemma 12B |
|---|---|---|---|
| Largest prompt read | 56,330 tokens (86% of the context) | 47,959 (73%) | 26,855 (82%) |
| Time to the first token there | 8.9 s | 8.1 s | 5.4 s |
| Found the planted word in the middle | yes | yes | yes |
| Text per token (Python source) | 3.1 characters | 3.6 | 3.5 |
| Used by workflow calls | 2–5% | 4–5% | 6–9% |

One word in one place is a check that the context is read, not a measure of quality at that length.

## The workflow

Sample "free shipping at exactly $50" in a disposable repository, submitted through the dashboard's interface. 132 seconds from submission to the request for approval.

1. The coder listed the files, read two of them and submitted a correction of the shipping rule in its fourth turn. The reproduction test and the full suite passed.
2. Both reviewers approved the patch. Their own checks, executed against the code, showed that `bulk_discount_percent(10)` returned 0 instead of the documented 5.
3. The rules, not the verdicts, sent the work back: a confirmed failing check blocks whatever a reviewer says.
4. The coder corrected the second defect in one turn. All tests and all checks then passed, and both reviewers approved.
5. The workflow stopped at the human gate. **Nobody has approved it.**

| | Workflow 1 | Workflow 2 (check of the fixes) |
|---|---|---|
| Sample | shipping | last item missing from every page |
| Rounds | 2 | 1 |
| Model calls | 9 | 3 |
| Tokens in / out | 19,595 / 4,278 | 4,320 / 1,622 |
| Total | 132 s | 61 s |
| Loading and unloading | 62 s (47%) | 32 s (51%) |
| Model calls | 36 s | 12 s |
| Test runs, all in containers | 42 runs, 22 s | 22 runs, 12 s |
| State | waits for approval | waits for approval |

About half of the time goes into changing models. The least free RAM in either workflow was 2.8 GB.

## The visualization

A browser watched the live page during both workflows and noted what it drew up to ten times a second.

- The page never showed a model as loaded before the server had confirmed it, in either workflow.
- A change appeared after 0.3–0.4 s on average and 0.6 s at most. Some states of about one second fell between two samples.
- Inkling's expert use reached the view as measured activity. For Gemma 26B Basalt supplies no such map, and the page says so. For the dense Gemma 12B it reports where weights lie, which is not shown as activity.
- Seven failed loads were reported to the page as failed. The page itself was not being watched at that time.
- Reading live figures costs nothing measurable: 141.1 tokens/s with it, 141.5 without (five runs each, spread 0.4–0.7).

## Found and changed

| Finding | What was done |
|---|---|
| **Gemma 12B did not load with 65,536 tokens:** it needed 802 MiB for the context and about 200 MiB were left. Basalt's guide says about 73,700 tokens for 16 GB, without a desktop using 2 GB. | 32,768 tokens and 512 MiB of spare VRAM for this model, in the local configuration. It loads, with as little as 313 MiB of VRAM free at the peak. |
| **The free-memory floor did not predict this.** 10,000 MiB were free, the model took about 13,500 even with the smaller context. The load failed after 5.6 s, honestly and with nothing sent. | Done afterwards: measured needs per model, see the addendum. |
| **A long input was refused** because System Factory assumes one token per byte until a ratio is measured. | 2.0 bytes per token configured. The measured ratios are 2.9 to 3.6. |
| A reviewer was shown as reviewing before its turn, and a role whose model was loading as waiting for the GPU. | Fixed, with tests, and seen correct in workflow 2. |
| For about 1.4 s the page called a model loaded that was already being unloaded. | Fixed: a newer observation of the server wins over the record of a finished call. |
| A model unloaded from the command line stayed "loaded" on the page. | Fixed: the dashboard follows the shared register of loaded models. |

## Compatibility with Basalt 0.10.0

- Load, unload, model list, health, slots and metrics replies have the form that the scripted server assumed. No adapter change was needed.
- Reply schemas are followed exactly by all three models. The coder's reasoning arrives in a field of its own and is not stored.
- Load progress is a number only while weights are placed: after 6 to 15 seconds for Inkling, after 1 to 2 for the Gemma models. Before that the server reports none, and the page shows none.
- A prompt over the context is refused with a clear error and never cut.
- A chat request to an unloaded model makes Basalt load it. System Factory always loads first, so this affects only other clients.

## Limits of this session

- One machine, one evening, few repetitions. Two easy samples say nothing about the quality of the models on hard ones.
- Both reviewers are Gemma 4 and may share blind spots. Both approved the first patch although their own checks failed.
- The recorder and an open dashboard ran beside the models.
- A server crash or a stop during a real load and unloading after the idle time were tried afterwards, see the addendum.

## Addendum, later on 2026-12-23: interrupted loads and measured needs

The same server and models, one scripted run of 79 seconds, each case once.

| Case | Result |
|---|---|
| Gemma 12B with an exaggerated footprint of 14,778 MiB, 13,922 free | Refused before anything was sent to the server |
| Stop five seconds into loading Inkling | The caller got its answer in 0.3 s. The server went on loading, and the change stayed recorded as open |
| Next call, for another model | Waited for the open load to end, unloaded Inkling as its own, loaded Gemma 12B. 32.7 s in all |
| Server killed four seconds into loading Gemma 26B | Reported as a lost connection, nothing sent to a model, the change stayed open |
| Call while the server was gone | Refused with the reason |
| Call after the server's restart | The open change was closed, nothing old was claimed, and the model loaded in 7.6 s |
| Idle time of 12 seconds | Unloaded after 17 s; the server confirmed that nothing was loaded |

Measured needs now stand in the [configuration](../../models/system-factory.managed.json): RAM taken by a load (10,500, 7,650 and 4,050 MiB), load times, and the footprint of the dense 12B (13,470 MiB: 11,776 of weights and 401 for the context by the server's figures, the rest is the remainder of the observed total). The two models with experts have no VRAM footprint, because Basalt fits them to the memory it finds; the floor of 10,000 MiB still applies to them.

A round with three different models needs three loads. That can only become less with fewer models. The router now counts the load time when it has a choice of models.

## Next

Compare review quality on the oracle cases.
