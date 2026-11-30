import copilot as c
P = {"r1": {"position": "RB"}, "r2": {"position": "RB"}, "w1": {"position": "WR"}, "b1": {"position": "RB"},
     "b2": {"position": "WR"}, "b3": {"position": "RB"}}
lg = {"roster_positions": ["RB", "RB", "WR", "FLEX", "BN", "BN", "BN"]}
def proj(d): return {k: {"pts": v, "date": "2026-12-06"} for k, v in d.items()}
def test_no_reuse():
    me = {"starters": ["r1", "r2", "w1", "w9"], "players": ["r1", "r2", "w1", "w9", "b1", "b2", "b3"]}
    P2 = dict(P, w9={"position": "WR"})
    pr = proj({"r1": 5, "r2": 6, "w1": 4, "w9": 3, "b1": 20, "b2": 7, "b3": 19})
    _, swaps = c.lineup_issues(P2, lg, me, pr, None, {})
    assert len(swaps) == 2
    assert len({s["bench"] for s in swaps}) == 2 and len({s["starter"] for s in swaps}) == 2
    assert swaps[0]["bench"] == "b1" and swaps[0]["gain"] == 17.0
    assert swaps[1]["bench"] == "b3"
def test_threshold_and_fields():
    me = {"starters": ["r1", "r2", "w1", "b2"], "players": ["r1", "r2", "w1", "b2", "b1"]}
    pr = proj({"r1": 10, "r2": 10, "w1": 10, "b2": 10, "b1": 12})
    _, swaps = c.lineup_issues(P, lg, me, pr, None, {})
    assert swaps == []
    pr["b1"]["pts"] = 14
    _, swaps = c.lineup_issues(P, lg, me, pr, None, {})
    assert len(swaps) == 1 and set(swaps[0]) >= {"slot", "bench", "starter", "gain", "proj_b", "proj_s"}
