import copilot as c, json
P = {"a": {"position": "QB"}, "b": {"position": "QB"}}
lg = {"roster_positions": ["QB", "BN"], "settings": {"playoff_week_start": 15}}
def setup(monkeypatch, M):
    def get(path, *a, **k):
        if "matchups" in path: return M
        if "state" in path: return {"season_start_date": "2026-09-10", "week": 5, "season": "2026"}
        raise AssertionError(path)
    monkeypatch.setattr(c, "get", get)
    monkeypatch.setattr(c, "projections", lambda s, w: {"a": {"pts": 10, "date": "x"}, "b": {"pts": 5, "date": "x"}})
    monkeypatch.setattr(c, "RES", c.Path(__import__("tempfile").mkdtemp()))
def mm(rid, mid, pts, st):
    return {"roster_id": rid, "matchup_id": mid, "points": pts, "players": st, "starters": st, "players_points": {p: pts for p in st}}
def call(): 
    try: return c.grade_week(P, lg, "2026", 5, 1)
    except TypeError: return c.grade_week(P, lg, "2026", 5, 1, "2026-09-10")
def test_tie(monkeypatch):
    setup(monkeypatch, [mm(1, 1, 120.0, ["a"]), mm(2, 1, 120.0, ["b"])]); r = call()
    assert r["result"] == "T" and r["won"] is False
def test_win_loss(monkeypatch):
    setup(monkeypatch, [mm(1, 1, 121.0, ["a"]), mm(2, 1, 120.0, ["b"])]); r = call(); assert r["result"] == "W" and r["won"] is True
    setup(monkeypatch, [mm(1, 1, 100.0, ["a"]), mm(2, 1, 120.0, ["b"])]); r = call(); assert r["result"] == "L" and r["won"] is False
def test_no_opponent(monkeypatch):
    setup(monkeypatch, [mm(1, None, 100.0, ["a"])]); r = call(); assert r["result"] == "-" and r["won"] is False
def test_title(monkeypatch):
    import inspect; src = inspect.getsource(c); assert "TIED" in src
