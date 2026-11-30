import copilot as c
def test_existing():
    assert c.nm("Ja'Marr Chase") == "jamarr chase"
    assert c.nm("D’Andre Swift") == "dandre swift"
    assert c.nm("Amon-Ra St. Brown") == "amonra st brown"
    assert c.nm("Kenneth Walker III") == "kenneth walker"
    assert c.nm(None) == ""
def test_accents():
    assert c.nm("José Ramírez") == "jose ramirez"
    assert c.nm("Zoë Ñúñez") == "zoe nunez"
def test_whitespace():
    assert c.nm("  Marvin  Harrison Jr. ") == "marvin harrison"
    assert c.nm("Travis\tEtienne   Jr.") == "travis etienne"
    assert c.nm("Ollie Gordon II ") == "ollie gordon"
