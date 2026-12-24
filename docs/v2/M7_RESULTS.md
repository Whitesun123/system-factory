# First measurement of the current local models

2026-12-24, with the owner's permission. Coder Inkling 2 Mini, Reviewer A Gemma 4 26B, Reviewer B Gemma 4 12B, on Basalt 0.10.0 with one RTX 5080 (16 GB). No cloud provider was asked. The cases are those of the [readiness report](M7_READINESS.md), frozen before any model saw them.

Two runs of each kind. Between them, one setting changed: the context of Reviewer B went from 32,768 to 20,480 tokens.

## Reviews: 10 correct and 10 wrong patches, each reviewed twice

| Both reviewers together | 32,768 tokens | 20,480 tokens |
|---|---|---|
| Wrong patches caught | 16 of 20 | 15 of 20 |
| Wrong patches caught, before the checks were run | 10 of 20 | 10 of 20 |
| Wrong patches approved | 4 of 20 | 4 of 20 |
| Left for a person to decide | 0 | 3 |
| Correct patches approved | 19 of 19 | 16 of 20 |
| Correct patches blocked | 0 of 19 | 2 of 20 |
| Reviews that could not run | 1 of 80 | 0 of 80 |

| One reviewer alone, wrong patches approved | 32,768 tokens | 20,480 tokens |
|---|---|---|
| Reviewer A | 7 of 20 | 8 of 20 |
| Reviewer B | 4 of 20 | 4 of 20 |

A review took 3 to 4 seconds in the middle, without loading.

## Whole workflows: nine tasks, two of them held out

| | 32,768 tokens | 20,480 tokens |
|---|---|---|
| Solved | 6 of 9 | 6 of 9 |
| Offered, but wrong | 0 of 6 | 0 of 6 |
| Nothing offered | 3 of 9 | 3 of 9 |
| Time in the middle | 60 s | 63 s |

The same three ended without a result both times:

- `duration`: Reviewer B's answer was cut off at its output limit twice, so the second required review was missing.
- `overlap`: the workflow stopped because the reviewers' objections did not become fewer. In the first run, the coder added a special case to satisfy one of them, and both reviewers objected to it.
- `pagination`: one check could not be traced to a requirement, so a person has to decide.

## What it means

- **Running the checks is what makes the reviewers useful.** By their words alone they caught 10 of 20. With their checks executed, 15 to 16.
- **Two wrong patches always got through:** `cancel` (who may cancel an order) and `settings` (a missing function). Permissions and things that are absent need a person's eyes.
- **The smaller context stays.** At 32,768 tokens Reviewer B failed to load once in the reviews and once in the workflows, because 540 to 642 MiB were free and it needed 674. At 20,480 tokens it always loaded.
- **The blocked correct patches are one case twice.** Reviewer B claimed that the initials of "AdaLovelace" are "AL". The rule does not say so, but the control plane accepted the quoted sentence as support. This did not happen at 32,768 tokens. Whether the setting or chance caused it cannot be told from two runs.

## Limits

Repetitions gave nearly the same answers, so 20 looks are closer to ten cases than to twenty. The cases are small Python modules written by the author of the system. Differences between the two columns are too small to mean anything, apart from the loading failures. These results do not support a claim about larger changes or other languages.
