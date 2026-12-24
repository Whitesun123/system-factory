# timesheet

A small library for working hours, used as the second **target repository** of System Factory.
It contains intentionally planted bugs (documented in System Factory's DEMO.md, not here).

## Installation

No dependencies beyond Python 3.11+ and pytest. Run the tests with `python -m pytest -q`.

## Shifts

A shift is a pair `(start, end)` in minutes since midnight. A shift that ends before it starts runs past midnight.
Two shifts overlap only if they share working time.
Shifts that merely touch, where one starts when the other ends, do not overlap.

## Breaks

A shift of 6 hours or more includes an unpaid break of 30 minutes.
A shift of 9 hours or more includes an unpaid break of 45 minutes.

## Overtime

Working time above 8 hours a day is overtime. Overtime of 2 hours or more needs approval.

## Durations

`parse_duration` reads durations such as `1h30m` or `45m` and returns minutes. `format_duration` writes them.
