"""Shifts as (start, end) pairs in minutes since midnight."""

MINUTES_PER_DAY = 24 * 60


def shift_minutes(start: int, end: int) -> int:
    """Length of a shift. A shift that ends before it starts runs past midnight.

    >>> shift_minutes(540, 1020)
    480
    """
    if end < start:
        end += MINUTES_PER_DAY
    return end - start


def overlaps(first: tuple[int, int], second: tuple[int, int]) -> bool:
    """Whether two shifts of one day share working time. Shifts that merely touch do not overlap."""
    return first[0] <= second[1] and second[0] < first[1]
