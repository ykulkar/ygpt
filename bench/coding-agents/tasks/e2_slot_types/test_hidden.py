import copilot as c
P = {"q1": {"position": "QB"}, "q2": {"position": "QB"}, "r1": {"position": "RB"}, "r2": {"position": "RB"},
     "w1": {"position": "WR"}, "w2": {"position": "WR"}, "t1": {"position": "TE"}, "t2": {"position": "TE"}}
S = {"q1": 25, "q2": 20, "r1": 15, "r2": 14, "w1": 13, "w2": 12, "t1": 11, "t2": 10}
def test_ok_for():
    assert c.ok_for("SUPER_FLEX") == {"QB", "RB", "WR", "TE"}
    assert c.ok_for("REC_FLEX") == {"WR", "TE"}
    assert c.ok_for("WRRB_FLEX") == {"WR", "RB"}
    assert c.ok_for("FLEX") == {"RB", "WR", "TE"}
    assert c.ok_for("QB") == {"QB"}
def test_superflex_last():
    slots = ["SUPER_FLEX", "QB", "FLEX", "RB"]
    out = c.best_lineup(P, slots, list(S), S.get)
    assert out[1] == "q1" and out[3] == "r1" and out[0] == "q2" and out[2] == "r2"
def test_restrictive_before_flex():
    slots = ["FLEX", "REC_FLEX", "WRRB_FLEX", "TE"]
    roster = ["r1", "w1", "w2", "t1", "t2"]
    out = c.best_lineup(P, slots, roster, S.get)
    assert out[3] == "t1"
    assert out[1] == "w1"      # REC_FLEX before FLEX takes best WR/TE
    assert out[2] == "r1"      # WRRB_FLEX next
    assert out[0] == "w2"
