from timesheet.shifts import overlaps, shift_minutes


def test_shift_minutes():
    assert shift_minutes(540, 1020) == 480
    assert shift_minutes(1320, 360) == 480


def test_overlaps():
    assert overlaps((480, 720), (600, 900))
    assert not overlaps((480, 600), (720, 900))
    assert not overlaps((480, 600), (600, 900))
