# M5 report: projects, proposals and evidence

2026-12-23. No model ran for this milestone. The models in the demonstrations are scripted replies from a local test
server. The code changes, tests, checks, Git commits and Docker containers in them are real.

## What M5 added

- **A second project.** `timesheet` stands beside `shopcart`, each with its reviewed base commit, test command and sandbox
  image. Work always starts from that commit. Submit to it with `--project timesheet`, a sample, or the project choice in the
  dashboard.
- **Planner and tester proposals.** A configuration may give the `planner` and `qa` roles a model. Rules decide whether a
  proposal counts. Without such an assignment both roles stay deterministic, as before.
- **Limits for the coder**, and an early stop when it repeats a refused action.
- **A receipt for every check**, exported as `check-receipts.json`, and proof that both reviewers judged the same candidate
  from identical input.

The decisions are D77 to D82 in [DECISIONS](DECISIONS.md).

## Demonstrations

All use the `breaks` task of the second project and run in Docker ([test_m5_evidence.py](../../tests/v2/test_m5_evidence.py)).
The issue reports a missing break at exactly 6 hours. The README also demands 45 minutes at exactly 9 hours, which the code
gets wrong too.

| Case | What happens | Result |
|---|---|---|
| Revision | The first patch fixes only the 6-hour limit. Reviewer B and the tester each check 9 hours, and both checks fail when run. The coder gets the failed check, corrects the patch, and every stored check runs again. | Iteration 1 `revise`, iteration 2 `pass`, waiting for a person |
| Stall | The coder submits the same edit, which matches nothing in the file, three times. | Stopped at the third, `stalled`, handed to a person |
| Unresolved: disagreement | Reviewer A expects 45 at 9 hours, reviewer B expects 30. | `unresolved`, handed to a person |
| Unresolved: undocumented claim | Reviewer B expects a break of 5 minutes at 0 hours, which no requirement says. | `unresolved`, handed to a person. The receipt names no requirement |
| Unusable tester | The tester repeats a check for a requirement that does not exist. | Blocked before any code is written |

## Limits of this evidence

- No real planner or tester model has been tried. How often one proposes something useful is unknown.
- A check must cite a sentence that exists, but no rule can prove that its expected result follows from that sentence. A wrong
  expectation costs a revision or stops the workflow. It cannot approve anything.
- Both projects need only pytest. A project with other dependencies needs its own reviewed image.
- Projects are added in code. There is no way to register one from the dashboard or the API.
- Feature requests stay blocked until M8.
