import pytest

from timesheet.durations import format_duration, parse_duration


def test_round_trip():
    for text in ("45m", "2h", "1h30m"):
        assert format_duration(parse_duration(text)) == text


def test_invalid():
    with pytest.raises(ValueError):
        parse_duration("soon")
