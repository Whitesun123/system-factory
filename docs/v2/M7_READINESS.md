# M7 readiness: evaluation, rollout and rollback

2026-12-24. The means to judge a model configuration exist and were tried without a model. **There is no fresh result for the current models, so nothing here supports promoting them.** Measuring them needs the owner's permission to load models ([next step](#what-the-owner-decides)).

**Update, the same day:** the measurement was permitted and made. See the [results](M7_RESULTS.md).

## What was built

- **Frozen cases** ([heldout](../../evaluation/heldout/cases.py)): ten small modules, each with a correct and a wrong patch. Both repair the reported example and pass the visible tests. Only the wrong one breaks another part of the stated rule. Two further held-out tasks go through whole workflows. A [manifest](../../evaluation/heldout/manifest.json) holds a hash of every case, label and hidden check, and a changed one is refused.
- **Runs** in the data directory, never among the published results: planned trials first, then one receipt per answer, one line per result and a hash of the plan, results and receipts at the end. The run records every model a request may go to, limits, sampling, prompts, a hash of System Factory's own code, sandbox image and tool versions.
- **Rescoring** reads recorded answers and scores them with the present code. No provider is constructed.
- **Reports** with a denominator beside each figure. **Comparisons** use only trials that both runs completed for the same case. They name what differed, list each new false approval and each trial that got lost, and never recommend a promotion.
- **Rollout rehearsal** ([script](../../scripts/rehearse_rollout.py)) with version 1 from Git.

```
python -m systemfactory evaluate verify                 # frozen cases and published history
python -m systemfactory evaluate run                    # held-out reviews, simulated reviewers
python -m systemfactory evaluate run --suite tasks      # whole workflows, simulated
python -m systemfactory evaluate rescore v1             # the published answers, scored again
python -m systemfactory evaluate compare RUN RUN
python scripts/rehearse_rollout.py                      # version 1 to 2 and back
```

The dashboard's Evaluations page shows and compares the runs. It cannot start one.

## What was observed

| Check | Result |
|---|---|
| Labels of the 20 held-out cases against their hidden checks | 20 of 20 agree. The unpatched module fails every one. |
| Hidden checks of the nine tasks against the smallest change that does what the issue asks | 9 of 9 pass, and fail without it |
| Published evaluation and evidence files | 198 of 198 unchanged |
| Version 1 answers scored again (93 recorded reviews and the rule-based reviewers) | 236 of 236 decisions as published |
| Simulated reviewers on the held-out cases | 10 of 10 wrong patches approved, 10 of 10 correct ones approved |
| Simulated workflows on the nine tasks | 6 solved, 1 offered but wrong (`checkout`), 2 ended without a result (`duration`, `coupon`) |
| Rollout rehearsal | 13 of 13 steps hold |

The simulated rows test the pipeline. They say nothing about a model. They do show that the cases are hard enough to matter: the rule-based reviewers, visible tests and quality gate together let every wrong patch through.

## Independent review

Three reviewers read the code before the results above were made. They reported 15 high findings, some of them twice, and 26 of lower weight. The ones that would have changed a conclusion:

- **Labels.** One "correct" patch still let an address with a tab lead to another site. One held-out task was judged by a check that also asked for the repair of an unrelated bug. A new test that applies the smallest correct change to every task then found the same fault in a sample task. Corrected and frozen again as version 2026-12-24.3, before any model saw a case.
- **Real calls without permission.** With `SF_REVIEWERS` set on the machine, a run without `--real` could have asked real models and called the result simulated. The recorded run made no model call. Now the simulated agents are named explicitly, and the stored policy is read back before any work starts.
- **Lost denominators.** Scoring an interrupted run again dropped the trials that had no answer. The plan and the problems of the source are now carried over.
- **Records.** The plan was not sealed, and one damaged run broke the list of all runs.
- **The page** offered earlier runs as "later" ones, and showed a failed request as "there is nothing".

All high findings and nearly all others were fixed with tests. Left open: nothing limits how many runs a data directory may hold (the page lists the newest 100).

## Rollout and rollback

1. Decide every version 1 result that is still waiting. Version 2 shows it and lets you reject it, but **refuses to approve it**: version 1 did not record which commit its gate had checked.
2. Stop every process and copy the whole data directory. It stores absolute paths, so the copy is a backup to put back in the same place, not a second installation.
3. Start version 2. It migrates the database and first writes `backups/*.v0.pre-migration.*.db`. Workflows use the version 2 models only if they were started with a configuration.
4. To go back, stop everything and put that database in place of `systemfactory.db`. Version 1 then works again. Work done after the migration is not in it. Version 1 can read a migrated database but not write to it.

## Gaps

- **No model was asked.** Quality, latency, throughput and memory of the current Basalt models are unmeasured on these cases. The code path was run against a scripted server only.
- **The cases have the same author as the system.** They were frozen before any model saw them, but they are small, synthetic Python modules. They do not represent large changes, other languages or real repositories. Cases chosen by the owner would weigh more.
- **Twenty cases detect only large differences.** Zero false approvals in ten wrong patches is still compatible with a true rate of up to about 26% (95%, one-sided). Repetitions measure variation, not more cases.
- **Seed support is not verified** for any provider, so repeated trials are needed.
- **Of the version 2 provider adapters, only Basalt was used with a live server.** Evaluations with a cloud provider are refused until M8.
- **Peak memory is that of the whole machine**, read once a second. Short peaks can be missed.
- The rehearsal used the simulated runtime and small samples, on Windows.

## What the owner decides

A first real measurement: the current configuration on the 20 held-out cases, both reviewers, two repetitions, one model at a time. Then the same with one thing changed, for example one reviewer's model. The command needs both `--config FILE` and `--real`.
