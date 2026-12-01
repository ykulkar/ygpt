"""Facts about the places we visit, for the reel: museum labels, shrine stamps, oldest place, word of the day.

For a place (a Wikipedia article near a photo/clip/guide):
  name_ja   the Japanese Wikipedia title (langlinks) - authoritative, never generated
  kind      shrine | temple | castle | garden | museum | district | market | other
  founded   year, only if the article states it (checked: the digits must appear in the article text)
  fact      one line, <= 90 characters, from the article (any number in it must appear in the article)
  word      a Japanese word met at this place {kanji, romaji, meaning}
Cached per Wikipedia page in cache/place_facts.json. Claude writes the facts; local Qwen as fallback."""
import json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic, guide  # noqa: E402

CACHE = os.path.join(HERE, "cache", "place_facts.json")
KINDS = ("shrine", "temple", "castle", "garden", "museum", "district", "market", "other")


def _cache():
    try:
        return json.load(open(CACHE))
    except (OSError, ValueError):
        return {}


def name_ja(pageid):
    d = guide.wiki({"action": "query", "pageids": str(pageid), "prop": "langlinks", "lllang": "ja"})
    pg = d.get("query", {}).get("pages", {}).get(str(pageid), {})
    ll = pg.get("langlinks") or []
    return (ll[0].get("*") or ll[0].get("title") or "") if ll else ""


def _ask(prompt):
    sandbox = os.path.join(HERE, "cache", "claude-empty")
    os.makedirs(sandbox, exist_ok=True)
    try:
        r = subprocess.run([comic.CLAUDE_BIN, "-p", "--tools", "", "--no-session-persistence", "--output-format", "json",
                            "--system-prompt", "You extract facts from reference text. Reply with JSON only."],
                           input=prompt, capture_output=True, text=True, timeout=180, cwd=sandbox)
        txt = json.loads(r.stdout)["result"]
    except Exception:
        import requests
        txt = requests.post("http://127.0.0.1:11434/api/generate", timeout=300, json={
            "model": comic.CFG.get("llm"), "prompt": prompt, "stream": False, "think": False, "format": "json"}).json()["response"]
    return json.loads(txt[txt.find("{"): txt.rfind("}") + 1])


HERITAGE_SHORT = {"National Treasure of Japan": "National Treasure", "part of UNESCO World Heritage Site": "UNESCO World Heritage",
                  "UNESCO World Heritage Site": "UNESCO World Heritage", "Important Cultural Property of Japan":
                  "Important Cultural Property", "Special Historic Site of Japan": "Special Historic Site",
                  "Special Place of Scenic Beauty of Japan": "Special Place of Scenic Beauty"}


def facts(place):
    """place: {"title", "pageid", "desc"}. Facts from layered sources (sources.py), cached per page."""
    import sources
    c = _cache()
    key = str(place["pageid"])
    if key in c:
        return c[key]
    src = sources.gather(place)
    wd = src.get("wikidata", {})
    ref = sources.reference(src)
    alltext = " ".join(t["text"] for t in src.get("texts", [])).replace(",", "")
    f = {"title": place["title"], "pageid": place["pageid"], "name_ja": wd.get("ja_label") or name_ja(place["pageid"]),
         "heritage": [HERITAGE_SHORT[h] for h in wd.get("heritage", []) if h in HERITAGE_SHORT],
         "sources": [t["source"].split(" (")[0] for t in src.get("texts", [])]}
    try:
        r = _ask(
            f"Place: {place['title']} ({place.get('desc', '')})\n\nSOURCES:\n{ref[:14000]}\n\n{sources_rules()}\n"
            "Return JSON:\n"
            '{"kind": one of ' + "|".join(KINDS) + ',\n'
            ' "founded": founding year as an integer if the sources state one (traditional dates count), else null,\n'
            ' "fact": one striking, neutral fact for a museum label, max 90 characters,\n'
            ' "fact_source": which source it came from, e.g. "UNESCO", "Wikidata", "official website", "Wikipedia",\n'
            ' "word": {"kanji": a Japanese word a visitor meets here (e.g. 鳥居, 山門, 天守), "romaji": "...", '
            '"meaning": "max 5 words"},\n'
            ' "india_link": ONLY if the sources explicitly state a connection to India or Hinduism (a deity of Indian '
            'origin such as Benzaiten/Saraswati or Bonten/Brahma, an Indian monk, Sanskrit script, an Indian-origin '
            'ritual): one short neutral sentence, max 110 characters; otherwise null. Never infer one yourself.}\n'
            "Never invent: if unsure, use null.")
    except Exception as e:
        print("facts failed:", place["title"], str(e)[:80])
        r = {}
    kind = r.get("kind") if r.get("kind") in KINDS else "other"
    founded = None
    inc = wd.get("inception")
    if inc and inc.get("precision", 0) >= 9:
        founded = inc["year"]  # Wikidata's structured date wins
    elif isinstance(r.get("founded"), int) and 400 <= r["founded"] <= 2026 and str(r["founded"]) in alltext:
        founded = r["founded"]
    fact = (r.get("fact") or "").strip()
    if fact and (len(fact) > 110 or any(n not in alltext for n in re.findall(r"\d+", fact.replace(",", "")))):
        fact = ""  # every number on a label must come from a source
    w = r.get("word") or {}
    word = ({k: str(w.get(k, "")).strip() for k in ("kanji", "romaji", "meaning")}
            if w.get("kanji") and re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", w.get("kanji", "")) else None)
    il = (r.get("india_link") or "").strip() if isinstance(r.get("india_link"), str) else ""
    if il and (len(il) > 140 or any(n not in alltext for n in re.findall(r"\d+", il.replace(",", "")))):
        il = ""  # numbers must come from a source; long or speculative lines are dropped
    f.update({"kind": kind, "founded": founded, "fact": fact, "fact_source": (r.get("fact_source") or "")[:30] if fact else "",
              "word": word, "india_link": il})
    c[key] = f
    json.dump(c, open(CACHE, "w"), ensure_ascii=False, indent=1)
    return f


def sources_rules():
    import sources
    return sources.FRAMING


def place_at(ll):
    """The notable place a photo/clip was taken at (same rules as the guide: a sight within 250 m, else the most
    famous sight within 700 m). None if nothing notable."""
    near = guide.nearby(ll, 350)
    hit = sorted([p for p in near if p["kind"] == "sight" and p["dist"] <= 250], key=lambda p: -p["size"])  # Sensō-ji, not a side hall
    if not hit:
        hit = sorted([p for p in guide.nearby(ll, 700, 25) if p["kind"] == "sight" and p["size"] >= 15000],
                     key=lambda p: -p["size"])
    return hit[0] if hit else None


if __name__ == "__main__":
    p = place_at((float(sys.argv[1]), float(sys.argv[2])))
    print(json.dumps(facts(p), ensure_ascii=False, indent=1) if p else "nothing notable")
