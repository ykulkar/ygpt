import copilot as c
def t(x):
    r = c.parse_rows([["a"], ["", "2026-04-05", x, "event", "T", "", ""]])
    return r[0]["time"]
def test_24h(): assert t("21:05") == "21:05" and t("7:05") == "07:05"
def test_ampm():
    assert t("9pm") == "21:00"; assert t("9:30 am") == "09:30"; assert t("12am") == "00:00"
    assert t("12:15PM") == "12:15"; assert t("11:59 Pm") == "23:59"; assert t("12pm") == "12:00"
def test_garbage(): assert t("soon") == "" and t("") == "" and t("13pm") == ""
