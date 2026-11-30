import copilot as c
R = lambda *t: ["", "2026-04-05", "10:00", "event", t[0] if t else "A", "", ""]
def test_unique():
    rows = c.parse_rows([["h"], R("A"), R("B"), R("A"), R("A")])
    ids = [r["id"] for r in rows]
    base = c.rid_for(rows[0])
    assert ids[0] == base and ids[2] == base + "-2" and ids[3] == base + "-3"
    assert ids[1] == c.rid_for(rows[1]) and len(set(ids)) == 4
def test_unchanged_single():
    rows = c.parse_rows([["h"], R("X")])
    assert rows[0]["id"] == c.rid_for({"date": "2026-04-05", "time": "10:00", "type": "event", "title": "X"})
