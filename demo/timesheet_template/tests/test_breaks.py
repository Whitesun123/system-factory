from timesheet.breaks import break_minutes, paid_minutes


def test_break_minutes():
    assert break_minutes(300) == 0
    assert break_minutes(480) == 30
    assert break_minutes(600) == 45


def test_paid_minutes():
    assert paid_minutes(540, 1020) == 450
