import copilot as c
NARA = (34.685, 135.805); KYOTO = (35.0, 135.76); OSAKA = (34.69, 135.50)
def test_city():
    assert c.city_of(NARA) == "nara" and c.city_of(KYOTO) == "kyoto" and c.city_of(OSAKA) == "osaka"
    assert c.city_of((34.5, 135.85)) is None and c.city_of((35.68, 139.76)) == "tokyo"
def test_lines():
    assert c.CITY_LINES["nara"] == ["JR Nara line", "Kintetsu Nara line"]
    assert c.line_matches("Kintetsu Nara line", {"op": "Kintetsu", "line": "奈良線"})
    assert c.line_matches("Kintetsu Nara line", {"op": "Kintetsu", "text": "Delays on the Nara Line"})
    assert not c.line_matches("Kintetsu Nara line", {"op": "Kintetsu", "line": "京都線"})
    assert not c.line_matches("JR Nara line", {"op": "Kintetsu", "line": "奈良線"})
    assert c.line_matches("JR Nara line", {"op": "JR-West", "key": "nara"})
class Geo:
    def lookup(self, p): return {"nara": NARA, "kyoto": KYOTO}.get(p)
def eng(rows):
    e = c.Engine.__new__(c.Engine); e.rows = rows; e.geo = Geo(); return e
def test_day_lines_exclude():
    rows = [{"date": "2026-04-08", "type": "event", "place": "nara"}, {"date": "2026-04-06", "type": "hotel", "place": "kyoto"}]
    labels, cities = eng(rows).day_lines("2026-04-08")
    assert cities == {"nara", "kyoto"} and "Kintetsu Nara line" in labels and "JR Sagano line" in labels
    c.DAY_EXCLUDE["2026-04-08"] = ["JR Sagano line"]
    try:
        labels, _ = eng(rows).day_lines("2026-04-08"); assert "JR Sagano line" not in labels and "JR Nara line" in labels
    finally: c.DAY_EXCLUDE.pop("2026-04-08")
def test_day_only_untouched():
    d = next(iter(c.DAY_ONLY)); c.DAY_EXCLUDE[d] = [c.DAY_ONLY[d][0]]
    try: assert c.DAY_ONLY[d][0] in eng([]).day_lines(d)[0]
    finally: c.DAY_EXCLUDE.pop(d)
