from timesheet.overtime import needs_approval, overtime_minutes


def test_overtime():
    assert overtime_minutes(450) == 0
    assert overtime_minutes(540) == 60


def test_needs_approval():
    assert not needs_approval(540)
    assert needs_approval(660)
