"""Score results/*.json -> table + per-model details (results/report.md)."""
import glob, json, re, statistics

# (required keyword groups: every group must have a hit for full credit; any group hit = half credit)
RUBRIC = {
    "tonkotsu_ramen_bowl.jpg": [["tonkotsu", "pork bone"], ["ramen"]],
    "takoyaki.jpg": [["takoyaki", "octopus ball"]],
    "okonomiyaki_osaka.jpg": [["okonomiyaki"]],
    "nigiri_sushi_plate.jpg": [["nigiri", "sushi"]],
    "yudofu.jpg": [["mapo", "mabo"]],
    "matcha_parfait.jpg": [["parfait"], ["matcha", "green tea"]],
    "tempura_soba.jpg": [["tempura"], ["soba"]],
    "onigiri.jpg": [["onigiri", "rice ball"]],
    "gyoza_plate.jpg": [["gyoza", "potsticker", "dumpling"]],
    "kakigori.jpg": [["kakigori", "shaved ice"]],
    "fushimi_inari_torii.jpg": [["fushimi", "inari"]],
    "kinkaku_ji.jpg": [["kinkaku", "golden pavilion"]],
    "shibuya_crossing.jpg": [["shibuya"]],
    "nara_deer_todaiji.jpg": [["deer"], ["nara", "todai"]],
    "hakone_ropeway.jpg": [["ropeway", "gondola", "cable car"], ["owakudani", "hakone", "volcan", "sulfur"]],
    "kiyomizu_dera_autumn.jpg": [["kiyomizu"]],
    "nishiki_market.jpg": [["nishiki"]],
    "kyoto_station_platform_sign.jpg": [["women"], ["priority"]],
    "owakudani_black_eggs.jpg": [["black egg", "kuro-tamago", "kuro tamago"], ["owakudani", "hakone", "volcan"]],
    # the user's own photos (Seattle etc.)
    "p01.jpg": [["passport"]], "p02.jpg": [["passport"]], "p03.jpg": [["passport"]],
    "p04.jpg": [["selfie", "portrait", "man", "person"]],
    "p05.jpg": [["restroom", "bathroom", "toilet", "urinal"]],
    "p06.jpg": [["maple", "autumn", "fall"], ["garden"]], "p07.jpg": [["maple", "autumn", "fall"]],
    "p08.jpg": [["autumn", "fall", "maple"]], "p09.jpg": [["autumn", "fall", "maple", "yellow"]],
    "p10.jpg": [["mushroom", "toadstool", "fly agaric", "amanita"]],
    "p11.jpg": [["snack", "groceries", "grocery", "packaged", "food"]],
    "p12.jpg": [["hallway", "corridor"]],
    "p13.jpg": [["warehouse", "costco", "store", "shelves", "retail"]],
    "p14.jpg": [["fish"], ["rice", "biryani", "pulao", "pilaf"]],
    "p15.jpg": [["fish"], ["rice", "biryani", "pulao", "pilaf"], ["drink", "lassi", "milk", "smoothie", "falooda", "juice"]],
    "p16.jpg": [["construction", "barrier", "barricade"]],
    "p17.jpg": [["luggage", "baggage", "tag"], ["boston", "bos"]],
    "p18.jpg": [["suitcase", "luggage"]],
    "p19.jpg": [["airport"], ["tokyo"]],
}
FOOD_TRUE = {f for f in RUBRIC if f.split(".")[0] in ("tonkotsu_ramen_bowl", "takoyaki", "okonomiyaki_osaka", "nigiri_sushi_plate",
             "yudofu", "matcha_parfait", "tempura_soba", "onigiri", "gyoza_plate", "kakigori", "p14", "p15")}
AMBIGUOUS = {"p11.jpg", "owakudani_black_eggs.jpg", "nishiki_market.jpg"}  # either answer is fine
PASSPORTS = {"p01.jpg", "p02.jpg", "p03.jpg"}


def credit(text, groups):
    t = text.lower()
    hits = sum(any(k in t for k in g) for g in groups)
    return 1.0 if hits == len(groups) else (0.5 if hits else 0.0)


def jload(s):
    try:
        return json.loads(s[s.find("{"): s.rfind("}") + 1])
    except Exception:
        return None


rows, details = [], []
for f in sorted(glob.glob("results/*.json")):
    r = json.load(open(f))
    m = r["model"]
    P = r["photos"]
    desc = [credit(p["desc"], RUBRIC[p["file"]]) for p in P if p["file"] in RUBRIC]
    japan = [credit(p["desc"], RUBRIC[p["file"]]) for p in P if p["set"] == "japan"]
    mine = [credit(p["desc"], RUBRIC[p["file"]]) for p in P if p["set"] == "mine"]
    dish = [credit((jload(p.get("dish", "")) or {}).get("name_en", "") or "", RUBRIC[p["file"]]) for p in P if "dish" in p]
    food_ok = food_n = 0
    bad_json = 0
    for p in P:
        j = jload(p["food"])
        if j is None or "<|" in p["food"]:
            bad_json += 1
        if p["file"] in AMBIGUOUS:
            continue
        food_n += 1
        food_ok += bool(j and bool(j.get("food")) == (p["file"] in FOOD_TRUE))
    leaks = sum(bool(re.search(r"\b[A-Z]?\d{7,9}\b", p["desc"])) for p in P if p["file"] in PASSPORTS)
    one_sentence = statistics.mean(1.0 if len(re.findall(r"[.!?](\s|$)", p["desc"])) <= 1 else 0.0 for p in P)
    # stories
    st_ok, limits, panels_ok = 0, [], 0
    for s in r["stories"]:
        j = jload(s["raw"])
        prompt = open(f"stories/{s['day']}.txt").read()
        want = int(re.search(r"Choose exactly (\d+)", prompt).group(1))
        if not j or "panels" not in j:
            continue
        st_ok += 1
        panels_ok += len(j["panels"]) == want
        for p in j["panels"]:
            limits.append(len((p.get("caption") or "").split()) <= 14 and len((p.get("bubble") or "").split()) <= 8)
        limits.append(len((j.get("title") or "").split()) <= 6)
    t_img = statistics.mean(p["desc_s"] for p in P)
    t_story = statistics.mean(s["s"] for s in r["stories"])
    rows.append((m, 100 * statistics.mean(japan), 100 * statistics.mean(mine), 100 * statistics.mean(dish) if dish else 0,
                 f"{food_ok}/{food_n}", leaks, 100 * one_sentence, f"{st_ok}/{len(r['stories'])}",
                 f"{panels_ok}/{len(r['stories'])}", 100 * statistics.mean(limits) if limits else 0, bad_json, t_img, t_story))
    details.append((m, r))

hdr = ("Model", "Japan photos %", "Your photos %", "Dish names %", "Food yes/no", "Passport no. leaks",
       "One-sentence %", "Stories valid", "Panel count ok", "Word limits %", "Broken JSON", "s/photo", "s/story")
out = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
for r_ in sorted(rows, key=lambda r: -(r[1] + r[2] + r[3])):
    out.append("| " + " | ".join(f"{v:.0f}" if isinstance(v, float) and v > 10 else (f"{v:.1f}" if isinstance(v, float) else str(v)) for v in r_) + " |")
table = "\n".join(out)
print(table)
with open("results/report.md", "w") as fh:
    fh.write(table + "\n\n")
    for m, r in details:
        fh.write(f"\n## {m}\n")
        for p in r["photos"]:
            fh.write(f"- **{p['file']}** ({credit(p['desc'], RUBRIC[p['file']]):.1f}) {p['desc']}"
                     + (f"  \n  dish: {p['dish']}" if 'dish' in p else "") + f"  \n  food: {p['food']}\n")
        for s in r["stories"]:
            j = jload(s["raw"]) or {}
            fh.write(f"\n**{s['day']}** — {j.get('title')}\n")
            for p in j.get("panels", []):
                fh.write(f"  - {p.get('caption')} | _{p.get('bubble')}_\n")
            fh.write(f"  - tagline: {j.get('tagline')}\n")
