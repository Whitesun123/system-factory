"""Which configured target takes a role's request. Pure decisions: equal inputs give equal routes, nothing is contacted.

Two separate questions. `select` picks the starting target among the primary and the role's shortlist, by profile.
`fallback` names the next target after a provider failure, only from the ordered alternatives and only for a reason
the operator listed there. No list means no choice and no switch. Quality claims come from the configuration's
measurements; when they do not cover every candidate the configured order decides and the route says so."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from fractions import Fraction

from ..config.schema import Assignment, Measurement, Target
from ..contracts import Complexity, FallbackReason, Profile
from .ports import Assessment, Excluded, Problem, Route

BROAD_TARGETS = 4  # from this many files on, a change is broad
MIN_CASES = 10     # fewer measured cases do not rank anything


@dataclass(frozen=True, slots=True)
class TaskFacts:
    """What the controller already knows about a task. No model contributes to it."""
    target_files: int
    revision: bool
    has_example: bool


def assess(facts: TaskFacts) -> Assessment:
    if facts.target_files < 1:
        raise ValueError("a task without target files has no scope to assess")
    files = f"{facts.target_files} target file{'s' if facts.target_files > 1 else ''}"
    factors = (files, *(("a prior revision",) if facts.revision else ()),
               "a reproduction test" if facts.has_example else "no reproduction test")
    if facts.target_files >= BROAD_TARGETS:
        return Assessment("high", factors)
    localized = facts.target_files == 1 and facts.has_example and not facts.revision
    return Assessment("low" if localized else "medium", factors)


def select(assignment: Assignment, profile: Profile, assessment: Assessment | None, problem: Problem,
           loaded: Collection[tuple[str, str]] | None = None) -> Route | None:
    """The starting target, or None when the request suits no candidate. `loaded` names the resident models as
    (provider, model) when System Factory manages them; then the time of a load counts as time."""
    eligible, excluded = _split((assignment.primary, *assignment.shortlist), problem)
    if not eligible:
        return None
    if not assignment.shortlist:
        reason = "the only configured starting target"
    elif len(eligible) == 1:
        reason = "the only candidate that can take this request"
    else:
        eligible, reason = _rank(eligible, profile, assessment.complexity if assessment else None, loaded)
    return Route(eligible[0], profile, assessment, (reason,), excluded)


def fallback(assignment: Assignment, route: Route, failure: FallbackReason,
             tried: Collection[tuple[str, str, str | None, str | None]], problem: Problem) -> Route | None:
    """The first untried alternative that names this failure and can take the request, or None: stop."""
    permitted = tuple(a.target for a in assignment.alternatives
                      if failure in a.reasons and a.target.key not in tried)
    eligible, excluded = _split(permitted, problem)
    if not eligible:
        return None
    return Route(eligible[0], route.profile, route.assessment,
                 (f"configured alternative for '{failure}'",), excluded, route.target, failure)


def _split(targets: tuple[Target, ...], problem: Problem) -> tuple[tuple[Target, ...], tuple[Excluded, ...]]:
    found = [(t, problem(t)) for t in targets]
    return tuple(t for t, why in found if why is None), tuple(Excluded(t, why) for t, why in found if why is not None)


def _rank(targets: tuple[Target, ...], profile: Profile,
          complexity: Complexity | None,
          loaded: Collection[tuple[str, str]] | None) -> tuple[tuple[Target, ...], str]:
    if complexity is None:
        return targets, "configured order: the task's complexity is unknown"
    pool, note = targets, ""
    if profile == "balanced":
        suited = tuple(t for t in targets if complexity in t.suits)
        if suited:
            pool, note = suited, f"suited to {complexity} complexity; "
    if len(pool) == 1:
        return pool, f"the only candidate {note.removesuffix('; ')}"
    if profile == "economy" and all(t.price for t in pool):
        return tuple(sorted(pool, key=_highest_cost)), f"{note}economy ranks by the most a full request can cost"
    common = _comparable(pool, complexity)
    if common is None:
        return pool, (f"{note}configured order: no suite measured every candidate at {complexity} complexity "
                      f"with at least {MIN_CASES} cases")
    suite, figures = common
    loads = _loads(pool, loaded)
    ordered = tuple(sorted(pool, key=lambda t: _score(figures[t.key], profile, loads[t.key] if loads else 0.0)))  # stable: ties keep the order
    aim = "correct results, then false approvals, then time" if profile == "quality" else "time"
    swap = "" if loaded is None else ("; time includes loading" if loads else
                                      "; loading is not counted: its time is not measured for every candidate")
    return ordered, f"{note}{profile} ranks by {aim} in suite {suite}{swap}"


def _highest_cost(t: Target) -> int:
    return t.price.cost(t.context_limit - t.max_output_tokens, t.max_output_tokens) if t.price else 0


def _loads(targets: tuple[Target, ...],
           loaded: Collection[tuple[str, str]] | None) -> dict[tuple[str, str, str | None, str | None], float] | None:
    """Seconds until each could start, or None: a load time that is missing for one is not guessed for any."""
    if loaded is None:
        return None
    waits = {t.key: 0.0 if (t.provider_id, t.model_id) in loaded else t.load_seconds for t in targets}
    known = {k: v for k, v in waits.items() if v is not None}
    return known if len(known) == len(waits) else None


def _score(m: Measurement, profile: Profile, load: float) -> tuple[Fraction | float, ...]:
    # money is not a factor here: local targets are free, and `economy` ranks paid ones by price before it comes to this
    if profile == "quality":
        return -Fraction(m.correct, m.cases), Fraction(m.false_approvals, m.cases), m.median_seconds + load
    return (m.median_seconds + load,)


def _comparable(targets: tuple[Target, ...], complexity: Complexity) -> tuple[
        str, Mapping[tuple[str, str, str | None, str | None], Measurement]] | None:
    """One suite that measured all of them on such tasks. Figures of different suites are never compared."""
    tables = [{m.suite: m for m in t.measurements if m.complexity == complexity and m.cases >= MIN_CASES}
              for t in targets]
    shared = set.intersection(*(set(t) for t in tables))
    if not shared:
        return None
    suite = min(shared, key=lambda s: (-min(t[s].cases for t in tables), s))
    return suite, {t.key: table[suite] for t, table in zip(targets, tables, strict=True)}
