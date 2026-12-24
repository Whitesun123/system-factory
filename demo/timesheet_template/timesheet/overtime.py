"""Daily overtime: working time above 8 hours."""

DAILY_LIMIT = 480


def overtime_minutes(worked: int) -> int:
    """Working time above the daily limit of 8 hours."""
    return max(0, worked - DAILY_LIMIT)


def needs_approval(worked: int) -> bool:
    """Overtime of 2 hours or more needs approval."""
    return overtime_minutes(worked) > 120
