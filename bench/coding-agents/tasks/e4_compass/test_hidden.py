import copilot as c
K = (35.0, 135.75)
def test_bearing():
    assert abs(c.bearing_deg(K, (36.0, 135.75)) - 0) < 0.5 or abs(c.bearing_deg(K, (36.0, 135.75)) - 360) < 0.5
    assert abs(c.bearing_deg(K, (35.0, 136.75)) - 90) < 1
    assert abs(c.bearing_deg(K, (34.0, 135.75)) - 180) < 0.5
    assert abs(c.bearing_deg(K, (35.0, 134.75)) - 270) < 1
    b = c.bearing_deg((35.6812, 139.7671), (34.9858, 135.7588))  # Tokyo -> Kyoto
    assert 255 < b < 260 and 0 <= c.bearing_deg(K, (36, 135.7)) < 360
def test_compass():
    assert c.compass(K, (36.0, 135.75)) == "N"
    assert c.compass(K, (36.0, 136.98)) == "NE"
    assert c.compass(K, (34.0, 134.52)) == "SW"
    assert c.compass((35.6812, 139.7671), (34.9858, 135.7588)) == "W"
    assert c.compass(K, (35.0, 136.0)) == "E"

def test_sector_edges():
    # 8 sectors only: ~20 deg is N, ~30 deg is NE, ~70 deg is E, ~160 deg is S
    import math
    def pt(deg, km=50):
        la, lo = 35.0, 135.75; d = km/6371
        a = math.radians(deg); la1 = math.radians(la)
        la2 = math.asin(math.sin(la1)*math.cos(d)+math.cos(la1)*math.sin(d)*math.cos(a))
        lo2 = math.radians(lo)+math.atan2(math.sin(a)*math.sin(d)*math.cos(la1), math.cos(d)-math.sin(la1)*math.sin(la2))
        return (math.degrees(la2), math.degrees(lo2))
    for deg, want in [(20, "N"), (30, "NE"), (70, "E"), (160, "S"), (200, "S"), (250, "W"), (340, "N"), (300, "NW")]:
        assert c.compass(K, pt(deg)) == want, (deg, c.compass(K, pt(deg)))
