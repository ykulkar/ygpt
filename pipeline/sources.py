"""Layered sources for a place, so guides and reel labels don't rest on Wikipedia alone.

  hard facts       Wikidata: founding year (P571), heritage designations (P1435: National Treasure, UNESCO...),
                   official website (P856), UNESCO World Heritage id (P757), Japanese name
  history/meaning  UNESCO World Heritage description (expert-reviewed), when the place is part of a WHS
  what to see      the place's own official website (its own tradition: promotional by nature)
  fallback         English and Japanese Wikipedia
Each text keeps its source name, so scripts can say "according to UNESCO..." and legends stay legends.
Cached per Wikipedia page in cache/sources.json."""
import html, json, os, re, sys
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guide  # noqa: E402

CACHE = os.path.join(HERE, "cache", "sources.json")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) yGPT-guide/1.0 (personal travel guide; https://github.com/ykulkar/ygpt)"}


def _get_text(url, timeout=25):
    try:
        r = requests.get(url, headers=UA, timeout=timeout)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", "html"):
            return ""
        r.encoding = r.apparent_encoding or r.encoding
        t = re.sub(r"<script.*?</script>|<style.*?</style>|<nav.*?</nav>|<footer.*?</footer>", " ", r.text, flags=re.S | re.I)
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()
    except Exception:
        return ""


def wikidata(pageid):
    d = guide.wiki({"action": "query", "pageids": str(pageid), "prop": "pageprops"})
    qid = (d.get("query", {}).get("pages", {}).get(str(pageid), {}).get("pageprops") or {}).get("wikibase_item")
    if not qid:
        return {}
    try:
        e = requests.get(f"https://www.wikidata.org/wiki/Special:EntityData/{qid}.json", headers=UA,
                         timeout=25).json()["entities"][qid]
    except Exception:
        return {"qid": qid}
    c = e.get("claims", {})
    vals = lambda p: [x["mainsnak"].get("datavalue", {}).get("value") for x in c.get(p, [])  # noqa: E731
                      if x.get("rank") != "deprecated"]
    out = {"qid": qid, "ja_label": e.get("labels", {}).get("ja", {}).get("value", "")}
    inc = [v for v in vals("P571") if isinstance(v, dict) and v.get("time")]
    if inc:
        v = inc[0]
        y = int(re.match(r"[+-]?(\d+)", v["time"]).group(1))
        out["inception"] = {"year": y, "precision": v.get("precision", 9)}  # 9 = year, 8 = decade, 7 = century
    her = [v["id"] for v in vals("P1435") if isinstance(v, dict)]
    if her:
        try:
            lab = requests.get("https://www.wikidata.org/w/api.php", headers=UA, timeout=25, params={
                "action": "wbgetentities", "ids": "|".join(her[:6]), "props": "labels", "languages": "en",
                "format": "json"}).json()["entities"]
            out["heritage"] = [lab[h]["labels"]["en"]["value"] for h in her[:6] if "en" in lab.get(h, {}).get("labels", {})]
        except Exception:
            pass
    off = [v for v in vals("P856") if isinstance(v, str)]
    if off:
        out["official"] = off[-1]
    whs = [v for v in vals("P757") if isinstance(v, str)]
    if whs:
        out["whs"] = whs[0]
    return out


def unesco(whs_id):
    base = re.match(r"(\d+)", whs_id or "")
    if not base:
        return ""
    t = _get_text(f"https://whc.unesco.org/en/list/{base.group(1)}")
    i = t.find("Brief Synthesis")
    if i < 0:
        i = t.find("Outstanding Universal Value")
    return t[i:i + 3500] if i >= 0 else ""


def official(url):
    if not url:
        return ""
    url = url.rstrip("/")
    for u in (url + "/en/", url + "/english/", url + "/en/index.html", url + "/"):
        t = _get_text(u)
        if len(t) > 600:
            return t[:4000]
    return ""


def ja_wikipedia(pageid):
    import placefacts
    title = placefacts.name_ja(pageid)
    if not title:
        return ""
    try:
        d = requests.get("https://ja.wikipedia.org/w/api.php", headers=UA, timeout=25, params={
            "action": "query", "titles": title, "prop": "extracts", "explaintext": 1, "redirects": 1,
            "format": "json"}).json()
        return next(iter(d["query"]["pages"].values())).get("extract", "")[:5000]
    except Exception:
        return ""


def gather(place):
    """{"wikidata": {...}, "texts": [{"source": ..., "text": ...}, ...]} - most trustworthy text first."""
    try:
        c = json.load(open(CACHE))
    except (OSError, ValueError):
        c = {}
    key = str(place["pageid"])
    if key in c:
        return c[key]
    wd = wikidata(place["pageid"])
    texts = []
    u = unesco(wd.get("whs"))
    if u:
        texts.append({"source": "UNESCO World Heritage", "text": u})
    o = official(wd.get("official"))
    if o:
        texts.append({"source": "the place's official website (its own tradition)", "text": o})
    en = place.get("text") or guide.article(place)
    if en:
        texts.append({"source": "Wikipedia (English)", "text": en[:9000]})
    ja = ja_wikipedia(place["pageid"])
    if ja:
        texts.append({"source": "Wikipedia (Japanese)", "text": ja})
    out = {"wikidata": wd, "texts": texts}
    c[key] = out
    json.dump(c, open(CACHE, "w"), ensure_ascii=False)
    return out


def reference(src):
    """All sources as one reference block, each labelled."""
    wd = src.get("wikidata", {})
    facts = []
    if wd.get("inception"):
        facts.append(f"founded/established: {wd['inception']['year']}")
    if wd.get("heritage"):
        facts.append("designations: " + ", ".join(wd["heritage"]))
    head = f"[Wikidata facts] {'; '.join(facts)}\n\n" if facts else ""
    return head + "\n\n".join(f"[{t['source']}]\n{t['text']}" for t in src.get("texts", []))


FRAMING = (
    "Rules for facts and framing:\n"
    "- Prefer UNESCO and Wikidata for history and dates; use the official website for what to see and customs; "
    "use Wikipedia only to fill gaps.\n"
    "- Tell legends and traditional accounts as such ('according to tradition...', 'legend says...').\n"
    "- If the sources disagree on a date or fact, either say so briefly or leave it out.\n"
    "- For contested or politically sensitive history, be brief and neutral; don't adopt any one side's framing.\n"
    "- Drop promotional superlatives ('most beautiful', 'must-see') unless a neutral source states them as fact.\n"
    "- Never add facts that are not in the sources (general visitor etiquette is fine).\n")


if __name__ == "__main__":
    p = guide.nearby((float(sys.argv[1]), float(sys.argv[2])), 300)[0]
    s = gather(p)
    print(p["title"], json.dumps(s["wikidata"], ensure_ascii=False))
    for t in s["texts"]:
        print(" -", t["source"], len(t["text"]))
