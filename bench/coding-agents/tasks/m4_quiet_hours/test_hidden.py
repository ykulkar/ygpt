import copilot as c, datetime as dt
from zoneinfo import ZoneInfo
J = ZoneInfo("Asia/Tokyo")
q = lambda h, m, prio=2, day="2026-04-05": c.Engine.is_quiet(None, dt.datetime.fromisoformat(day).replace(hour=h, minute=m, tzinfo=J), prio)
def test_default():
    assert q(23, 0) and q(2, 0) and q(6, 29) and not q(6, 30) and not q(22, 59)
def test_early():
    d = c.CFG["early_dates"][0]
    assert not q(5, 30, 1, d) and q(5, 29, 1, d) and q(6, 0, 2, d)
def test_configurable_same_day():
    c.CFG["quiet_start"], c.CFG["quiet_end"] = "13:00", "14:30"
    try:
        assert q(13, 0) and q(14, 29) and not q(14, 30) and not q(12, 59) and not q(23, 30)
    finally:
        c.CFG["quiet_start"], c.CFG["quiet_end"] = "23:00", "06:30"
def test_configurable_cross():
    c.CFG["quiet_start"], c.CFG["quiet_end"] = "22:00", "07:00"
    try:
        assert q(22, 0) and q(6, 59) and not q(7, 0) and not q(21, 59)
        d = c.CFG["early_dates"][0]; assert not q(6, 0, 1, d) and q(5, 59, 1, d)
    finally:
        c.CFG["quiet_start"], c.CFG["quiet_end"] = "23:00", "06:30"
