"""Day Reel: the day's Dawarich route animation + dishes and photos, timed to the route, with music.

  intro card (day, city in English + Japanese, weather, the comic's title)
  -> route animation; it pauses at each moment and a polaroid pops in (what, when, where)
     and a pin with the landmark's name stays on the map where it happened
  -> Dawarich's own summary card, plus the day's tally
  -> the comic slides up to close
  + an original Japanese-style track from music/ (MusicGen, made locally), faded to fit.

All local except landmark names (OpenStreetMap, cached). Usage: reel.py make DAY [ROUTE.mp4] [--out PATH] [--send]
Without ROUTE.mp4 the route animation is exported from Dawarich with a headless Chrome (dawarich_video.py)."""
import argparse, datetime as dt, io, json, math, os, re, sqlite3, subprocess, sys, time
import numpy as np
import imageio_ffmpeg, requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402

JST = comic.JST
FF = imageio_ffmpeg.get_ffmpeg_exe()
W, H, FPS = 1080, 1920, 30
FOOD = os.path.expanduser("~/foodmap/data")
HOLD, POP = 1.6, 0.25  # seconds paused per moment; pop-in time
JA = {"Japan": "日本", "Tokyo": "東京", "Kyoto": "京都", "Osaka": "大阪", "Nara": "奈良", "Hakone": "箱根", "Yokohama": "横浜",
      "Kamakura": "鎌倉", "Nikko": "日光", "Hiroshima": "広島", "Kanazawa": "金沢", "Narita": "成田",
      "Fujikawaguchiko": "富士河口湖", "Kawaguchiko": "河口湖", "Fujiyoshida": "富士吉田", "Takayama": "高山",
      "Nagoya": "名古屋", "Kobe": "神戸", "Sapporo": "札幌", "Fukuoka": "福岡", "Tomisato": "富里", "Chiba": "千葉"}
NUM_JA = "一二三四五六七八九十"


def day_ja(n):
    if n <= 10:
        k = NUM_JA[n - 1]
    elif n < 20:
        k = "十" + NUM_JA[n - 11]
    else:
        k = NUM_JA[n // 10 - 1] + "十" + (NUM_JA[n % 10 - 1] if n % 10 else "")
    return f"{k}日目"


def F(sz, weight="Bold"):
    """Noto Sans CJK JP (covers English and Japanese)."""
    for f in (f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"):
        if os.path.exists(f):
            return ImageFont.truetype(f, sz, index=0)
    return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", sz)


def frames(src):
    p = subprocess.Popen([FF, "-loglevel", "error", "-i", src, "-vf", f"scale={W}:{H},fps={FPS}",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    while True:
        b = p.stdout.read(W * H * 3)
        if len(b) < W * H * 3:
            break
        yield np.frombuffer(b, np.uint8).reshape(H, W, 3)
    p.wait()


def _accent():
    try:
        import dawarich_video
        h = dawarich_video.LOOK["track_color"].lstrip("#")
        return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)])
    except Exception:
        return np.array([47, 107, 255])


ACCENT = _accent()


def _is_accent(px):
    """Pixels in the trail/bar colour (the configured accent, or Dawarich's default blue)."""
    px = px.astype(int)
    near = np.abs(px - ACCENT).sum(-1) < 110
    blue = (px[..., 2] > 180) & (px[..., 0] < 120) & (px[..., 2] - px[..., 0] > 90)
    return near | blue


def progress(a):
    """Route progress 0..1 read from the coloured bar at the bottom (None on the summary card)."""
    band = a[1828:1836]
    xs = np.where(_is_accent(band).any(0))[0]
    if len(xs) < 3 or xs.min() > 60:
        return None
    return min(1.0, (xs.max() - 42) / 984)


GLYPHS = None


def header_time(a, year_month):
    """Read 'DD MON YYYY · HH:MM' from the export's header using labelled glyph templates -> unix ts."""
    global GLYPHS
    if GLYPHS is None:
        import pickle
        GLYPHS = pickle.load(open(os.path.join(HERE, "assets", "dawarich_glyphs.pkl"), "rb"))
    m = a[38:72, 30:500].min(2) > 150  # white digits only: coloured roads/trail crossing the header don't count
    cols, cells, x = m.any(0), [], 0
    while x < len(cols):
        if cols[x]:
            s0 = x
            while x < len(cols) and cols[x]:
                x += 1
            cells.append(m[:, s0:x])
        x += 1
    if len(cells) < 10:
        return None
    txt = ""
    for g in cells[:2] + cells[-5:]:
        ys = np.where(g.any(1))[0]
        g = g[ys.min():ys.max() + 1]
        n = np.asarray(Image.fromarray((g * 255).astype(np.uint8)).resize((12, 20), Image.BILINEAR)) > 100
        d = [(n != c).sum() for c in GLYPHS["cents"]]
        i = int(np.argmin(d))
        txt += GLYPHS["names"][i] if d[i] <= 24 else "?"
    if "?" in txt or txt[4] != ":":
        return None
    try:
        y, mo, dd = year_month[0], year_month[1], int(txt[:2])
        if len(year_month) > 2 and dd < year_month[2]:  # day number went down: the export crossed into next month
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        return dt.datetime(y, mo, dd, int(txt[2:4]), int(txt[5:7]), tzinfo=JST).timestamp()
    except ValueError:
        return None


def marker(a):
    """The moving position marker: centre of a solid disc - white (neon looks) or blue (default look);
    thin route lines are ignored."""
    s = a[120:1700:2, ::2].astype(int)
    white = s.min(-1) > 225
    blue = (s[..., 2] > 170) & (s[..., 0] < 110) & (s[..., 2] - s[..., 0] > 90)
    for m, k in ((white, 3), (blue, 5)):  # a solid 6x6 (white core) / 10x10 (blue dot) px patch at full size
        ii = np.pad(m.astype(np.int32), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        box = ii[k:, k:] - ii[:-k, k:] - ii[k:, :-k] + ii[:-k, :-k]
        ys, xs = np.where(box >= k * k)
        if len(ys):
            return float(np.median(xs) * 2 + k), float(np.median(ys) * 2 + k + 120)
    return None


# ------------------------------------------------------------------ places
def _cache(name):
    p = os.path.join(HERE, "cache", name)
    try:
        return p, json.load(open(p))
    except (OSError, ValueError):
        return p, {}


WORSHIP = re.compile(r"(Shrine|Temple|Jing[uū]|Jinja|-ji\b|Taisha|Tera|Dera|Cathedral)", re.I)
SIGHT = re.compile(r"(Park|Garden|Castle|Tower|Market|Crossing|Palace|Sky|Hills|Bridge|Gate|Street|Tree|Onsen)", re.I)


def landmark(ll):
    """Candidate names of notable places nearby (shrine/temple > park/garden/castle/crossing > station > museum/other),
    from OpenStreetMap via Photon; cached. Falls back to the street-level name."""
    path, c = _cache("landmarks.json")
    k = f"{ll[0]:.4f},{ll[1]:.4f}"
    if k in c:
        return c[k]
    try:
        r = requests.get("https://photon.komoot.io/reverse", params={
            "lat": ll[0], "lon": ll[1], "radius": 0.45, "limit": 20, "lang": "en",
            "osm_tag": ["amenity:place_of_worship", "tourism:attraction", "tourism:museum", "tourism:viewpoint", "leisure:park",
                        "leisure:garden", "historic:castle", "railway:station"]},
            headers={"User-Agent": comic.UA}, timeout=20).json()
    except Exception:
        return comic.place_name(ll)
    cands = []
    for i, f in enumerate(r.get("features", [])):
        p = f["properties"]
        nm = p.get("name") or ""
        if not nm or re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", nm):
            continue
        nm = re.sub(r"\s+(Main Shrine|Main Hall|Honden|Haiden)$", "", nm)
        if re.fullmatch(r"(Main|Inner|Outer|Old)\s.*", nm):
            continue
        kind = f"{p.get('osm_key')}:{p.get('osm_value')}"
        if kind == "railway:station":
            rank, nm = 2, nm if "Station" in nm else nm + " Station"
        elif WORSHIP.search(nm):
            rank = 0
        elif SIGHT.search(nm) or kind in ("leisure:park", "leisure:garden", "historic:castle", "tourism:viewpoint"):
            rank = 1
        else:
            rank = 3
        cands.append(((rank, i), nm))
    seen, ordered = set(), []
    for _, nm in sorted(cands):
        if nm not in seen:
            seen.add(nm)
            ordered.append(nm)
    c[k] = ordered[:8] or [comic.place_name(ll)]
    json.dump(c, open(path, "w"), ensure_ascii=False)
    return c[k]


def name_places(ms):
    """One Claude call picks the best-known name for each photo's place from the nearby OpenStreetMap candidates,
    using the photo's caption (e.g. Shibuya skyline -> 'Shibuya Crossing', not a tiny shrine nearby).
    Falls back to the top-ranked candidate."""
    todo = [m for m in ms if m["kind"] in ("photo", "clip") and m.get("cands")]
    if not todo:
        return
    path, c = _cache("place_choice.json")
    ask = []
    for i, m in enumerate(todo):
        k = f"{m['ll'][0]:.4f},{m['ll'][1]:.4f}|{m['title'][:40]}"
        m["_k"] = k
        if k in c:
            m["where"] = m["pin"] = c[k]
        else:
            ask.append({"id": i, "photo": m["title"] or "a video", "nearby": m["cands"]})
    if ask:
        prompt = ("For each travel photo in Japan, give the short, well-known place name a traveller would put on a "
                  "postcard (e.g. 'Sensō-ji', 'Meiji Jingu', 'Shibuya Crossing', 'Shinjuku Gyoen'). Use the nearby "
                  "OpenStreetMap names as evidence; you may shorten or generalise one (a famous area or landmark), but "
                  "do not invent places that are not supported by them or the caption. Max 24 characters.\n"
                  'Reply with JSON only: {"names": {"<id>": "<name>", ...}}\n\n' + json.dumps(ask, ensure_ascii=False))
        got = {}
        try:
            sandbox = os.path.join(HERE, "cache", "claude-empty")
            os.makedirs(sandbox, exist_ok=True)
            r = subprocess.run([comic.CLAUDE_BIN, "-p", "--tools", "", "--no-session-persistence", "--output-format", "json",
                                "--system-prompt", "You label travel photos with place names. Reply with JSON only."],
                               input=prompt, capture_output=True, text=True, timeout=180, cwd=sandbox)
            txt = json.loads(r.stdout)["result"]
            got = json.loads(txt[txt.find("{"): txt.rfind("}") + 1]).get("names", {})
        except Exception as e:
            print("place names: claude unavailable, using OpenStreetMap ranking", str(e)[:60])
        for a in ask:
            m = todo[a["id"]]
            nm = (got.get(str(a["id"])) or "").strip()[:28] or m["cands"][0]
            m["where"] = m["pin"] = nm
            if got:
                c[m["_k"]] = nm
        json.dump(c, open(path, "w"), ensure_ascii=False)


def city_of(ll):
    path, c = _cache("cities.json")
    k = f"{ll[0]:.2f},{ll[1]:.2f}"
    if k not in c:
        try:
            r = requests.get("https://nominatim.openstreetmap.org/reverse",
                             params={"lat": ll[0], "lon": ll[1], "format": "json", "zoom": 10, "accept-language": "en"},
                             headers={"User-Agent": comic.UA}, timeout=20).json()
            a = r.get("address", {})
            st = {"JP-13": "Tokyo", "JP-27": "Osaka", "JP-26": "Kyoto"}.get(a.get("ISO3166-2-lvl4"), "")
            c[k] = (st if st in ("Tokyo", "Osaka", "Kyoto") else
                    (a.get("city") or a.get("town") or a.get("village") or a.get("county") or "")).replace(" City", "")
            json.dump(c, open(path, "w"), ensure_ascii=False)
        except Exception:
            return ""
    return c[k]


# ------------------------------------------------------------------ moments
def moments(day, motion=True):
    out = []
    c = sqlite3.connect(f"file:{FOOD}/food.db?mode=ro", uri=True)
    for taken, name, rest, photo, lat, lon, hood, desc in c.execute(
            "select taken_at,name_en,restaurant,photo,lat,lon,neighbourhood,description from dishes "
            "where taken_at like ? and status!='error' order by taken_at", (day + "%",)):
        p = os.path.join(FOOD, "photos", photo or "")
        if os.path.exists(p):
            rest_en = (rest or "").split(" / ")[0]
            if rest_en and any(ord(ch) > 0x2FFF for ch in rest_en) and " / " in (rest or ""):
                rest_en = rest.split(" / ")[1]
            ts = dt.datetime.fromisoformat(taken).timestamp()
            out.append({"ts": ts, "img": Image.open(p), "kind": "food",
                        "title": name, "where": rest_en or hood or "", "ll": (lat, lon) if lat else None,
                        "pin": rest_en or hood or "", "motion_at": ts, "desc": (desc or "")[:200]})
    hl = os.path.join(HERE, "out", "highlights.json")
    if os.path.exists(hl):
        import distill
        keys = distill.keys()
        for h in json.load(open(hl)).get(day, []):
            try:
                r = requests.get(f"{comic.CFG['immich_url']}/api/assets/{h['asset']}/thumbnail", params={"size": "preview"},
                                 headers={"x-api-key": keys.get(h.get("phone", "yogesh")) or next(iter(keys.values()))},
                                 timeout=30)
                img = Image.open(io.BytesIO(r.content))
            except Exception:
                continue
            ll = tuple(h["ll"]) if h.get("ll") else None
            cands = landmark(ll) if ll else []
            out.append({"ts": dt.datetime.fromisoformat(h["taken"].replace("Z", "+00:00")).timestamp(), "img": img,
                        "kind": "photo", "title": h.get("caption", ""), "cands": cands, "ll": ll,
                        "where": cands[0] if cands else "", "pin": cands[0] if cands else "",
                        "asset": h["asset"], "key": keys.get(h.get("phone", "yogesh")) or next(iter(keys.values()))})
    import clips
    try:  # the day's real videos, best few seconds each (with their sound)
        import distill
        notes = {n.get("asset"): n for n in distill._cache().values()}
        for v in clips.real_clips(day):
            ll = tuple(v["ll"]) if v.get("ll") else None
            cands = landmark(ll) if ll else []
            out.append({"ts": v["ts"], "kind": "clip", "clip": v, "ll": ll, "cands": cands,
                        "title": (notes.get(v["id"]) or {}).get("summary", ""),
                        "where": cands[0] if cands else "", "pin": cands[0] if cands else ""})
    except Exception as e:
        print("real clips unavailable:", e)
    out.sort(key=lambda m: m["ts"])
    avoid = comic.CFG.get("avoid_food_words", [])
    if avoid:  # foods to leave out of the reels: drop dishes and photos that mention them
        rx = re.compile("|".join(avoid), re.I)
        before = len(out)
        out = [m for m in out if not rx.search(" ".join(str(m.get(k) or "") for k in ("title", "where", "pin", "desc")))]
        if len(out) < before:
            print(f"avoided {before - len(out)} moment(s) mentioning {', '.join(avoid)}")
    keep = []
    for m in out:  # the same dish shot twice in a minute -> keep one
        if keep and m["kind"] == keep[-1]["kind"] == "food" and m["ts"] - keep[-1]["ts"] < 90:
            continue
        keep.append(m)
    name_places(keep)
    try:  # what each photo/clip place is: Japanese name, founding year, a fact, a word (placefacts.py)
        import placefacts
        seen = {}
        for m in keep:
            if m["kind"] in ("photo", "clip") and m.get("ll"):
                k = (round(m["ll"][0], 3), round(m["ll"][1], 3))
                if k not in seen:
                    pl = placefacts.place_at(m["ll"])
                    seen[k] = placefacts.facts(pl) if pl else None
                f_ = seen[k]
                w_ = (m.get("where") or "").lower()
                t_ = ((f_ or {}).get("title") or "").lower()
                if f_ and w_ and t_ and t_ not in w_ and w_ not in t_:
                    f_ = None  # the nearest article is a different place (e.g. museum facts on a garden photo)
                m["facts"] = f_
    except Exception as e:
        print("place facts unavailable:", str(e)[:100])
    if motion:
        load_motion(keep)
    print("living photos:", sum(1 for m in keep if m.get("motion")), "| real clips:", sum(m["kind"] == "clip" for m in keep))
    return keep


def trip_moments(days):
    """The trip so far: the best few moments of each day (a heritage place, preferring one with an India link; a
    dish with its story; a clip or another photo), tagged with their day number, then their living photos."""
    sel = []
    for n, d in enumerate(days, 1):
        try:
            ms = moments(d, motion=False)
        except Exception as e:
            print("trip: no moments for", d, str(e)[:80])
            continue
        for m in ms:
            m["day_no"] = n
        her = [m for m in ms if m["kind"] in ("photo", "clip") and (m.get("facts") or {}).get("founded")]
        her.sort(key=lambda m: (not (m.get("facts") or {}).get("india_link"), m["facts"]["founded"]))
        food = sorted((m for m in ms if m["kind"] == "food"), key=lambda m: -len(m.get("desc") or ""))
        pick_ = her[:1] + food[:1]
        rest = [m for m in ms if m not in pick_ and m["kind"] in ("clip", "photo")]
        rest.sort(key=lambda m: m["kind"] != "clip")
        pick_ += rest[:2 - len(pick_)]  # two per day keeps the whole trip around 90 s
        sel += sorted(pick_, key=lambda m: m["ts"])
    load_motion(sel)
    return sel


def load_motion(keep):
    """Living photos: the phone's own motion clip, else an AI-animated one if made (living.py)."""
    import clips
    for m in keep:
        if m["kind"] == "clip" or m.get("motion"):
            continue
        path = None
        try:
            path = clips.motion_for(m["asset"], m["key"]) if m.get("asset") else clips.motion_at(m["motion_at"])
        except Exception:
            pass
        ai = os.path.join(HERE, "cache", "living", f"{m.get('asset') or int(m['ts'])}.mp4")
        if not path and os.path.exists(ai):
            path, m["ai_motion"] = ai, True
        if path:
            try:
                fr = clips.frames_of(path, size=(640, 640))
                if len(fr) >= 10:
                    m["motion"] = fr
            except Exception:
                pass


# ------------------------------------------------------------------ drawing
def ease(x):
    x = max(0.0, min(1.0, x))
    return 1 + 2.70158 * (x - 1) ** 3 + 1.70158 * (x - 1) ** 2  # back-out "pop"


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def fit_text(d, text, sz, maxw, weight="Bold"):
    while sz > 22 and d.textlength(text, font=F(sz, weight)) > maxw:
        sz -= 2
    while d.textlength(text, font=F(sz, weight)) > maxw and len(text) > 4:
        text = text[:-2].rstrip() + "…"
    return text, F(sz, weight)


def _blur(a, r):
    """Box blur (radius r) of a 2-D float array, edges padded."""
    a = np.pad(a.astype(np.float64), r, mode="edge")
    k = 2 * r + 1
    c = np.cumsum(np.pad(a, ((1, 0), (0, 0))), 0)
    a = (c[k:] - c[:-k]) / k
    c = np.cumsum(np.pad(a, ((0, 0), (1, 0))), 1)
    return ((c[:, k:] - c[:, :-k]) / k).astype(np.float32)


def scrub(a, box, thr=68):
    """Paint text out of a region, filling it from the surrounding map (blur of what's around, text excluded).
    The clock is read from the original frame first, so timing is unaffected."""
    x0, y0, x1, y1 = box
    reg = a[y0:y1, x0:x1].astype(np.float32)
    g = reg.mean(2)
    neutral = (reg.max(2) - reg.min(2)) < 40  # white/grey lettering, not the coloured map or trail
    m = ((g > thr) & neutral).astype(np.float32)
    m = (_blur(m, 5) > 0.01).astype(np.float32)  # grow to catch the soft edges of the letters
    keep = 1 - m
    out = reg.copy()
    for ch in range(3):
        num = _blur(reg[..., ch] * keep, 20)
        den = _blur(keep, 20) + 1e-3
        fill = num / den
        out[..., ch] = reg[..., ch] * keep + fill * m
    a = a.copy()
    a[y0:y1, x0:x1] = np.clip(out, 0, 255).astype(np.uint8)
    return a


def brand(im, summary=False):
    """'yGPT' where Dawarich's own link used to be (the export is made with its watermark off)."""
    d = ImageDraw.Draw(im)
    if summary:
        d.ellipse([51, 1850, 67, 1866], fill=tuple(int(v) for v in ACCENT) + (255,))
        d.text((84, 1858), "yGPT", font=F(32, "Regular"), fill=(236, 236, 236, 255), anchor="lm")
    else:
        f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 27)
        txt = "y G P T"
        d.text((540, 1868), txt, font=f, fill=(205, 205, 205, 255), anchor="mm")
    return im


def route_shape(img, day):
    """Like spotting shapes in clouds: Claude looks at the day's finished route and says what it resembles."""
    path, c = _cache("shapes.json")
    if day in c:
        return c[day]
    import uuid
    qa = os.path.join(HERE, "cache", "claude-qa")
    os.makedirs(qa, exist_ok=True)
    fn = f"route-{uuid.uuid4().hex[:8]}.jpg"
    im = img.convert("RGB")
    im.crop((0, 150, W, 1500)).save(os.path.join(qa, fn), quality=90)
    shape = None
    try:
        r = subprocess.run([comic.CLAUDE_BIN, "-p", "--tools", "Read", "--allowedTools", "Read", "--no-session-persistence",
                            "--output-format", "json", "--system-prompt", "You find playful shapes in drawings. JSON only."],
                           input=(f"Read the image file ./{fn}. It is a map with one day's travel route drawn as a coloured "
                                  "line. Like finding shapes in clouds, what does the route's overall outline look like? "
                                  "Pick something charming and recognisable (an animal, an object, a Japanese thing), "
                                  "1-4 words with an article, e.g. 'a fox', 'a crane in flight', 'a sleeping cat', "
                                  "'a bowl of ramen'. Reply {\"shape\": \"...\"}"),
                           capture_output=True, text=True, timeout=180, cwd=qa)
        txt = json.loads(r.stdout)["result"]
        shape = json.loads(txt[txt.find("{"): txt.rfind("}") + 1]).get("shape", "").strip()[:32] or None
    except Exception as e:
        print("route shape: claude unavailable", str(e)[:60])
    finally:
        try:
            os.remove(os.path.join(qa, fn))
        except OSError:
            pass
    if shape:
        c[day] = shape
        json.dump(c, open(path, "w"), ensure_ascii=False)
    return shape


SERIF_JP = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Black.ttc"
LABELLED = set()  # each place gets its museum label once per reel


def seal(text, size=150, seed=0):
    """A red shrine stamp (goshuin-style seal): the place's kanji in vertical columns, right to left."""
    chars = [c for c in text if not c.isspace()][:9]
    per = 3 if len(chars) > 4 else max(1, len(chars))
    cols = [chars[i:i + per] for i in range(0, len(chars), per)]
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([3, 3, size - 4, size - 4], radius=size // 10, fill=(186, 30, 26, 235))
    d.rounded_rectangle([10, 10, size - 11, size - 11], radius=size // 14, outline=(250, 236, 226, 255), width=3)
    fs = int((size - 30) / max(per, len(cols)) * 0.92)
    f = ImageFont.truetype(SERIF_JP, max(12, fs), index=0)
    colw = (size - 24) / len(cols)
    for ci, col in enumerate(cols):
        x = size - 12 - colw * (ci + 0.5)
        y0 = size / 2 - (len(col) * fs * 1.02) / 2
        for ri, ch in enumerate(col):
            d.text((x, y0 + ri * fs * 1.02 + fs / 2), ch, font=f, fill=(250, 238, 228, 255), anchor="mm")
    a = np.asarray(im).copy()
    noise = np.random.default_rng(seed).random(a.shape[:2]) < 0.07  # stamp texture
    a[noise, 3] = (a[noise, 3] * 0.35).astype(np.uint8)
    return Image.fromarray(a)


def placard(f):
    """A museum label: Japanese name, English name, founding year, one fact."""
    if not f or not (f.get("name_ja") or f.get("fact")):
        return None
    w = 620
    lay = Image.new("RGBA", (w, 400), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    y = 22
    if f.get("name_ja"):
        d.text((26, y), f["name_ja"], font=ImageFont.truetype(SERIF_JP, 38, index=0), fill=(35, 28, 24))
        y += 52
    sub = f["title"] + (f"  ·  founded {f['founded']}" if f.get("founded") else "")
    sub, fs = fit_text(d, sub, 26, w - 52, "Bold")
    d.text((26, y), sub, font=fs, fill=(150, 38, 30))
    y += 40
    if f.get("heritage"):  # official designations (Wikidata)
        hb, fh = fit_text(d, "  ·  ".join(f["heritage"][:2]), 22, w - 52, "Bold")
        d.text((26, y), hb, font=fh, fill=(95, 80, 60))
        y += 32
    if f.get("fact"):
        words, line, lines = f["fact"].split(), "", []
        ff = F(24, "Regular")
        for wd in words:
            if d.textlength((line + " " + wd).strip(), font=ff) > w - 52:
                lines.append(line); line = wd
            else:
                line = (line + " " + wd).strip()
        lines.append(line)
        for ln in lines[:2]:
            d.text((26, y), ln, font=ff, fill=(70, 60, 52)); y += 32
        if f.get("fact_source"):
            d.text((w - 26, y + 2), f"— {f['fact_source']}", font=F(18, "Regular"), fill=(140, 125, 110), anchor="ra")
            y += 26
    h = y + 18
    tag = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(tag).rounded_rectangle([0, 0, w - 1, h - 1], radius=14, fill=(246, 238, 220, 240),
                                          outline=(150, 38, 30, 200), width=2)
    tag.alpha_composite(lay.crop((0, 0, w, h)))
    return tag


def draw_label(base, label, x, y, alpha):
    if label is None or alpha <= 0.01:
        return
    l2 = label.copy()
    l2.putalpha(l2.split()[3].point(lambda v: int(v * min(1.0, alpha))))
    base.alpha_composite(l2, (int(max(10, min(W - label.width - 10, x))), int(y)))


def draw_stamps(fr, stamps, now_i):
    """Shrine stamps pressed onto the map where each notable place was reached."""
    for st_ in stamps:
        age = now_i - st_["at"]
        if age < 0:
            continue
        t = min(1.0, age / 6)
        sc = 1.8 - 0.8 * out_cubic(t)  # pressed down onto the paper
        im = st_["img"]
        im = im.resize((int(im.width * sc), int(im.height * sc)), Image.BICUBIC).rotate(st_["rot"], expand=True,
                                                                                     resample=Image.BICUBIC)
        if t < 1:
            im.putalpha(im.split()[3].point(lambda v: int(v * t)))
        x, y = st_["xy"]
        fr.alpha_composite(im, (int(max(0, min(W - im.width, x - im.width / 2))),
                                int(max(130, min(1650 - im.height, y - im.height / 2)))))


def stamp_page(stamps, day, trip=False):
    """The day's page of the stamp book: today's stamps, the oldest place, and the word of the day.
    trip=True: the whole book so far, up to 12 seals and every word collected (none is used up)."""
    page = Image.new("RGBA", (W, H), (240, 231, 210, 255))
    tex = np.random.default_rng(3).normal(0, 1, (H // 4, W // 4)).astype(np.float32)
    tex = np.asarray(Image.fromarray(((tex * 6) + 128).clip(0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC))
    arr = np.asarray(page).astype(np.float32)
    arr[..., :3] *= (tex[..., None] / 128.0)
    paper = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
    page = Image.new("RGBA", (W, H), (0, 0, 0, 0))  # content drawn on a clear layer, then centred on the paper
    d = ImageDraw.Draw(page)
    d.text((W / 2, 200), "旅の御朱印" if trip else "今日の御朱印", font=ImageFont.truetype(SERIF_JP, 76, index=0),
           fill=(35, 28, 24), anchor="mm")
    d.text((W / 2, 275), "our stamp book" if trip == "film" else "the stamp book so far" if trip else "today's stamps", font=F(36, "Regular"),
           fill=(110, 96, 86), anchor="mm")
    sts = stamps[:8] if trip else stamps[:6]
    per_row = 4 if len(sts) > 6 else 3 if len(sts) > 4 else max(1, len(sts))
    sz = 170 if per_row == 4 else 230
    for i, st_ in enumerate(sts):
        r, c = divmod(i, per_row)
        n_in_row = min(per_row, len(sts) - r * per_row)
        x = W / 2 + (c - (n_in_row - 1) / 2) * (sz + 70)
        y = 470 + r * (sz + (100 if trip else 120))
        im = seal(st_["facts"]["name_ja"], sz, seed=i).rotate(st_["rot"], expand=True, resample=Image.BICUBIC)
        page.alpha_composite(im, (int(x - im.width / 2), int(y - im.height / 2)))
        nm, fn = fit_text(d, st_["facts"]["title"], 26, sz + 60, "Regular")
        d.text((x, y + sz / 2 + 34), nm, font=fn, fill=(70, 60, 52), anchor="mm")
    y = 470 + ((len(sts) - 1) // per_row) * (sz + (100 if trip else 120)) + sz / 2 + 120
    old = [s_ for s_ in sts if s_["facts"].get("founded") and s_["facts"]["founded"] < 1900
           and s_["facts"].get("kind") in ("shrine", "temple", "castle", "garden", "museum")]  # historic places only
    if old:
        o = min(old, key=lambda s_: s_["facts"]["founded"])["facts"]
        yrs = int(day[:4]) - o["founded"]
        d.line([(160, y - 40), (W - 160, y - 40)], fill=(150, 38, 30), width=2)
        d.text((W / 2, y + 10), "oldest place we visited" if trip == "film" else "oldest place so far" if trip else "oldest place today", font=F(30, "Regular"), fill=(110, 96, 86), anchor="mm")
        t, ft = fit_text(d, f"{o['title']} · founded {o['founded']}", 40, W - 140)
        d.text((W / 2, y + 62), t, font=ft, fill=(35, 28, 24), anchor="mm")
        d.text((W / 2, y + 112), f"{yrs:,} years ago", font=F(34, "Bold"), fill=(150, 38, 30), anchor="mm")
        y += 190
    if trip:
        _, used = _cache("words_used.json")
        info = {s_["facts"]["word"]["kanji"]: s_["facts"]["word"] for s_ in stamps if (s_["facts"].get("word") or {}).get("kanji")}
        ws = [info.get(k, {"kanji": k}) for k, v in sorted(used.items(), key=lambda kv: kv[1]) if v <= day][:4]
        if ws:
            d.line([(160, y - 30), (W - 160, y - 30)], fill=(150, 38, 30), width=2)
            d.text((W / 2, y + 20), "words we collected · 集めた言葉", font=F(30, "Regular"), fill=(110, 96, 86), anchor="mm")
            fj = ImageFont.truetype(SERIF_JP, 74, index=0)
            for i, w_ in enumerate(ws):  # two columns: the word, then its reading and meaning
                r, c = divmod(i, 2)
                x_ = W / 2 + (-235 if c == 0 else 235)
                y_ = y + 115 + r * 150
                d.text((x_, y_), w_["kanji"], font=fj, fill=(35, 28, 24), anchor="mm")
                if w_.get("romaji"):
                    t_, ft_ = fit_text(d, f"{w_['romaji']} · {w_.get('meaning', '')}", 26, 420, "Regular")
                    d.text((x_, y_ + 62), t_, font=ft_, fill=(150, 38, 30), anchor="mm")
        word = None
    else:
        word = word_of_day(sts, day)
    if word:
        d.line([(160, y - 30), (W - 160, y - 30)], fill=(150, 38, 30), width=2)
        d.text((W / 2, y + 20), "word of the day · 今日の言葉", font=F(30, "Regular"), fill=(110, 96, 86), anchor="mm")
        d.text((W / 2, y + 140), word["kanji"], font=ImageFont.truetype(SERIF_JP, 150, index=0), fill=(35, 28, 24),
               anchor="mm")
        t, ft = fit_text(d, f"{word['romaji']} · {word['meaning']}", 40, W - 140)
        d.text((W / 2, y + 270), t, font=ft, fill=(150, 38, 30), anchor="mm")
    box = page.getbbox() or (0, 0, W, H)
    shift = int((H - (box[3] - box[1])) / 2 - box[1])
    paper.alpha_composite(page, (0, shift))
    return paper


def word_of_day(stamps, day):
    """One word per day, never the same word twice on the trip."""
    path, used = _cache("words_used.json")
    for st_ in stamps:
        w = st_["facts"].get("word")
        if w and (w["kanji"] not in used or used[w["kanji"]] == day):
            used[w["kanji"]] = day
            json.dump(used, open(path, "w"), ensure_ascii=False)
            return w
    return None


CAPTION_Y = 1255  # middle band: clear of Instagram's top bar and bottom buttons, below the cards
_CAPS = {}


def caption_img(text):
    """A narration caption: bold white text on a soft dark pill, up to 3 lines."""
    if text in _CAPS:
        return _CAPS[text]
    f = F(44, "Bold")
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    words, lines, line = text.split(), [], ""
    for w_ in words:
        if d.textlength((line + " " + w_).strip(), font=f) > W - 160:
            lines.append(line); line = w_
        else:
            line = (line + " " + w_).strip()
    lines.append(line)
    lines = lines[:3]
    lh = 58
    h_ = lh * len(lines) + 36
    wmax = max(d.textlength(l, font=f) for l in lines) + 60
    im = Image.new("RGBA", (W, h_ + 20), (0, 0, 0, 0))
    dd = ImageDraw.Draw(im)
    dd.rounded_rectangle([(W - wmax) / 2, 10, (W + wmax) / 2, 10 + h_], radius=26, fill=(10, 10, 14, 175))
    for i, l in enumerate(lines):
        dd.text((W / 2, 10 + 18 + lh * i + lh / 2), l, font=f, fill="white", anchor="mm")
    _CAPS[text] = im
    return im


def _shape_early(src, day):
    """The route-shape punchline, known before rendering so the narration can land it (cached per day)."""
    path, c = _cache("shapes.json")
    if day in c:
        return c[day]
    try:
        tmpimg = f"/tmp/shape-{day}.png"
        subprocess.run([FF, "-loglevel", "error", "-y", "-sseof", "-2", "-i", src, "-frames:v", "1", tmpimg], check=True)
        return route_shape(Image.open(tmpimg).convert("RGBA"), day) or ""
    except Exception:
        return ""


CARD = "polaroid"  # "material" for rounded Material cards (set per style in make)


def out_cubic(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class Card:
    """A polaroid with a quick, subtle life: it slides up, fades in and swings into its tilt (~0.4 s), the photo
    slowly drifts closer while it's up (Ken Burns), it eases back and dims when the next one arrives, and it
    sinks away when its moment is over."""
    TILTS = (-6, 5, -3, 7)

    def __init__(self, m, i, born):
        self.m, self.i, self.born = m, i, born
        self.retired = self.exiting = None
        src = ImageOps.exif_transpose(m["img"]).convert("RGB")
        self.photo = ImageOps.fit(src, (640, 640), centering=(0.5, m.get("focus", 0.5)))  # focus: 0 top .. 1 bottom; a little larger than shown, so it can zoom without blur
        self.frame = self._frame()
        self.rot = self.TILTS[i % 4]
        f = m.get("facts")
        self.label = None
        if f and f.get("kind") != "other" and f["title"] not in LABELLED:
            self.label = placard(f)
            LABELLED.add(f["title"])

    def _frame(self):
        m = self.m
        if CARD == "material":
            return self._frame_material()
        card = Image.new("RGB", (600, 770), "#fbfaf6")
        d = ImageDraw.Draw(card)
        t = dt.datetime.fromtimestamp(m["ts"], JST).strftime("%H:%M")
        title, f = fit_text(d, m["title"], 38, 556)
        d.text((300, 618), title, font=f, fill="#222", anchor="mm")
        if m["where"]:
            sub_t, fs = fit_text(d, m["where"], 28, 400, "Regular")
            e = comic.emoji_img("📍", 30)
            wsub = d.textlength(sub_t, font=fs)
            x0 = 300 - (wsub + 38) / 2
            card.paste(e, (int(x0), 662), e)
            d.text((x0 + 38, 677), sub_t, font=fs, fill="#555", anchor="lm")
        d.text((40, 735), t, font=F(26, "Regular"), fill="#888", anchor="lm")
        try:
            e = comic.emoji_img("🍜" if m["kind"] == "food" else "📸", 56)
            card.paste(e, (520, 702), e)
        except Exception:
            pass
        return card

    def _frame_material(self):
        """Material card: full-bleed photo with rounded top, title, a place chip and the time."""
        import styles
        m = self.m
        card = Image.new("RGB", (600, 770), (255, 255, 255))
        d = ImageDraw.Draw(card)
        title, f = fit_text(d, m["title"], 34, 540)
        d.text((30, 618), title, font=f, fill=styles.M_ON, anchor="lm")
        x = 30
        if m["where"]:
            wt, fs = fit_text(d, m["where"], 26, 380, "Bold")
            c = styles.chip(wt, fs, h=50)
            card.paste(c, (x, 662), c)
            x += c.width + 12
        t = dt.datetime.fromtimestamp(m["ts"], JST).strftime("%H:%M")
        d.text((570, 687), t, font=F(26, "Regular"), fill=styles.M_VAR, anchor="rm")
        return card

    def draw(self, base, f):
        if CARD == "material":
            return self._draw_material(base, f)
        age = f - self.born
        p = age / (0.4 * FPS)
        dy = 150 * (1 - out_cubic(p))
        rot = self.rot + (9 if self.i % 2 else -9) * (1 - ease(p))
        scale = 0.93 + 0.07 * ease(p)
        alpha = smooth(p * 1.8)
        dim = 0.0
        if self.retired is not None:
            q = smooth((f - self.retired) / 9)
            scale *= 1 - 0.15 * q
            dim = 0.14 * q
        if self.exiting is not None:
            e = smooth((f - self.exiting) / 10)
            dy += 140 * e * e
            alpha *= 1 - e
        if alpha <= 0.01:
            return base
        z = 1 + 0.07 * min(1.0, age / (5 * FPS))  # slow push-in on the photo
        cw = int(560 / z * 640 / 560)
        o = (640 - cw) // 2
        card = self.frame.copy()
        ph = self.photo
        mo = self.m.get("motion")
        if mo:  # living photo: the phone's motion clip plays, back and forth, while the card is up
            n = len(mo)
            k = age % (2 * n - 2) if n > 1 else 0
            ph = mo[k if k < n else 2 * n - 2 - k]
        card.paste(ph.crop((o, o, o + cw, o + cw)).resize((560, 560), Image.BICUBIC), (20, 20))
        if dim:
            card = Image.blend(card, Image.new("RGB", card.size, "black"), dim)
        c = card.convert("RGBA").resize((int(600 * scale), int(770 * scale)), Image.BICUBIC)
        c = c.rotate(rot, expand=True, resample=Image.BICUBIC)
        if alpha < 1:
            c.putalpha(c.split()[3].point(lambda v: int(v * alpha)))
        cx, cy = (330 if self.i % 2 == 0 else 750), int(640 + dy)
        sh = Image.new("RGBA", c.size, (0, 0, 0, 0))
        sh.paste((0, 0, 0, int(110 * alpha)), (0, 0), c.split()[3])
        lift = 1 - out_cubic(p)  # shadow is wider and softer while the card is still "in the air"
        base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8 + 10 * lift)),
                             (cx - c.width // 2 + 12 + int(10 * lift), cy - c.height // 2 + 18 + int(20 * lift)))
        base.alpha_composite(c, (cx - c.width // 2, cy - c.height // 2))
        if self.label is not None and self.retired is None:  # museum label slides in under the photo
            la = smooth((age - 8) / 8) * alpha
            draw_label(base, self.label, cx - self.label.width / 2, cy + c.height / 2 - 30 + 30 * (1 - la), la)
        return base


    def _draw_material(self, base, f):
        """Calm motion: fade + rise with a decelerating curve, no tilt; recedes slightly when the next arrives."""
        import styles
        age = f - self.born
        p = age / (0.35 * FPS)
        dy = 60 * (1 - out_cubic(p))
        scale = 0.96 + 0.04 * out_cubic(p)
        alpha = smooth(p * 1.5)
        if self.retired is not None:
            q = smooth((f - self.retired) / 9)
            scale *= 1 - 0.1 * q  # recedes, stays solid
        if self.exiting is not None:
            e = smooth((f - self.exiting) / 9)
            dy += 50 * e
            alpha *= 1 - e
        if alpha <= 0.01:
            return base
        z = 1 + 0.04 * min(1.0, age / (5 * FPS))
        cw = int(600 / z * 640 / 600)
        o = (640 - cw) // 2
        ph = self.photo
        mo = self.m.get("motion")
        if mo:
            n = len(mo)
            k = age % (2 * n - 2) if n > 1 else 0
            ph = mo[k if k < n else 2 * n - 2 - k]
        card = self.frame.copy()
        card.paste(ph.crop((o, o, o + cw, o + cw)).resize((600, 580), Image.BICUBIC), (0, 0))
        c = styles.rounded(card, 36).resize((int(600 * scale), int(770 * scale)), Image.BICUBIC)
        cx, cy = (330 if self.i % 2 == 0 else 750), 700 + dy
        styles.elevate(base, c, cx - c.width / 2, cy - c.height / 2, level=3, alpha=alpha)
        return base


class ClipCard:
    """A real video moment: a big framed clip with its own sound. Slides up, plays, sinks away."""

    def __init__(self, m, born, enter=8):
        import clips
        v = m["clip"]
        self.m, self.born, self.enter = m, born, enter
        self.frames = clips.frames_of(v["path"], v["start"], v["dur"], size=(760, 1240), fit="contain")
        self.n = len(self.frames)
        self.exiting = None
        d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        self.label, self.lf = fit_text(d, m["where"] or "", 34, 640)
        f = m.get("facts")
        self.placard = None
        if f and f.get("kind") != "other" and f["title"] not in LABELLED:
            self.placard = placard(f)
            LABELLED.add(f["title"])

    @property
    def length(self):
        return self.enter + self.n

    def draw(self, base, f):
        age = f - self.born
        p = age / self.enter
        k = min(max(0, age - self.enter), self.n - 1)
        im = self.frames[k]
        w, h = im.size
        if CARD == "material":
            card = Image.new("RGBA", (w, h + 90), (255, 255, 255, 255))
            card.paste(im, (0, 0))
            w, h = w - 28, h - 14  # keep the label positions below the video
        else:
            card = Image.new("RGBA", (w + 28, h + 96), (251, 250, 246, 255))
            card.paste(im, (14, 14))
        d = ImageDraw.Draw(card)
        e = comic.emoji_img("🎥", 40)
        card.alpha_composite(e, (22, h + 30))
        if self.label:
            d.text((74, h + 50), self.label, font=self.lf, fill="#333", anchor="lm")
        d.text((w + 10, h + 50), dt.datetime.fromtimestamp(self.m["ts"], JST).strftime("%H:%M"),
               font=F(28, "Regular"), fill="#888", anchor="rm")
        dy = 180 * (1 - out_cubic(p))
        alpha = smooth(p * 1.6)
        if self.exiting is not None:
            e2 = smooth((f - self.exiting) / 9)
            dy += 160 * e2 * e2
            alpha *= 1 - e2
        if alpha <= 0.01:
            return base
        if CARD == "material":
            import styles
            base.alpha_composite(Image.new("RGBA", (W, H), styles.M_SURFACE + (int(150 * alpha),)))
            c = styles.rounded(card, 36)
            x, y = (W - c.width) / 2, (H - c.height) / 2 + 20 + dy * 0.4
            styles.elevate(base, c, x, y, level=3, alpha=alpha)
            return base
        dim = Image.new("RGBA", (W, H), (0, 0, 0, int(120 * alpha)))  # the map steps back while the clip plays
        base.alpha_composite(dim)
        c = card.rotate(-1.5, expand=True, resample=Image.BICUBIC)
        if alpha < 1:
            c.putalpha(c.split()[3].point(lambda v: int(v * alpha)))
        x, y = (W - c.width) // 2, int((H - c.height) // 2 - 40 + dy)
        sh = Image.new("RGBA", c.size, (0, 0, 0, 0))
        sh.paste((0, 0, 0, int(130 * alpha)), (0, 0), c.split()[3])
        base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)), (x + 14, y + 22))
        base.alpha_composite(c, (x, y))
        if self.placard is not None:
            la = smooth((age - self.enter - 6) / 8) * alpha
            draw_label(base, self.placard, (W - self.placard.width) / 2, y + c.height - self.placard.height - 120, la)
        return base


# ------------------------------------------------------------------ teamLab-style light
PALETTE = [(255, 110, 199), (255, 168, 76), (255, 232, 120), (110, 236, 255), (186, 140, 255), (255, 255, 255)]


def glow(im, strength=0.6):
    """Bloom: bright neon lines get a soft halo (screen-blended), like light on a dark wall."""
    small = np.asarray(im.convert("RGB").resize((270, 480), Image.BILINEAR)).astype(np.float32)
    lum = small.max(-1, keepdims=True)
    hi = small * np.clip((lum - 120) / 135, 0, 1)
    halo = np.asarray(Image.fromarray(hi.astype(np.uint8)).filter(ImageFilter.GaussianBlur(5))
                      .resize((W, H), Image.BILINEAR)).astype(np.float32) / 255 * strength
    a = np.asarray(im.convert("RGB")).astype(np.float32) / 255
    out = 1 - (1 - a) * (1 - halo)
    return Image.fromarray((out * 255).astype(np.uint8)).convert("RGBA")


_SPRITES = {}


def flower(color, size):
    """A glowing five-petal flower of light."""
    size = max(6, int(size) // 2 * 2)
    k = (color, size)
    if k not in _SPRITES:
        S = 96
        lay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        for i in range(5):
            ang = math.radians(i * 72)
            cx, cy = S / 2 + 15 * math.cos(ang), S / 2 + 15 * math.sin(ang)
            d.ellipse([cx - 13, cy - 13, cx + 13, cy + 13], fill=color + (210,))
        d.ellipse([S / 2 - 8, S / 2 - 8, S / 2 + 8, S / 2 + 8], fill=(255, 255, 240, 255))
        halo = lay.filter(ImageFilter.GaussianBlur(9))
        halo.alpha_composite(lay)
        _SPRITES[k] = halo.resize((size, size), Image.LANCZOS)
    return _SPRITES[k]


class Petals:
    """Flowers of light that drift up from wherever you are, and bloom in bursts where a pin drops."""

    def __init__(self, seed=7):
        self.p = []
        self.rnd = np.random.default_rng(seed)
        self.last = None

    def emit(self, x, y, n=2, burst=False):
        r = self.rnd
        for _ in range(n):
            ang = r.uniform(0, 2 * math.pi)
            sp = r.uniform(2.5, 7.5) if burst else r.uniform(0.3, 1.6)
            self.p.append({"x": x + r.normal(0, 6), "y": y + r.normal(0, 6), "vx": math.cos(ang) * sp,
                           "vy": math.sin(ang) * sp - (0.4 if burst else 0.9), "age": 0,
                           "life": int(r.uniform(26, 48) if burst else r.uniform(34, 62)),
                           "size": r.uniform(26, 58) if burst else r.uniform(18, 40),
                           "c": PALETTE[int(r.integers(len(PALETTE)))], "ph": r.uniform(0, 6.3)})

    def follow(self, xy):
        """Called on map frames with the marker position: emit while moving."""
        if xy and self.last and math.hypot(xy[0] - self.last[0], xy[1] - self.last[1]) > 1.5:
            self.emit(*xy, n=3)
        self.last = xy or self.last

    def draw(self, im):
        keep = []
        for q in self.p:
            q["age"] += 1
            if q["age"] > q["life"]:
                continue
            q["x"] += q["vx"] + 0.6 * math.sin(q["ph"] + q["age"] / 7)
            q["y"] += q["vy"]
            q["vx"] *= 0.95
            q["vy"] = q["vy"] * 0.95 - 0.03
            t = q["age"] / q["life"]
            a = min(1.0, q["age"] / 5) * (1 - t) ** 1.3
            s = q["size"] * (0.6 + 0.6 * min(1.0, q["age"] / 8))
            sp = flower(q["c"], s)
            if a < 0.98:
                sp = sp.copy()
                sp.putalpha(sp.split()[3].point(lambda v, a=a: int(v * a)))
            x, y = int(q["x"] - sp.width / 2), int(q["y"] - sp.height / 2)
            if -sp.width < x < W and -sp.height < y < H:
                sx, sy = max(0, -x), max(0, -y)
                sw, sh = min(sp.width, W - x), min(sp.height, H - y)
                if sw > sx and sh > sy:
                    im.alpha_composite(sp.crop((sx, sy, sw, sh)), (max(0, x), max(0, y)))
            keep.append(q)
        self.p = keep
        return im


def pin_layer(pins, now_i, icons=True):
    """Pins dropped so far: a small icon at the spot and the place's name in a pill (labels skip if crowded)."""
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    placed = []
    for p in pins:
        age = now_i - p["at"]
        if age < 0:
            continue
        s = ease(age / 9)
        x, y = p["xy"]
        y = y - 40 * (1 - out_cubic(age / 8)) * (1 if age < 8 else 0)
        r = int(26 * s)
        if r < 2:
            continue
        if not icons:
            pass
        else:
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 235), outline=(214, 69, 65, 255), width=4)
        try:
            if not icons:
                raise ValueError
            e = comic.emoji_img(p["icon"], max(8, int(30 * s)))
            lay.alpha_composite(e, (int(x - e.width / 2), int(y - e.height / 2)))
        except Exception:
            pass
        name = p["name"]
        if not name or any(abs(x - px) < 220 and abs(y - py) < 46 for px, py in placed) or s < 0.6:
            continue
        name, f = fit_text(d, name, 26, 330)
        tw = d.textlength(name, font=f)
        lx = min(max(x + 34, 12), W - tw - 36)
        if x + 34 + tw + 24 > W:  # flip to the left of the pin near the right edge
            lx = max(12, x - 34 - tw - 24)
        if CARD == "material":
            d.rounded_rectangle([lx, y - 22, lx + tw + 24, y + 22], radius=22, fill=(255, 255, 255, 240),
                                outline=(202, 196, 208, 255), width=2)
            d.text((lx + 12, y), name, font=f, fill=(29, 27, 32), anchor="lm")
        else:
            d.rounded_rectangle([lx, y - 22, lx + tw + 24, y + 22], radius=22, fill=(20, 20, 24, 215))
            d.text((lx + 12, y), name, font=f, fill="white", anchor="lm")
        placed.append((x, y))
    return lay


def intro(first, day, day_no, city, title, weather, st=None):
    """2.8 s title card over the first map frame, in the style's look."""
    import styles
    st = st or styles.get("teamlab", day, day_no, {})
    base = st.intro_bg(first)
    out = []
    d0 = dt.date.fromisoformat(day)
    lines = st.intro_lines(day_no, city, JA.get(city, ""), d0.strftime("%A · %d %B %Y"), weather, title)
    cols = st.intro_cols
    n = int(2.8 * FPS)
    for k in range(n):
        fr = base.copy()
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        for j, (txt, f, y) in enumerate(lines):
            if not txt:
                continue
            a = smooth((k - j * 3) / 10)
            if d.textlength(txt, font=f) > W - 80:
                sz = f.size
                while sz > 20 and d.textlength(txt, font=f.font_variant(size=sz)) > W - 80:
                    sz -= 2
                f = f.font_variant(size=sz)
            c = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(c).text((W // 2, y + int(30 * (1 - a))), txt, font=f, fill=cols[j % len(cols)], anchor="mm")
            c.putalpha(c.split()[3].point(lambda v, a=a: int(v * a)))
            lay.alpha_composite(c)
        if st.intro_glow:
            fr.alpha_composite(lay.filter(ImageFilter.GaussianBlur(14)))  # text glows
        fr.alpha_composite(lay)
        fr = st.intro_fx(fr, k)
        if k > n - 10:  # fade into the map
            first_g = st.grade(Image.fromarray(first).convert("RGBA"))
            fr = Image.blend(fr, first_g, (k - (n - 10)) / 10)
        out.append(fr)
    return out


def tally(fr, ms, k, color="white"):
    n_food = sum(m["kind"] == "food" for m in ms)
    n_ph = sum(m["kind"] == "photo" for m in ms)
    places = len({m["pin"] for m in ms if m["pin"]})
    parts = [p for p in (f"🍜 {n_food} dish{'es' if n_food > 1 else ''}" if n_food else "", f"📸 {n_ph} photo{'s' if n_ph > 1 else ''}" if n_ph else "",
                         f"📍 {places} place{'s' if places > 1 else ''}" if places else "") if p]
    if not parts:
        return fr
    a = smooth(k / 12)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    f = F(40, "Bold")
    x, y = 60, 1340
    for p in parts:
        ic, txt = p.split(" ", 1)
        e = comic.emoji_img(ic, 46)
        lay.alpha_composite(e, (x, y - 23))
        d.text((x + 58, y), txt, font=f, fill=color, anchor="lm")
        x += 58 + int(d.textlength(txt, font=f)) + 50
    lay.putalpha(lay.split()[3].point(lambda v: int(v * a)))
    fr = fr.copy()
    fr.alpha_composite(lay)
    return fr


# ------------------------------------------------------------------ build
def projection(src, ym, day, days=None):
    """Fit screen x,y <- (lon, mercator lat) from where the marker is at each header time (overview camera is fixed).
    days: several days for the trip-so-far reel."""
    if days:
        pts = [p for d_ in days for p in comic.trail(d_)]
    else:
        nxt = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        pts = comic.trail(day) + comic.trail(nxt)[:200]
    if len(pts) < 5:
        return None
    ts = np.array([p[0] for p in pts], float)
    lat = np.array([p[1][0] for p in pts]); lon = np.array([p[1][1] for p in pts])
    A, B = [], []
    for i, a in enumerate(frames(src)):
        if i % 3 or progress(a) is None:
            continue
        t, m = header_time(a, ym), marker(a)
        if not (t and m):
            continue
        j = np.searchsorted(ts, t + 30)
        if j == 0 or j >= len(ts) or ts[j] - ts[j - 1] > 900:
            continue
        w = (t + 30 - ts[j - 1]) / max(1, ts[j] - ts[j - 1])
        la, lo = lat[j - 1] + w * (lat[j] - lat[j - 1]), lon[j - 1] + w * (lon[j] - lon[j - 1])
        A.append((lo, math.degrees(math.log(math.tan(math.pi / 4 + math.radians(la) / 2)))))
        B.append(m)
    if len(A) < 12:
        return None
    A, B = np.array(A), np.array(B)
    best = None
    for _ in range(2):  # fit, drop the worst 20 % (minute-resolution clock, GPS noise), refit
        Mx = np.c_[A[:, 0], np.ones(len(A))]
        My = np.c_[A[:, 1], np.ones(len(A))]
        cx = np.linalg.lstsq(Mx, B[:, 0], rcond=None)[0]
        cy = np.linalg.lstsq(My, B[:, 1], rcond=None)[0]
        err = np.hypot(Mx @ cx - B[:, 0], My @ cy - B[:, 1])
        best = (cx, cy, float(np.median(err)))
        keep = err <= np.percentile(err, 80)
        A, B = A[keep], B[keep]
    cx, cy, med = best
    print(f"map projection: {len(A)} fixes, median error {med:.0f}px")
    if med > 45 or cx[0] <= 0 or cy[0] >= 0:
        return None
    return lambda la, lo: (cx[0] * lo + cx[1],
                           cy[0] * math.degrees(math.log(math.tan(math.pi / 4 + math.radians(la) / 2))) + cy[1])


def _ts_of(x):
    """ground_start may give a datetime or an ISO string; routemap wants unix seconds."""
    if x is None:
        return None
    if isinstance(x, str):
        x = dt.datetime.fromisoformat(x)
    return x.timestamp() if hasattr(x, "timestamp") else float(x)


def ground_span(day):
    """(start, end) of the day's time on the ground, as unix seconds or None. A flight is a >300 km jump between points;
    the stretch with the most points is the real day: after the landing on arrival day, before take-off going home."""
    pts = comic.trail(day)
    cuts = [0] + [i + 1 for i, ((_, a), (_, b)) in enumerate(zip(pts, pts[1:])) if comic.km(a, b) > 300] + [len(pts)]
    if len(cuts) == 2:
        return None, None
    lo, hi = max(zip(cuts, cuts[1:]), key=lambda c: c[1] - c[0])
    end = None
    if hi < len(pts):  # flying out: drop the last few points if they're already in the air
        k, air = hi - 1, False
        while k > lo and comic.km(pts[k - 1][1], pts[k][1]) / max(1e-3, (pts[k][0] - pts[k - 1][0]) / 3600) > 180:
            k, air = k - 1, True
        end = pts[k - 1 if air and k > lo else k][0] + 1
    return (pts[lo][0] - 300 if lo else None), end


def ground_start(day):
    start = ground_span(day)[0]
    return dt.datetime.fromtimestamp(start, JST) if start else None


def make(day, src=None, out=None, send=False, style=None, variant="full"):
    """variant "full": the whole day; "insta": a ~40 s cut (short holds, short clips, fewer moments).
    Both open from space, carry a narrated voice-over with captions, and blend it with music and clip sound."""
    import styles
    insta = variant == "insta"
    is_film = variant == "film"  # the finished trip as one hand-picked story (film.py)
    trip = variant in ("trip", "film")  # the trip so far: one journey from day 1 to `day`
    HOLD_ = 0.9 if insta else 2.4 if is_film else 1.1 if trip else HOLD
    t0_day = comic.CFG["trip_start"]
    days = [(dt.date.fromisoformat(t0_day) + dt.timedelta(days=i)).isoformat()
            for i in range((dt.date.fromisoformat(day) - dt.date.fromisoformat(t0_day)).days + 1)] if trip else None
    style = style or comic.CFG.get("reel_style", "teamlab")
    look = styles.STYLES.get(style, styles.TeamLab).look
    global ACCENT
    h = look["track_color"].lstrip("#")
    ACCENT = np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)])
    out = out or os.path.join(HERE, "out", "japan-film.mp4" if is_film else f"trip-{day}.mp4" if trip else
                              (f"{day}-reel" if style == comic.CFG.get("reel_style", "teamlab") else f"{day}-reel-{style}")
                              + ("-insta" if insta else "") + ".mp4")
    own_map = not src and comic.CFG.get("map_engine", "routemap") == "routemap"
    if own_map:
        pass
    elif not src and trip:  # one route from the first day (after landing) to the end of `day`, a bit longer on screen
        import dawarich_video
        src = dawarich_video.export(day, os.path.join(HERE, "cache", f"route-trip-{day}-{style}.mp4"),
                                    start=ground_start(t0_day), look=dict(look, duration_sec="40"))
    elif not src:
        import dawarich_video
        src = dawarich_video.export(day, os.path.join(HERE, "cache", f"route-{day}{'' if style == 'teamlab' else '-' + style}.mp4"),
                                    start=ground_start(day), look=dict(look))
    groups = film_lines = None
    if is_film:
        import film
        ms, groups, film_lines = film.build()
        import routemap  # stay a little higher at each stop: shorter flights at the same calm speed
        routemap.ZL, routemap.DETOURS = 14.6, False
    else:
        ms = trip_moments(days) if trip else moments(day)
    if own_map:  # the map is drawn from GPS: exact clock and marker for every frame, pins and day chips included
        import routemap
        src = os.path.join(HERE, "cache", f"routemap-{'film-' if is_film else 'trip-' if trip else ''}{day}.mp4")
        g_end = ground_span(day)[1]  # flying home: the map stops at take-off; in-flight moments follow as the ending
        _, rmeta = routemap.for_reel(days or [day], ms, 45.0 if trip else 30.0, src,
                                      start=_ts_of(ground_start(t0_day if trip else day)), end=g_end, groups=groups)
    ym = (int(t0_day[:4]), int(t0_day[5:7]), int(t0_day[8:10])) if trip else (int(day[:4]), int(day[5:7]))
    day_no = (dt.date.fromisoformat(day) - dt.date.fromisoformat(comic.CFG["trip_start"])).days + 1
    print(f"{len(ms)} moments:", ", ".join(f"{dt.datetime.fromtimestamp(m['ts'], JST):%H:%M} {m['pin']}" for m in ms))
    # some looks hide the clock/marker (white roads under the digits): read them from the standard export of the
    # same day, which Dawarich animates identically frame for frame
    refdata = None
    st_cls = styles.STYLES.get(style, styles.TeamLab)
    clock_src = src
    if own_map:
        refdata = [(r_[0], r_[1], tuple(r_[2]) if r_[2] else None) for r_ in rmeta]
        proj = lambda la, lo: (refdata[min(nstate["fi"], len(refdata) - 1)][2] or (-99, -99))  # pins: where the head is now
    elif st_cls.needs_ref:
        import dawarich_video
        clock_src = os.path.join(HERE, "cache", f"route-trip-{day}.mp4" if trip else f"route-{day}.mp4")
        if not os.path.exists(clock_src):
            dawarich_video.export(day, clock_src, start=ground_start(t0_day if trip else day),
                                  look=dict(styles.TeamLab.look, **({"duration_sec": "40"} if trip else {})))
        own = ACCENT
        h2 = styles.TeamLab.look["track_color"].lstrip("#")
        ACCENT = np.array([int(h2[i:i + 2], 16) for i in (0, 2, 4)])
        refdata = [(progress(a_), header_time(a_, ym), marker(a_)) for a_ in frames(clock_src)]
        proj = projection(clock_src, ym, day, days)
        ACCENT = own
    else:
        proj = projection(src, ym, day, days)
    pins = []
    # intro facts
    script = {}
    try:
        script = json.load(open(os.path.join(HERE, "out", f"{day}.json")))
    except (OSError, ValueError):
        pass
    lls = [m["ll"] for m in ms if m["ll"]]
    city = "Japan" if trip else (city_of(lls[len(lls) // 2]) if lls else "")
    temps = [p["weather"]["temp"] for p in script.get("panels", []) if p.get("weather")]
    conds = [p["weather"]["cond"] for p in script.get("panels", []) if p.get("weather")]
    weather = "" if trip or ground_span(day)[1] else (f"{min(temps)}–{max(temps)}°C · {max(set(conds), key=conds.count)}" if temps else "")
    if trip:
        script = {"title": film.TITLE if is_film else f"The trip so far · {len(days)} days"}
    st = styles.get(style, day, day_no, {"city": city, "title": script.get("title", "")})
    if insta:  # the best few: up to 2 clips, then photos/dishes with place facts first, spread through the day
        clips_ = [m for m in ms if m["kind"] == "clip"][:2]
        rest = sorted([m for m in ms if m["kind"] != "clip"], key=lambda m: (not m.get("facts"), m["kind"] == "food"))
        ms = sorted(clips_ + rest[:max(0, 9 - len(clips_))], key=lambda m: m["ts"])
    # narration: Claude writes lines anchored to moments; Kokoro voices them (narration.py)
    voiced = []
    try:
        import narration
        if trip:
            km = round(sum(comic.stats(comic.trail(d_))[0] for d_ in days if comic.trail(d_)), 1)
            cities = []
            for m_ in ms:
                if m_.get("ll"):
                    c_ = city_of(m_["ll"])
                    if c_ and c_ not in cities:
                        cities.append(c_)
        else:
            km = comic.stats(comic.trail(day))[0] if comic.trail(day) else ""
        shp = _shape_early(src, variant + "-" + day if trip else day)
        lines = film_lines + film.ending(shp) if is_film else narration.script(day, ms, variant, {"day_no": day_no, "city": city, "title": script.get("title", ""),
                                                    "cities": ", ".join(cities) if trip else "",
                                                    "date": dt.date.fromisoformat(day).strftime("%A %d %B"),
                                                    "km": (f"about {int(round(km / 50.0) * 50)}" if trip else round(km)) if isinstance(km, (int, float)) else km,
                                                    "shape": shp})
        voiced = narration.voice(lines)
        print(f"narration: {len(voiced)} lines, {sum(v['secs'] for v in voiced):.0f} s")
    except Exception as e:
        print("narration unavailable:", str(e)[:120])
    global CARD
    CARD = getattr(st, "card", "polaroid")
    print("style:", st.name)

    tmp = out + ".video.mp4"
    enc = subprocess.Popen([FF, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
                            "-maxrate", "9000k", "-bufsize", "18000k", "-preset", "slow", tmp], stdin=subprocess.PIPE)  # sharp map detail
    count = [0]

    placed, captions, nstate = [], [], {"free": 0.0, "fired": set()}
    if own_map:
        nstate["cap_y"] = 1560  # no route HUD at the bottom: captions sit below the photo cards
    if trip:  # title card: "7 DAYS · the trip so far" instead of "DAY 7"
        _il = st.intro_lines
        def _trip_lines(day_no_, city_, ja_, date_, weather_, title_):
            ls = _il(day_no_, city_, ja_, date_, weather_, title_)
            ls[0] = ("旅の記録", ls[0][1], ls[0][2])
            if is_film:
                a_, b_ = dt.date.fromisoformat(days[0]), dt.date.fromisoformat(days[-1])
                ls[4] = (f"{a_:%d %B} – {b_:%d %B %Y}".replace("0" + str(b_.day), str(b_.day)), ls[4][1], ls[4][2])
            ls[1] = (f"{len(days)} DAYS", ls[1][1].font_variant(size=118), ls[1][2])  # fits inside the sun
            return ls
        st.intro_lines = _trip_lines

    def narrate(anchor):
        """Start every line tied to this anchor now (or right after the previous line ends)."""
        if anchor in nstate["fired"]:
            return
        nstate["fired"].add(anchor)
        for v in voiced:
            if v["anchor"] == anchor:
                t0 = max(count[0] / FPS + 0.15, nstate["free"] + 0.3)
                nstate["free"] = t0 + v["secs"]
                placed.append((t0, v["audio"]))
                captions.append((t0, t0 + v["secs"], v.get("caption") or v["text"]))
        return max(0.0, nstate["free"] - count[0] / FPS)

    def put(im):
        t = count[0] / FPS
        cap = next((c for c in captions if c[0] <= t < c[1] + 0.2), None)
        if cap:
            im = im.convert("RGBA")
            im.alpha_composite(caption_img(cap[2]), (0, nstate.get("cap_y", CAPTION_Y)))
        enc.stdin.write(np.asarray(im.convert("RGB")).tobytes())
        count[0] += 1

    cards, j, last, linger, now, summary_k, started, route_seen, last_route = [], 0, None, 0, 0.0, 0, False, False, None
    audio_events = []
    shape = None
    stamps = []
    LABELLED.clear()

    def add_stamp(m, x, y):
        f = m.get("facts")
        if (f and f.get("name_ja") and f.get("kind") != "other"
                and f["title"] not in {s_["facts"]["title"] for s_ in stamps}):
            stamps.append({"xy": (x + 64, y - 70), "img": seal(f["name_ja"], 92, seed=len(stamps)),
                           "rot": (-8, 6, -4, 9, -6)[len(stamps) % 5], "at": count[0], "facts": f})
    _blank = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    PL = (lambda *a_, **k_: _blank) if own_map else pin_layer
    DS = (lambda *a_, **k_: None) if own_map else draw_stamps
    petals = st.fx() or Petals()
    PTS = {"food": 100, "photo": 50, "clip": 250}
    from collections import deque
    hist = deque(maxlen=18)
    for fi, a in enumerate(frames(src)):
        nstate["fi"] = fi
        if is_film and started and fi < len(rmeta) and rmeta[fi][3] is not None:
            narrate(f"c{rmeta[fi][3]}")  # the chapter's line, as the camera takes off for it
        rd = refdata[fi] if refdata and fi < len(refdata) else None
        if not started:
            earth = None
            if comic.CFG.get("earth_intro", True):  # the zoom from space onto where we are (earthzoom.py)
                try:
                    ep = os.path.join(HERE, "cache", f"earth-{day}.npz")
                    if not os.path.exists(ep):
                        subprocess.run([sys.executable, os.path.join(HERE, "earthzoom.py"), day, "8"], cwd=HERE,
                                       timeout=1800, check=True)
                    earth = np.load(ep)["frames"]
                    if insta:
                        earth = earth[::2]  # 4 s from space instead of 8
                    narrate("open")
                    for e_ in earth:
                        put(Image.fromarray(e_))
                except Exception as e:
                    print("earth intro skipped:", str(e)[:100])
                    earth = None
            narrate("open")
            intro_frames = intro(a if own_map else scrub(a, (14, 26, 560, 124)), day, day_no, city, script.get("title", ""), weather, st)
            for k_, fr in enumerate(intro_frames):
                if earth is not None and k_ < 12:  # cross-fade from the landing view into the title card
                    fr = Image.blend(Image.fromarray(earth[-1]).convert("RGBA"), fr.convert("RGBA"), (k_ + 1) / 12)
                if k_ == len(intro_frames) - 12:  # before the title fades into the map, wait for the hook line
                    while count[0] / FPS < nstate["free"] - 0.3:
                        put(fr)
                put(fr)
            started = True
        f = rd[0] if rd else progress(a)
        is_summary = f is None and route_seen
        clean = a if own_map else (scrub(a, (1080 - 1060, 1832, 1060, 1885)) if is_summary else scrub(a, (14, 26, 560, 124)))
        base = brand(Image.fromarray(clean).convert("RGBA"), summary=is_summary)
        if f is None and not own_map:
            base = st.grade(base, summary=True)
        if f is None and route_seen and j < len(ms):
            now = ms[-1]["ts"]  # the animation's clock stopped early (no points late in the day): show what's left
            base, a_summary = last_route, base
        else:
            a_summary = None
        if f is not None and a_summary is None:
            base = base if own_map else st.grade(base)
            petals.follow(rd[2] if rd else marker(a))
        if f is not None or not route_seen or a_summary is not None:
            if f is not None:
                route_seen = True
                hist.append(base)
                last_route = hist[0]  # ~0.6 s back: clear of the cross-fade into the summary card
            t = (rd[1] if rd else header_time(a, ym)) if a_summary is None else None
            if trip and t and hasattr(st, "_seal"):  # the corner seal turns with the day chip
                dn_ = (dt.datetime.fromtimestamp(t, JST).date() - dt.date.fromisoformat(t0_day)).days + 1
                if dn_ != getattr(st, "day_no", None) and dn_ >= 1:
                    st.day_no = dn_; st.seal = st._seal()
            if t and t >= now:
                now = t  # the clock only moves forward; misread frames keep the last time
            while j < len(ms) and ms[j]["ts"] <= now + 59:  # pause on each moment the clock has reached
                m = ms[j]
                if m["kind"] == "clip":
                    for c in cards:  # photos make way for the video
                        if c.exiting is None:
                            c.exiting = count[0]
                    need = narrate(f"m{j}")
                    cc = ClipCard(m, count[0])
                    if insta:  # short clips in the Insta cut
                        cc.frames = cc.frames[:int(1.8 * FPS)]
                        cc.n = len(cc.frames)
                    audio_events.append({"at": (count[0] + cc.enter) / FPS, "path": m["clip"]["path"],
                                         "start": m["clip"]["start"], "dur": cc.n / FPS})
                    extra = max(0, int((need + 0.3) * FPS) - cc.length)  # hold the clip's last frame for the voice
                    for k in range(cc.length + extra + 10):
                        if k == cc.length + extra:
                            cc.exiting = count[0]
                        fr = base.copy()
                        fr.alpha_composite(PL(pins, count[0], st.pin_icons)); DS(fr, stamps, count[0]); petals.draw(fr); st.hud(fr, {"now": now, "events": len(pins)})
                        for c in cards:
                            fr = c.draw(fr, count[0])
                        put(cc.draw(fr, count[0]))
                    cards = []
                    if proj and m["ll"]:
                        x, y = proj(*m["ll"])
                        if 30 < x < W - 30 and 130 < y < 1680:
                            pins.append({"xy": (x, y), "name": m["pin"], "icon": "🎥", "at": count[0]})
                            add_stamp(m, x, y)
                            petals.emit(x, y, n=45, burst=True, **({"points": PTS["clip"]} if st.name == "arcade" else {}))
                    j += 1
                    linger = 60
                    continue
                for c in cards:
                    if c.retired is None:
                        c.retired = count[0]
                need = narrate(f"m{j}")  # the picture stays until its line has been said
                cards = [c for c in cards if c.exiting is None][-1:] + [Card(m, j, count[0])]
                if proj and m["ll"]:
                    x, y = proj(*m["ll"])
                    if 30 < x < W - 30 and 130 < y < 1680:
                        pins.append({"xy": (x, y), "name": m["pin"], "icon": "🍜" if m["kind"] == "food" else "📸",
                                     "at": count[0]})
                        add_stamp(m, x, y)
                        petals.emit(x, y, n=45, burst=True, **({"points": PTS[m["kind"]]} if st.name == "arcade" else {}))
                for k in range(int(max(HOLD_, need + 0.3) * FPS)):
                    fr = base.copy()
                    fr.alpha_composite(PL(pins, count[0], st.pin_icons)); DS(fr, stamps, count[0]); petals.draw(fr); st.hud(fr, {"now": now, "events": len(pins)})
                    for c in cards:
                        fr = c.draw(fr, count[0])
                    put(fr)
                j += 1
                linger = 0
            fr = base.copy()
            fr.alpha_composite(PL(pins, count[0], st.pin_icons)); DS(fr, stamps, count[0]); petals.draw(fr); st.hud(fr, {"now": now, "events": len(pins)})
            linger += 1
            if linger == 50:
                for c in cards:
                    c.exiting = count[0]
            for c in cards:
                fr = c.draw(fr, count[0])
            put(fr)
            if a_summary is not None:
                if shape is None:
                    shape = route_shape(a_summary, variant + "-" + day if trip else day) or ""
                narrate("end")
                fr = st.outro(a_summary if is_film else tally(a_summary, ms, summary_k, st.text), summary_k, {"ms": ms, "shape": shape, "label": "our trip looks like" if is_film else ""})
                summary_k += 1
                put(fr)
        else:
            if shape is None:
                shape = route_shape(base, variant + "-" + day if trip else day) or ""
            narrate("end")
            fr = st.outro(base if is_film else tally(base, ms, summary_k, st.text), summary_k, {"ms": ms, "shape": shape, "label": "our trip looks like" if is_film else ""})  # + tally
            summary_k += 1
            put(fr)
        last = fr
    # closing: hold the summary card a moment, then fade out (the comic is its own 07:00 notification)
    if last is not None and is_film:  # the film ends on its closing page
        while count[0] / FPS < nstate["free"] + 0.4:
            put(last)
        stamps = []
        tex = np.random.default_rng(3).normal(0, 1, (H // 4, W // 4)).astype(np.float32)
        tex = np.asarray(Image.fromarray(((tex * 6) + 128).clip(0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC))
        paper = Image.fromarray((np.array([240, 231, 210], np.float32) * (tex[..., None] / 128.0)).clip(0, 255).astype(np.uint8)).convert("RGBA")
        n_ = int(9 * FPS)
        nstate["cap_y"] = 1735   # below the route drawn along the bottom
        for k in range(n_):
            if k == int(1.2 * FPS):
                narrate("goodbye")
            pg = film.goodbye_page(k, n_, paper, FPS)
            put(Image.blend(last.convert("RGBA"), pg, smooth(k / (0.8 * FPS))) if k < 0.8 * FPS else pg)
        last = pg
    if last is not None and stamps:  # today's page of the stamp book: stamps, oldest place, word of the day
        pg = stamp_page(stamps, day, trip="film" if is_film else trip)
        nstate["cap_y"] = 1765 if trip else 1600  # the stamp page fills the middle: captions go to its empty bottom
        for k in range(int(0.6 * FPS)):
            put(Image.blend(last.convert("RGBA"), pg, smooth(k / (0.6 * FPS))))
        for k in range(int((2.5 if insta else 4.5) * FPS)):
            put(pg)
        last = pg
    if last is not None:
        while count[0] / FPS < nstate["free"] - 1.2:  # let the last line finish before the fade
            put(last)
        black = Image.new("RGBA", (W, H), (0, 0, 0, 255))
        for k in range(int(2.2 * FPS)):
            fade = smooth((k - 0.8 * FPS) / (1.4 * FPS))
            put(Image.blend(last.convert("RGBA"), black, fade) if fade > 0 else last)
    enc.stdin.close()
    enc.wait()
    secs = count[0] / FPS
    # music
    import music
    daily_track = os.path.join(HERE, "music", f"day-{day}.wav")  # a new soundtrack made for this day (music.daily)
    track = (daily_track if os.path.exists(daily_track) else None) or st.music() or music.pick(day)
    if trip:
        try:
            track = film.soundtrack() if is_film else music.trip_track() or track
        except Exception as e:
            print("trip music unavailable:", str(e)[:80])
    narr_path = None
    if placed:
        import narration
        narr_path = narration.track(placed, secs, out + ".voice.wav")
    nramps = [f"clip(min((t-({a0 - 0.5:.2f}))/0.35,({a0 + len(au) / narration.SR + 0.4:.2f}-t)/0.35),0,1)"
              for a0, au in placed] if placed else []
    nduck = nramps[0] if nramps else "0"
    for r_ in nramps[1:]:
        nduck = f"max({nduck},{r_})"
    if track:
        inputs = ["-i", tmp, "-stream_loop", "-1", "-i", track]  # loops if the reel outlasts the track
        # music eases down around each clip (0.7 s ramps) instead of switching; clips fade in/out softly
        ramps = [f"clip(min((t-{e['at'] - 0.9:.2f})/0.7,({e['at'] + e['dur'] + 0.9:.2f}-t)/0.7),0,1)" for e in audio_events]
        duck = ramps[0] if ramps else "0"
        for r_ in ramps[1:]:
            duck = f"max({duck},{r_})"
        chains = [f"[1:a]atrim=0:{secs:.2f},bass=g=4:f=110,treble=g=3:f=6000,"  # punchier low end, brighter top
                  f"acompressor=threshold=0.15:ratio=3:attack=15:release=180:makeup=1.6,"
                  f"loudnorm=I=-15:TP=-1.5:LRA=9,aresample=48000,"
                  f"volume='(1-0.68*({duck}))*(1-0.5*({nduck}))':eval=frame,"
                  f"afade=t=in:d=1,afade=t=out:st={max(0, secs - 2.5):.2f}:d=2.5[m]"]
        mix = ["[m]"]
        for i, e in enumerate(audio_events):  # each real clip's own sound, where it plays
            inputs += ["-i", e["path"]]
            ms_ = int(e["at"] * 1000)
            chains.append(f"[{i + 2}:a]atrim={e['start']:.2f}:{e['start'] + e['dur']:.2f},asetpts=PTS-STARTPTS,"
                          f"loudnorm=I=-19:TP=-2,aresample=48000,highpass=f=90,"
                          f"afade=t=in:d=0.6,afade=t=out:st={max(0, e['dur'] - 0.7):.2f}:d=0.7,"
                          f"adelay={ms_}|{ms_},volume='1-0.55*({nduck})':eval=frame[c{i}]")
            mix.append(f"[c{i}]")
        if narr_path:  # the voice-over, on top
            inputs += ["-i", narr_path]
            chains.append(f"[{inputs.count('-i') - 1}:a]aresample=48000,volume=1.7[nv]")
            mix.append("[nv]")
        chains.append("".join(mix) + f"amix=inputs={len(mix)}:normalize=0:duration=first,alimiter=limit=0.95[a]")
        r_mix = subprocess.run([FF, "-loglevel", "error", "-y", *inputs, "-filter_complex", ";".join(chains),
                        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                        "-shortest", "-movflags", "+faststart", out], capture_output=True, text=True)
        if r_mix.returncode != 0:
            raise RuntimeError("audio mix failed: " + r_mix.stderr[-600:])
        os.remove(tmp)
        if narr_path and os.path.exists(narr_path):
            os.remove(narr_path)
    else:
        os.replace(tmp, out)
    if os.path.getsize(out) > 90e6:  # keep under the phone-delivery limit (ntfy: 100 MB): re-encode the video to a size budget
        kbps = int(88e6 * 8 / secs / 1000) - 220
        shrunk = out + ".fit.mp4"
        subprocess.run([FF, "-loglevel", "error", "-y", "-i", out, "-c:v", "libx264", "-b:v", f"{kbps}k",
                        "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k", "-preset", "slow", "-c:a", "copy",
                        "-movflags", "+faststart", shrunk], check=True)
        os.replace(shrunk, out)
    print(f"saved {out} ({secs:.1f}s, {os.path.getsize(out) / 1e6:.1f} MB, music: {os.path.basename(track) if track else 'none'})")
    if send:
        comic.ntfy_put(out, ("🎞️ Our Japan film" if is_film else f"🌏 The trip so far: days 1–{day_no}" if trip else
                             f"{'📱 Day ' + str(day_no) + ' Insta reel' if insta else '🎬 Day ' + str(day_no) + ' reel'}"
                             + (f": {city}" if city else "")),
                       script.get("title", "Your day on the map"), tags="movie_camera",
                       at=str(int(comic.deliver_at()) + (1200 if trip else 960 if insta else 900)) if comic.deliver_at() else None)  # 07:15 / 07:20
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make"])
    ap.add_argument("day")
    ap.add_argument("video", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--style")
    ap.add_argument("--variant", default="full", choices=["full", "insta", "trip", "film"])
    a = ap.parse_args()
    make(a.day, a.video, a.out, a.send, a.style, a.variant)
