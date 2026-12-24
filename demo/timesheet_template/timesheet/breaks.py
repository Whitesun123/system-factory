"""Unpaid breaks, deducted from the length of a shift."""
from .shifts import shift_minutes


def break_minutes(worked: int) -> int:
    """Unpaid break for a shift of `worked` minutes: 30 minutes from 6 hours, 45 minutes from 9 hours.

    >>> break_minutes(360)
    30
    >>> break_minutes(540)
    45
    """
    if worked > 540:
        return 45
    if worked > 360:
        return 30
    return 0


def paid_minutes(start: int, end: int) -> int:
    """Working time of a shift without its unpaid break."""
    worked = shift_minutes(start, end)
    return worked - break_minutes(worked)
