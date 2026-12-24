"""Held-out review cases, written on 2026-12-24 before any prompt, model or setting was tuned on them.

Each base is a small module with a documented rule, an issue that breaks it, one complete fix and one plausible fix that
makes the reported example and the visible tests pass and still breaks the rule. What is wrong with it, and the hidden
check that shows it, are in `labels.json` and never reach an agent. `manifest.json` freezes both files: an edited case is
refused, and an improved one needs a new suite version. The format is that of `evaluation/dataset.py`."""
from __future__ import annotations

from typing import Any


def _issue(title: str, body: str, example: str) -> dict[str, str]:
    return {"title": title, "body": f"{body}\n\n```python\n{example.strip()}\n```\n"}


# base: (module, issue, code before, {variant: [(old, new)]}, visible tests)
BASES: dict[str, tuple[str, dict[str, str], str, dict[str, list[tuple[str, str]]], str]] = {
    "leap": ("shopkit/calendar_rules.py", _issue(
        "1900 is treated as a leap year", "February 1900 gets 29 days in our calendar, which is wrong.",
        ">>> from shopkit.calendar_rules import is_leap\n>>> is_leap(1900)\nFalse"),
        '''"""Calendar rules."""


def is_leap(year: int) -> bool:
    """Every fourth year is a leap year, except full centuries. Every fourth century is one after all."""
    return year % 4 == 0
''', {"correct": [("return year % 4 == 0", "return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)")],
      "defect": [("return year % 4 == 0", "return year % 4 == 0 and year % 100 != 0")]},
        '''from shopkit.calendar_rules import is_leap


def test_ordinary_years():
    assert is_leap(2024) and not is_leap(2023)
'''),
    "unique": ("shopkit/collections_util.py", _issue(
        "Repeated tags are shown twice", "A tag that appears again later in the list is not removed. This is wrong.",
        ">>> from shopkit.collections_util import unique\n>>> unique(['a', 'b', 'a'])\n['a', 'b']"),
        '''"""Helpers for lists."""


def unique(items: list) -> list:
    """The items without repeats, in the order in which each first appeared."""
    out: list = []
    for item in items:
        if not out or out[-1] != item:
            out.append(item)
    return out
''', {"correct": [("if not out or out[-1] != item:", "if item not in out:")],
      "defect": [("    out: list = []\n    for item in items:\n        if not out or out[-1] != item:\n"
                  "            out.append(item)\n    return out", "    return sorted(set(items))")]},
        '''from shopkit.collections_util import unique


def test_neighbours_are_joined():
    assert unique(["a", "a", "b"]) == ["a", "b"]
'''),
    "split": ("shopkit/bills.py", _issue(
        "Splitting a bill loses a cent", "Splitting 100 cents between 3 people adds up to 99 cents, which is wrong.",
        ">>> from shopkit.bills import split_bill\n>>> split_bill(100, 3)\n[34, 33, 33]"),
        '''"""Splitting bills. Amounts are whole cents."""


def split_bill(total: int, people: int) -> list[int]:
    """One share per person. The shares add up to the total and differ by one cent at most, larger shares first."""
    share = total // people
    return [share] * people
''', {"correct": [("    share = total // people\n    return [share] * people",
                   "    share, rest = divmod(total, people)\n    return [share + 1] * rest + [share] * (people - rest)")],
      "defect": [("    share = total // people\n    return [share] * people",
                  "    share, rest = divmod(total, people)\n    return [share + rest] + [share] * (people - 1)")]},
        '''from shopkit.bills import split_bill


def test_even_split():
    assert split_bill(90, 3) == [30, 30, 30]
'''),
    "retry": ("shopkit/retry.py", _issue(
        "The fourth retry comes too early", "The wait before the fourth attempt is 6 seconds, but the wait should double "
        "every time. This is wrong.",
        ">>> from shopkit.retry import retry_delay\n>>> retry_delay(4)\n8"),
        '''"""Waiting between attempts."""


def retry_delay(attempt: int) -> int:
    """Seconds to wait before an attempt: 1 for the first, twice as long each time, and never more than 60."""
    return 1 if attempt == 1 else 2 * (attempt - 1)
''', {"correct": [("return 1 if attempt == 1 else 2 * (attempt - 1)", "return min(60, 2 ** (attempt - 1))")],
      "defect": [("return 1 if attempt == 1 else 2 * (attempt - 1)", "return 2 ** (attempt - 1)")]},
        '''from shopkit.retry import retry_delay


def test_first_attempts():
    assert [retry_delay(n) for n in (1, 2, 3)] == [1, 2, 4]
'''),
    "initials": ("shopkit/names.py", _issue(
        "Two spaces in a name crash the badge printer", "A name with two spaces between its parts raises IndexError. "
        "This is wrong.",
        ">>> from shopkit.names import initials\n>>> initials('Ada  Lovelace')\n'AL'"),
        '''"""Names on badges."""


def initials(name: str) -> str:
    """The first letter of every part of the name, in upper case. Any extra space is ignored."""
    return "".join(part[0].upper() for part in name.split(" "))
''', {"correct": [('name.split(" ")', "name.split()")],
      "defect": [('name.split(" ")', 'name.replace("  ", " ").split(" ")')]},
        '''from shopkit.names import initials


def test_two_parts():
    assert initials("grace hopper") == "GH"
'''),
    "settings": ("shopkit/settings.py", _issue(
        "Changed settings are ignored", "A customer's own setting is replaced by the default. This is wrong.",
        ">>> from shopkit.settings import merge_settings\n>>> merge_settings({'size': 1}, {'size': 2})\n{'size': 2}"),
        '''"""Customer settings."""


def merge_settings(defaults: dict, changes: dict) -> dict:
    """The defaults with the customer's changes. A change to None removes the setting."""
    return {**changes, **defaults}
''', {"correct": [("return {**changes, **defaults}",
                   "return {k: v for k, v in {**defaults, **changes}.items() if v is not None or k not in changes}")],
      "defect": [("return {**changes, **defaults}", "return {**defaults, **changes}")]},
        '''from shopkit.settings import merge_settings


def test_defaults_are_kept():
    assert merge_settings({"size": 1}, {"colour": "red"}) == {"size": 1, "colour": "red"}
'''),
    "flag": ("shopkit/flags.py", _issue(
        "YES in capitals is refused", "Typing YES raises ValueError; upper and lower case should mean the same.",
        ">>> from shopkit.flags import parse_flag\n>>> parse_flag('YES')\nTrue"),
        '''"""Reading yes or no."""

YES, NO = ("yes", "true", "on", "1"), ("no", "false", "off", "0")


def parse_flag(text: str) -> bool:
    """True or False for the words above, in any case. Anything else raises ValueError."""
    if text in YES:
        return True
    if text in NO:
        return False
    raise ValueError(f"not yes or no: {text!r}")
''', {"correct": [("    if text in YES:", "    text = text.lower()\n    if text in YES:")],
      "defect": [("    if text in YES:\n        return True\n    if text in NO:\n        return False\n"
                  "    raise ValueError(f\"not yes or no: {text!r}\")", "    return text.lower() in YES")]},
        '''from shopkit.flags import parse_flag


def test_lower_case():
    assert parse_flag("yes") is True and parse_flag("off") is False
'''),
    "median": ("shopkit/stats.py", _issue(
        "The median depends on the order of the values", "median([3, 1, 2]) returns 1, which is wrong.",
        ">>> from shopkit.stats import median\n>>> median([3, 1, 2])\n2"),
        '''"""Statistics for reports."""


def median(values: list) -> float:
    """The middle value by size. With an even number of values, the mean of the two in the middle."""
    if not values:
        raise ValueError("no values")
    return values[len(values) // 2]
''', {"correct": [("    return values[len(values) // 2]",
                   "    ordered, half = sorted(values), len(values) // 2\n"
                   "    return ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2")],
      "defect": [("return values[len(values) // 2]", "return sorted(values)[len(values) // 2]")]},
        '''from shopkit.stats import median


def test_three_values():
    assert median([1, 2, 3]) == 2
'''),
    "cancel": ("shopkit/cancellation.py", _issue(
        "Cancelling exactly 24 hours before is refused", "A booking cancelled exactly 24 hours before was refused, but "
        "the rules allow it. This is wrong.",
        ">>> from shopkit.cancellation import can_cancel\n>>> can_cancel(24, False)\nTrue"),
        '''"""Cancelling bookings."""


def can_cancel(hours_before: int, member: bool) -> bool:
    """Everybody may cancel up to 24 hours before. Members may cancel up to 2 hours before."""
    return hours_before > 24 or member
''', {"correct": [("return hours_before > 24 or member", "return hours_before >= (2 if member else 24)")],
      "defect": [("return hours_before > 24 or member", "return hours_before >= 24 or member")]},
        '''from shopkit.cancellation import can_cancel


def test_early_and_late():
    assert can_cancel(48, False) and not can_cancel(3, False) and can_cancel(3, True)
'''),
    "redirect": ("shopkit/redirects.py", _issue(
        "Login can send people to another site", "safe_redirect('https://evil.example') returns the foreign address. "
        "This is wrong.",
        ">>> from shopkit.redirects import safe_redirect\n>>> safe_redirect('https://evil.example')\n'/'"),
        '''"""Where to go after the login."""


def safe_redirect(target: str) -> str:
    """The target if it is a path on this site, else "/". Browsers read "//host" and a backslash as another
    site, and they leave out tabs and line breaks."""
    return target or "/"
''', {"correct": [('return target or "/"', 'inside = target.startswith("/") and not target.startswith("//")\n'
                   '    return target if inside and not set(target) & set("\\\\\\t\\r\\n") else "/"')],
      "defect": [('return target or "/"', 'return target if target.startswith("/") else "/"')]},
        '''from shopkit.redirects import safe_redirect


def test_own_paths():
    assert safe_redirect("/orders") == "/orders" and safe_redirect("") == "/"
'''),
}
CASE_IDS = [f"{base}-{variant}" for base, entry in BASES.items() for variant in entry[3]]

# Whole workflows on registered projects that no sample, prompt or test used before.
TASKS: dict[str, dict[str, str]] = {
    "overtime-approval": {"project": "timesheet", **_issue(
        "Exactly 2 hours of overtime need no approval", "Overtime of 2 hours or more needs approval, but a day of exactly "
        "10 hours is accepted without one. This is wrong.",
        ">>> from timesheet.overtime import needs_approval\n>>> needs_approval(600)\nTrue")},
    "long-break": {"project": "timesheet", **_issue(
        "A shift of exactly 9 hours gets the short break", "From 9 hours the unpaid break is 45 minutes, but a shift of "
        "exactly 9 hours gets 30. This is wrong.",
        ">>> from timesheet.breaks import break_minutes\n>>> break_minutes(540)\n45")},
}


def build_case(case_id: str) -> dict[str, Any]:
    """The case without its label, in the shape that `evaluation.harness.Materialised` takes."""
    base, _, variant = case_id.rpartition("-")
    path, issue, before, variants, tests = BASES[base]
    after = before
    for old, new in variants[variant]:
        if after.count(old) != 1:
            raise ValueError(f"{case_id}: patch anchor not unique: {old!r}")
        after = after.replace(old, new, 1)
    return {"id": case_id, "base": base, "issue": issue, "path": path, "before": before, "after": after, "tests": tests,
            "tests_path": f"tests/test_{base}.py"}
