import importlib, inspect, sys
def test_module():
    import espn
    for n in ["ESPN_INJ", "ESPN_NORM", "nm", "espn_injuries", "espn_status", "team_map"]: assert hasattr(espn, n)
    assert "import copilot" not in inspect.getsource(espn) and "from copilot" not in inspect.getsource(espn)
def test_copilot_uses_it():
    import copilot, espn
    assert copilot.nm is espn.nm and copilot.espn_status is espn.espn_status
    assert "def nm(" not in inspect.getsource(copilot)
def test_behaviour():
    import espn
    P = {"1": {"full_name": "Ja'Marr Chase", "team": "CIN", "espn_id": 99}, "2": {"full_name": "Joe Burrow", "team": "CIN"},
         "3": {"full_name": "Nobody", "team": "CIN"}}
    esp = ({"99": ("Out", "Cincinnati Bengals", "x", "2026")}, {"joe burrow": [("Questionable", "Cincinnati Bengals", "y", "2026")]})
    tm = espn.team_map(P, esp); assert tm == {"CIN": "Cincinnati Bengals"}
    assert espn.espn_status(P, "1", esp, tm) == ("id", esp[0]["99"])
    assert espn.espn_status(P, "2", esp, tm)[0] == "name"
    assert espn.espn_status(P, "3", esp, tm) == ("unlisted", None)
    assert espn.espn_status(P, "1", None, tm) == ("unavailable", None)
def test_log_callable(monkeypatch):
    import espn
    got = []
    def boom(*a, **k): raise OSError("down")
    for n in dir(espn):
        if n in ("fetch", "_fetch", "get_json", "_get"): monkeypatch.setattr(espn, n, boom)
    monkeypatch.setattr(espn.urllib.request, "urlopen", boom) if hasattr(espn, "urllib") else None
    assert espn.espn_injuries(log=got.append) is None
    assert got and isinstance(got[0], dict)
