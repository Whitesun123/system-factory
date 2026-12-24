"""Durations as text, such as 1h30m."""
import re

_DURATION = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?")


def parse_duration(text: str) -> int:
    """Minutes of a duration such as 1h30m or 45m."""
    match = _DURATION.fullmatch(text.strip())
    if match is None or not any(match.groups()):
        raise ValueError(f"not a duration: {text!r}")
    hours, minutes = (int(part or 0) for part in match.groups())
    return hours * 60 + minutes


def format_duration(minutes: int) -> str:
    """Text of a duration, without parts that are zero."""
    hours, rest = divmod(minutes, 60)
    return (f"{hours}h" if hours else "") + (f"{rest}m" if rest or not hours else "")
