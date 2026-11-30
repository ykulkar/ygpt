import copilot as c
W = [{"week": 1, "mine": 100, "rule": 90, "optimal": 120, "overrides": ["a"], "proj_err": {"QB": {"n": 1, "mae": 4.0, "bias": 4.0}}},
     {"week": 2, "mine": 80, "rule": 85, "optimal": 100, "overrides": ["b"], "proj_err": {"QB": {"n": 1, "mae": 2.0, "bias": -2.0}, "RB": {"n": 2, "mae": 3.0, "bias": 1.0}}},
     {"week": 3, "mine": 50, "rule": 50, "optimal": 80, "overrides": [], "proj_err": {}},
     {"week": 4, "mine": 70, "rule": 70, "optimal": 70, "overrides": ["c"], "proj_err": {}}]
def test_summary():
    s = c.summary(W)
    assert s["weeks"] == 4
    assert s["totals"] == {"mine": 300, "rule": 295, "optimal": 370}
    assert abs(s["share"]["mine"] - 300/370) < 1e-9 and abs(s["share"]["optimal"] - 1) < 1e-9
    assert s["overrides"] == {"weeks": 3, "better": 1, "worse": 1, "tied": 1, "net": 5}
    assert s["proj_err"]["QB"]["n"] == 2 and abs(s["proj_err"]["QB"]["mae"] - 3) < 1e-9 and abs(s["proj_err"]["QB"]["bias"] - 1.0) < 1e-9
    assert s["proj_err"]["RB"] == {"n": 2, "mae": 3.0, "bias": 1.0} or abs(s["proj_err"]["RB"]["mae"] - 3) < 1e-9
def test_empty(): assert c.summary([]) == {"weeks": 0}
def test_report_uses_summary():
    import inspect; assert "summary(" in inspect.getsource(c.report)
