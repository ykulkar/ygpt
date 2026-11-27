"""Trip highlights: the day's best non-food photos -> an Immich album + a scrapbook page for the comic book.

  highlights.py run YYYY-MM-DD [--no-album] [--no-send]
Uses the distilled notes (distill.py) plus a quick photo-quality rating by Qwen 3.6, all on yGPT.
"""
import argparse, datetime as dt, io, json, os, random, re, sys
from zoneinfo import ZoneInfo
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import distill  # noqa: E402

CFG = distill.CFG
JST = ZoneInfo("Asia/Tokyo")
OUT = os.path.join(HERE, "out")
FONT_B = "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"
FONT_R = "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"


def rate(note):
    """1-10 'would you put this in the trip album?' score, cached in the note."""
    if "album_score" in note:
        return note
    a = {"id": note["asset"], "type": note["type"], "_key": _key_for(note)}
    try:
        img = distill.frames(a, n=1)[0]
        r = distill._ollama(
            "Rate this travel photo for a curated trip album, 1-10 (composition, sharpness, light, how interesting or "
            "memorable). Screenshots, documents, receipts, tickets, IDs, blurry or accidental shots score 1. "
            'Return JSON only: {"score": <1-10>, "kind": "scenery|landmark|people|food|street|transport|other", '
            '"caption": "<max 10 words, what makes it nice>"}', [img])
        note.update({"album_score": int(r.get("score") or 1), "album_kind": r.get("kind", "other"),
                     "album_caption": r.get("caption", "")})
    except Exception as e:
        print("rate failed:", e)
        note.update({"album_score": 1, "album_kind": "other", "album_caption": ""})
    c = distill._cache()
    c[note["asset"]] = note
    distill._save_cache(c)
    return note


def _key_for(note):
    ks = distill.keys()
    return ks.get(note.get("phone")) or next(iter(ks.values()))


SPECIAL = re.compile(r"\bFuji\b|富士|Shinkansen|bullet train|新幹線", re.I)


def special(x):
    """Moments worth keeping even if they look like another pick: Mt. Fuji, the Shinkansen, the two of you."""
    text = f"{x.get('album_caption', '')} {x.get('summary', '')}"
    names = set(x.get("immich_names") or []) | {p.get("name") for p in (x.get("people") or []) if isinstance(p, dict)}
    return bool(SPECIAL.search(text)) or {"Yogesh", "Partner"} <= names


def pick(day, n=8, tz=JST):
    start = dt.datetime.fromisoformat(day).replace(tzinfo=tz)
    notes = distill.describe_window(start, start + dt.timedelta(days=1), limit=120)  # every photo, not a sample
    notes = [rate(x) for x in notes if x.get("type") == "IMAGE"]
    distill.unload()
    pool = [x for x in notes if x["album_score"] >= 6 and x.get("album_kind") != "food" and not x.get("food")]
    pool.sort(key=lambda x: -x["album_score"])
    try:  # pick photos that are genuinely different (CLIP image embeddings from Immich's ML service)
        import embed
        cands = []
        for x in pool:
            img = distill.frames({"id": x["asset"], "type": "IMAGE", "_key": _key_for(x)})[0]
            # special moments get a big boost so variety never pushes them out (true duplicates still drop)
            cands.append(dict(x, score=x["album_score"] + (6 if special(x) else 0), vec=embed.clip_image(img)))
        chosen = embed.diverse(cands, n)
        for c in chosen:
            c.pop("vec", None)
        return sorted(chosen, key=lambda x: x["taken"])
    except Exception as e:
        print("diverse pick unavailable, using time spacing:", e)
    chosen = []
    for x in pool:  # spread across the day: skip near-duplicates within 10 minutes
        t = dt.datetime.fromisoformat(x["taken"].replace("Z", "+00:00"))
        if all(abs((t - dt.datetime.fromisoformat(c["taken"].replace("Z", "+00:00"))).total_seconds()) > 600
               or x["album_score"] >= 9 for c in chosen):
            chosen.append(x)
        if len(chosen) >= n:
            break
    return sorted(chosen, key=lambda x: x["taken"])


def album(day, picks, title):
    """Create (or reuse) the day's Immich album and add the picks."""
    key = CFG.get("immich_album_key")
    if not key or not picks:
        return None
    H = {"x-api-key": key}
    B = CFG["immich_url"] + "/api"
    existing = next((a for a in requests.get(f"{B}/albums", headers=H, timeout=30).json() if a["albumName"] == title), None)
    desc = "\n".join(f"{dt.datetime.fromisoformat(p['taken'].replace('Z', '+00:00')).astimezone(JST):%H:%M} "
                     f"{p.get('album_caption') or p.get('summary', '')}" for p in picks)
    if existing:
        aid = existing["id"]
    else:
        aid = requests.post(f"{B}/albums", headers=H, timeout=30,
                            json={"albumName": title, "description": "Picked by yGPT\n" + desc}).json()["id"]
    requests.put(f"{B}/albums/{aid}/assets", headers=H, timeout=30, json={"ids": [p["asset"] for p in picks]})
    return aid


def scrapbook(day, picks, header, title, out_path):
    """A 1080x2046 photo page in a scrapbook style (same size as the comics), for the book."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps
    W, H, M = 1080, 2046, 28
    page = Image.new("RGB", (W, H), "#fdf6e3")
    d = ImageDraw.Draw(page)
    fb = lambda z: ImageFont.truetype(FONT_B, z)
    fr = lambda z: ImageFont.truetype(FONT_R, z)
    d.text((M, 24), header, font=fb(28), fill="#c0392b")
    d.text((M, 62), title, font=fb(52), fill="#1b1b1b")
    slots = {1: [(1, 1)], 2: [(1, 2)] * 2, 3: [(1, 1), (2, 2), (2, 2)], 4: [(2, 2)] * 4,
             5: [(1, 1), (2, 2), (2, 2), (2, 2), (2, 2)], 6: [(2, 3)] * 6}[max(1, min(6, len(picks)))]
    # simple grid: rows of 1 or 2 photos
    rows, i = [], 0
    while i < len(picks):
        k = 1 if (len(picks) in (1, 3, 5) and i == 0) else 2
        rows.append(picks[i:i + k])
        i += k
    area_top, area_h = 160, H - 160 - 40
    row_h = area_h // len(rows)
    rnd = random.Random(day)
    for r, row in enumerate(rows):
        cw = (W - 2 * M) // len(row)
        for c, p in enumerate(row):
            try:
                img = Image.open(io.BytesIO(distill.frames({"id": p["asset"], "type": "IMAGE", "_key": _key_for(p)})[0]))
                img = ImageOps.exif_transpose(img).convert("RGB")
            except Exception:
                continue
            bw, bh = cw - 40, row_h - 90
            img.thumbnail((bw, bh))
            pol = Image.new("RGB", (img.width + 24, img.height + 70), "white")
            pol.paste(img, (12, 12))
            pd = ImageDraw.Draw(pol)
            cap = (p.get("album_caption") or p.get("summary") or "")[:60]
            t = dt.datetime.fromisoformat(p["taken"].replace("Z", "+00:00")).astimezone(JST).strftime("%H:%M")
            pd.text((14, img.height + 20), f"{t} · {cap}", font=fr(19 if len(row) > 1 else 22), fill="#333")
            pol = pol.rotate(rnd.uniform(-3, 3), expand=True, fillcolor="#fdf6e3")
            x = M + c * cw + (cw - pol.width) // 2
            y = area_top + r * row_h + (row_h - pol.height) // 2
            shadow = Image.new("RGB", pol.size, "#d9cfb8")
            page.paste(shadow, (x + 8, y + 8))
            page.paste(pol, (x, y))
    page.save(out_path, optimize=True)
    return out_path


def remember(day, picks):
    """Keep every day's highlights in out/highlights.json (for the trip map)."""
    path = os.path.join(OUT, "highlights.json")
    try:
        allh = json.load(open(path))
    except (OSError, ValueError):
        allh = {}
    allh[day] = [{"asset": p["asset"], "phone": p.get("phone"), "taken": p["taken"], "ll": p.get("ll"),
                  "caption": p.get("album_caption") or p.get("summary", ""), "city": p.get("city")} for p in picks]
    json.dump(allh, open(path, "w"), ensure_ascii=False, indent=1)
    return allh


def trip_map():
    """out/trip-map.html: every highlight pinned where it was taken, with a thumbnail (served on the pop-os page)."""
    import base64
    from PIL import Image, ImageOps
    try:
        allh = json.load(open(os.path.join(OUT, "highlights.json")))
    except (OSError, ValueError):
        allh = {}
    tdir = os.path.join(OUT, "map-thumbs")
    os.makedirs(tdir, exist_ok=True)
    pins = []
    for day, items in sorted(allh.items()):
        for p in items:
            if not p.get("ll"):
                continue
            tp = os.path.join(tdir, p["asset"] + ".jpg")
            if not os.path.exists(tp):
                try:
                    im = Image.open(io.BytesIO(distill.frames({"id": p["asset"], "type": "IMAGE", "_key": _key_for(p)})[0]))
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    im.thumbnail((320, 320))
                    im.save(tp, quality=80)
                except Exception:
                    continue
            b64 = base64.b64encode(open(tp, "rb").read()).decode()
            t = dt.datetime.fromisoformat(p["taken"].replace("Z", "+00:00")).astimezone(JST)
            pins.append({"ll": p["ll"], "img": b64, "label": f"{t:%a %b %-d %H:%M}", "cap": p.get("caption", "")})
    html = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Japan 2026 - trip map</title>
<link rel=stylesheet href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#m{height:100%;margin:0;font:14px system-ui}.pop img{width:220px;border-radius:8px;display:block}
.hd{position:absolute;z-index:999;top:10px;left:50px;background:#fffd;padding:6px 12px;border-radius:10px;font-weight:600}</style>
<div class=hd>📸 Japan 2026 · """ + str(len(pins)) + """ highlights</div><div id=m></div><script>
const pins=""" + json.dumps(pins) + """;
const m=L.map('m');L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'© OpenStreetMap'}).addTo(m);
const g=[];for(const p of pins){g.push(p.ll);L.marker(p.ll).addTo(m).bindPopup(`<div class=pop><img src="data:image/jpeg;base64,${p.img}"><b>${p.label}</b><br>${p.cap}</div>`)}
if(g.length){m.fitBounds(g,{padding:[40,40]});L.polyline(g,{color:'#c0392b',weight:2,dashArray:'4 6'}).addTo(m)}else{m.setView([35.0,137.0],6)}
</script>"""
    open(os.path.join(OUT, "trip-map.html"), "w").write(html)
    return os.path.join(OUT, "trip-map.html")


def _at():
    now = dt.datetime.now(JST)
    t = now.replace(hour=7, minute=5, second=0, microsecond=0)
    return str(int(t.timestamp())) if t > now + dt.timedelta(minutes=5) else None


def run(day, make_album=True, send=False):
    start = dt.date.fromisoformat(CFG["trip_start"])
    day_no = (dt.date.fromisoformat(day) - start).days + 1
    picks = pick(day)
    if not picks:
        print("no highlight-worthy photos for", day)
        return None
    city = next((p.get("city") for p in picks if p.get("city")), "") or ""
    title = f"Japan 2026 · Day {day_no}" + (f" · {city}" if city else "")
    if make_album:
        try:
            album(day, picks, title)
        except Exception as e:
            print("album failed:", e)
    path = scrapbook(day, picks, f"DAY {day_no} · {dt.date.fromisoformat(day):%a %b %-d}".upper(),
                     "Photos of the day", os.path.join(OUT, f"{day}-photos.png"))
    remember(day, picks)
    try:
        trip_map()
    except Exception as e:
        print("trip map failed:", e)
    print(f"highlights: {len(picks)} photos -> album '{title}', page {path}")
    if send:
        import comic
        comic.ntfy_put(path, f"📸 Day {day_no}: photos of the day", f"{len(picks)} favourites added to the Immich album “{title}”.",
                       at=_at(), tags="camera")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "map"])
    ap.add_argument("day", nargs="?")
    ap.add_argument("--no-album", action="store_true")
    ap.add_argument("--send", action="store_true")
    a = ap.parse_args()
    if a.cmd == "map":
        print(trip_map())
        sys.exit()
    run(a.day, make_album=not a.no_album, send=a.send)
