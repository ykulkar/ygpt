import copilot as c, datetime as dt, inspect
ts = lambda *a: dt.datetime(*a).timestamp()
def test_thursday_start():
    lo, hi = c.week_window("2026-09-10", 1)
    assert lo == ts(2026, 9, 8) and hi == ts(2026, 9, 15)
    lo, hi = c.week_window("2026-09-10", 3)
    assert lo == ts(2026, 9, 22) and hi == ts(2026, 9, 29)
def test_tuesday_start():
    assert c.week_window("2025-09-02", 1)[0] == ts(2025, 9, 2)
def test_monday_start():
    assert c.week_window("2025-09-08", 2)[0] == ts(2025, 9, 9)
def test_grade_week_uses_state():
    src = inspect.getsource(c.grade_week)
    assert "season_start_date" in src

def test_call_sites_match_signature():
    # every call to grade_week / week_window inside copilot.py passes all required args
    import ast
    tree = ast.parse(inspect.getsource(c))
    for fn in ("grade_week", "week_window"):
        sig = inspect.signature(getattr(c, fn))
        req = sum(1 for p in sig.parameters.values() if p.default is p.empty)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "id", None) == fn:
                assert len(n.args) + len(n.keywords) >= req, (fn, n.lineno)
