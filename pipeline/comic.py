#!/usr/bin/env python3
"""Day Comic: turns a trip day (sheet + Trip Copilot log + Dawarich trail) into a
3-panel comic drawn on the local GPU, and pushes it to the phone via ntfy.

  comic.py make [YYYY-MM-DD] [--no-send] [--demo]   # default: today (JST)
  comic.py book                                      # all days -> out/japan-comic-book.pdf
"""
import argparse, datetime as dt, hashlib, io, json, math, os, re, subprocess, sys, textwrap, time
from zoneinfo import ZoneInfo

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json")))
OUT = os.path.join(HERE, "out")
JST = ZoneInfo("Asia/Tokyo")
UA = "DayComic/1.0 (personal trip diary; self-hosted)"
FONT_B = "/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"
FONT_R = "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"
STYLES = {
    "comic": ("vibrant hand-drawn comic book panel, bold clean ink outlines, flat cel shading, warm cheerful colors, "
              "detailed Japanese background, cinematic composition"),
    "anime": ("anime-style illustration, clean cel shading, expressive anime faces with bright eyes, soft vibrant colours, "
              "beautifully detailed painted backgrounds, cinematic anime key-visual composition, gentle lighting"),
}
STYLE = STYLES["comic"]
TRACE = {}
NO_TEXT = "no text, no letters, no speech bubbles, no captions, no watermark"


def km(a, b):
    p = math.pi / 180
    h = (math.sin((b[0] - a[0]) * p / 2) ** 2
         + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


# ------------------------------------------------------------------ gather
def day_info(day):
    r = requests.get(f"{CFG['copilot_url']}/day", params={"d": day, "t": CFG["copilot_token"]}, timeout=20)
    r.raise_for_status()
    return r.json()


def trail(day):
    start = dt.datetime.fromisoformat(day).replace(tzinfo=JST)
    pts, page = [], 1
    while page < 50:
        r = requests.get(f"{CFG['dawarich_url']}/api/v1/points",
                         params={"start_at": start.astimezone(dt.timezone.utc).isoformat(),
                                 "end_at": (start + dt.timedelta(days=1)).astimezone(dt.timezone.utc).isoformat(),
                                 "per_page": 500, "page": page, "order": "asc"},
                         headers={"Authorization": f"Bearer {CFG['dawarich_key']}", "Host": "localhost"}, timeout=30)
        batch = r.json()
        if not batch:
            break
        for p in batch:
            m = re.match(r"POINT \(([-\d.]+) ([-\d.]+)\)", p.get("lonlat", ""))
            if m and (p.get("accuracy") or 0) <= 100:
                pts.append((int(p["timestamp"]), (float(m.group(2)), float(m.group(1)))))
        page += 1
    return sorted(pts)


def stats(pts):
    """Distance travelled and dwell stops (>=20 min within 200 m)."""
    dist, stops, i = 0.0, [], 0
    for (_, a), (_, b) in zip(pts, pts[1:]):
        d = km(a, b)
        if d < 50:  # ignore GPS jumps / flights
            dist += d
    while i < len(pts):
        j = i
        while j + 1 < len(pts) and km(pts[i][1], pts[j + 1][1]) < 0.2:
            j += 1
        if pts[j][0] - pts[i][0] >= 1200:
            stops.append({"ll": pts[i][1], "from": pts[i][0], "mins": (pts[j][0] - pts[i][0]) // 60})
        i = j + 1
    return round(dist, 1), stops


def place_name(ll, cache={}):
    path = os.path.join(HERE, "cache", "revgeo.json")
    if not cache:
        try:
            cache.update(json.load(open(path)))
        except (OSError, ValueError):
            pass
    k = f"{ll[0]:.4f},{ll[1]:.4f}"
    if k not in cache:
        try:
            r = requests.get("https://nominatim.openstreetmap.org/reverse",
                             params={"lat": ll[0], "lon": ll[1], "format": "json", "zoom": 17, "accept-language": "en"},
                             headers={"User-Agent": UA}, timeout=20).json()
            a = r.get("address", {})
            cache[k] = r.get("name") or a.get("tourism") or a.get("amenity") or a.get("neighbourhood") or a.get("suburb") or ""
            time.sleep(1.1)
            json.dump(cache, open(path, "w"), ensure_ascii=False)
        except Exception:
            return ""
    return cache[k]


# ------------------------------------------------------------------ story
WMO = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "heavy showers",
       95: "thunderstorm"}

WARDROBE = {  # (Yogesh, Partner) options per temperature band; picked per day so outfits change
    "cold": [("a charcoal wool overcoat over a grey turtleneck", "a long camel wool coat with a cream scarf"),
             ("an olive parka and a knit beanie", "a black puffer jacket and a red knit beanie"),
             ("a navy peacoat with a plaid scarf", "a burgundy wool coat with a grey scarf"),
             ("a dark green quilted jacket over a hoodie", "a white puffer jacket with mittens")],
    "cool": [("a navy knit crew-neck sweater", "a beige trench coat over a striped top"),
             ("a denim jacket over a white tee", "a mustard cardigan over a black top"),
             ("a maroon hoodie", "a green bomber jacket"),
             ("a grey zip fleece", "a navy knit sweater with a white collar"),
             ("a brown corduroy jacket", "a soft pink sweater and denim jacket")],
    "mild": [("a light blue oxford shirt", "a floral blouse"), ("a white linen shirt", "a striped t-shirt"),
             ("a green polo shirt", "a yellow sundress with a light cardigan")],
}


def geocode(place, cache={}):
    path = os.path.join(HERE, "cache", "geocode.json")
    if not cache:
        for f in (path, os.path.expanduser("~/trip-copilot/app/places_override.json")):
            try:
                cache.update(json.load(open(f)))
            except (OSError, ValueError):
                pass
    if place in cache:
        v = cache[place]
        return tuple(v["ll"]) if isinstance(v, dict) and v.get("ll") else (tuple(v) if isinstance(v, list) else None)
    try:
        r = requests.get("https://nominatim.openstreetmap.org/search", params={"q": place, "format": "json", "limit": 1,
                         "countrycodes": "jp"}, headers={"User-Agent": UA}, timeout=20).json()
        time.sleep(1.1)
        ll = (float(r[0]["lat"]), float(r[0]["lon"])) if r else None
    except Exception:
        return None
    cache[place] = {"ll": list(ll) if ll else None}
    json.dump(cache, open(path, "w"), ensure_ascii=False)
    return ll


def weather_at(ll, day, hhmm, hint="", tz="Asia/Tokyo"):
    """Hourly conditions at a place and time (Open-Meteo: archive for past days, forecast otherwise)."""
    h = int(hhmm[:2]) if hhmm else 13
    if not hhmm and hint and re.search(r"dinner|ramen|night|illumination|evening|after dark|lantern|bar|izakaya", hint, re.I):
        h = 19  # untimed evening plans
    r = None
    for attempt in range(4):  # Open-Meteo occasionally stalls; retry
        try:
            r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={
                "latitude": ll[0], "longitude": ll[1], "timezone": tz, "start_date": day, "end_date": day,
                "hourly": "temperature_2m,weather_code,precipitation,wind_speed_10m,is_day"}).json()["hourly"]
            break
        except Exception as e:
            print("weather retry:", e)
            time.sleep(10 * (attempt + 1))
    try:
        k = min(h, len(r["time"]) - 1)
        return {"temp": round(r["temperature_2m"][k]), "cond": WMO.get(r["weather_code"][k], "mixed weather"),
                "rain": r["precipitation"][k] or 0, "wind": round(r["wind_speed_10m"][k]), "day": bool(r["is_day"][k]),
                "time": f"~{h:02d}:00" if not hhmm else hhmm}
    except Exception as e:
        print("weather failed:", e)
        return None


LAST_NOTES = []


def note_moment(n, tz):
    """Turn distilled notes for one photo/video into a moment the writer and artist can use."""
    t = dt.datetime.fromisoformat(n["taken"].replace("Z", "+00:00")).astimezone(tz)
    named = [p["name"] for p in n.get("people") or [] if p.get("name") and p["name"] != "guest"]
    what = ("video: " if n.get("type") == "VIDEO" else "photo: ") + (n.get("summary") or "")
    if n.get("time_trusted") is False:
        what = "(shared photo, real time unknown) " + what
    if named:
        what += f" (with {', '.join(named)})"
    if n.get("speech"):
        what += f' | said on video: "{n["speech"][:400]}"'
    return {"time": t.strftime("%H:%M"), "what": what, "note": n.get("action") or "", "place": n.get("city") or "",
            "ll": tuple(n["ll"]) if n.get("ll") else None, "happened": True, "people": named, "photo_id": n.get("asset"),
            "distilled": n}


def photos(day, limit=24, tz=None, start=None, end=None):
    """The day's photos AND videos from Immich (all phones), distilled by Qwen 3.6 on yGPT into who/what/wearing notes."""
    global LAST_NOTES
    import distill
    tz = tz or JST
    start = start or dt.datetime.fromisoformat(day).replace(tzinfo=tz)
    end = end or start + dt.timedelta(days=1)
    try:
        notes = distill.describe_window(start, end, limit=limit)
    except Exception as e:
        print("distill failed:", e)
        notes = []
    LAST_NOTES = notes
    return [note_moment(n, tz) for n in notes if n.get("time_trusted") is not False]  # shared media: real time unknown


def food_log(day):
    """Dishes the Food Map identified that day (read-only)."""
    import sqlite3
    try:
        c = sqlite3.connect("file:" + os.path.expanduser("~/foodmap/data/food.db") + "?mode=ro", uri=True)
        rows = c.execute("select taken_at, name_en, restaurant, neighbourhood, lat, lon, rating from dishes "
                         "where substr(taken_at,1,10)=? and status='done' order by taken_at", (day,)).fetchall()
    except Exception as e:
        print("food log unavailable:", e)
        return []
    out = []
    for t, name, rest, hood, la, lo, rating in rows:
        where = rest or hood or ""
        out.append({"time": t[11:16], "what": f"ate {name}" + (f" at {where}" if where else "")
                    + (f" (rated {rating}/5)" if rating else ""), "note": "", "place": where,
                    "ll": (la, lo) if la else None, "happened": True})
    return out


def dish_of_day(day):
    """Best-rated (else first) dish from the Food Map, with its thumbnail path."""
    import sqlite3
    try:
        c = sqlite3.connect("file:" + os.path.expanduser("~/foodmap/data/food.db") + "?mode=ro", uri=True)
        r = c.execute("select name_en, restaurant, neighbourhood, rating, thumb from dishes where substr(taken_at,1,10)=? "
                      "and status='done' order by coalesce(rating,0) desc, taken_at limit 1", (day,)).fetchone()
    except Exception:
        return None
    if not r:
        return None
    return {"name": r[0], "where": r[1] or r[2] or "", "rating": r[3],
            "thumb": os.path.expanduser(f"~/foodmap/data/thumbs/{r[4]}") if r[4] else None}


def moments(info, pts, stops, names, pics=()):
    """Candidate moments with time + place, for the writer to choose from."""
    out = []
    for r in info["rows"]:
        if r["type"] == "hotel":
            continue
        ll = geocode(r["place"]) if r["place"] else None
        happened = any((e.get("row") or e.get("title") or "").find(r["title"]) >= 0 for e in info["events"])
        out.append({"time": r["time"], "what": r["title"], "note": r["note"], "place": r["place"], "ll": ll,
                    "happened": happened})
    for s, n in zip(sorted(stops, key=lambda s: -s["mins"])[:6], names + [""] * 6):
        t = dt.datetime.fromtimestamp(s["from"], JST).strftime("%H:%M")
        out.append({"time": t, "what": f"spent {s['mins']} min at {n or 'a spot'}", "note": "", "place": n,
                    "ll": s["ll"], "happened": True})
    out += list(pics)
    out.sort(key=lambda m: m["time"] or "99:99")  # untimed (e.g. dinner) last
    for k, m in enumerate(out):
        m["id"] = k
    return out


def outfit(day, temp, wet):
    band = "cold" if temp is None or temp < 11 else "cool" if temp < 19 else "mild"
    opts = WARDROBE[band]
    y, t = opts[int(day.replace("-", "")) % len(opts)]
    if wet:
        y, t = y + ", holding a clear umbrella", t + ", holding a clear umbrella"
    return y, t


PAGE_W, MARGIN, GUT = 1080, 28, 18
LAYOUTS = {  # rows of (row_height, columns); 3-5 panels; one picked per day
    3: [[(760, 1), (560, 2)], [(560, 2), (760, 1)], [(600, 1), (600, 1), (600, 1)]],
    4: [[(560, 2), (560, 2)], [(620, 1), (500, 2), (620, 1)], [(640, 1), (440, 3)]],
    5: [[(620, 1), (500, 2), (500, 2)], [(500, 2), (640, 1), (500, 2)], [(440, 3), (520, 2)]],
}


def plan_layout(day, n_moments):
    k = dt.date.fromisoformat(day).toordinal()
    n = max(3, min(5, n_moments, 3 + k % 3))  # rich days get 4-5 panels, quiet days 3
    opts = LAYOUTS[n]
    return n, opts[(k // 3) % len(opts)]


BODY_H = 1776  # every page is 1080 x ~2046 (the trip day 5 demo size the user liked)


def cells(layout):
    """Page rectangles (x, y, w, h) for each panel, row by row, scaled to a fixed page height."""
    raw = sum(h for h, _ in layout) + GUT * (len(layout) - 1)
    k = (BODY_H - GUT * (len(layout) - 1)) / (raw - GUT * (len(layout) - 1))
    layout = [(round(h * k), c) for h, c in layout]
    out, y = [], 0
    for h, cols in layout:
        w = (PAGE_W - 2 * MARGIN - GUT * (cols - 1)) // cols
        for c in range(cols):
            out.append((MARGIN + c * (w + GUT), y, w, h))
        y += h + GUT
    return out, y - GUT


TONE_GUIDE = """
Voice: a witty friend's travel zine, not a tourism brochure.
- Be specific: name the place, food or thing in the moment.
- Each caption needs a small twist: wordplay, a funny number, gentle self-deprecation, or a callback to an earlier panel.
- Bubbles are real banter between a married couple who tease each other affectionately.
- The last panel lands a punchline or calls back to the first.
- Only joke about what is in the facts: never invent missed trains, closed doors, lost items or other mishaps.
- Keep it family-friendly, as if parents will read it: no jokes about bodies, weight, looks or anything suggestive.
- Every bubble must make sense on its own as something a person would actually say.
- Don't start captions with clock times (the time is shown separately).
- Never use these words: magic, magical, glow, glowing, stunning, breathtaking, beautiful, journey, adventure, unforgettable, wonder, dream.
Examples of the tone, from an unrelated trip to Lisbon (never reuse their words):
  caption "Tram 28: thirty minutes queueing for eight minutes of rattling." / bubble "Romance smells like brake pads."
  caption "Pastel de nata count: four. Restraint count: zero." / bubble "One was technically yours."
"""
CLICHES = ("magic", "glow", "stunning", "breathtaking", "beautiful", "journey", "adventure", "unforgettable", "wonder", "dream")
BORROWED = ("lisbon", "tram 28", "nata", "brake pad", "restraint count", "technically yours", "technically mine")


def script_problems(s, n):
    """Why a story should be rewritten (empty list = good)."""
    probs = []
    panels = s.get("panels") or []
    if len(panels) < min(3, n):
        probs.append("too few panels")
    text = " ".join([s.get("title") or "", s.get("tagline") or ""] +
                    [f"{p.get('caption') or ''} {p.get('bubble') or ''}" for p in panels]).lower()
    probs += [f"cliche:{w}" for w in CLICHES if w in text]
    probs += [f"borrowed:{w}" for w in BORROWED if w in text]
    probs += [f"body:{w}" for w in ("thigh", "butt", "belly", "boob", "chest", "sexy", "hips", "weight", "fat ") if w in text]
    if len((s.get("title") or "").split()) > 6:
        probs.append("title too long")
    for p in panels:
        if len((p.get("caption") or "").split()) > 14 or len((p.get("bubble") or "").split()) > 8:
            probs.append("panel text too long")
            break
    return probs


CLAUDE_BIN = os.path.expanduser("~/.local/bin/claude")


def claude_story(prompt, n):
    """Write the story with Claude via the local Claude Code CLI (user's own plan). No tools, no file access.
    Returns (script or None, attempts)."""
    import subprocess
    tries = []
    sandbox = os.path.join(HERE, "cache", "claude-empty")
    os.makedirs(sandbox, exist_ok=True)
    for attempt in range(2):
        try:
            r = subprocess.run([CLAUDE_BIN, "-p", "--tools", "", "--no-session-persistence", "--output-format", "json",
                                "--system-prompt", "You are a comic script writer. Reply with JSON only."],
                               input=prompt, capture_output=True, text=True, timeout=300, cwd=sandbox)
            d = json.loads(r.stdout)
            if d.get("is_error"):
                tries.append("claude error: " + str(d.get("result"))[:80])
                continue
            txt = d["result"]
            cand = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
        except Exception as e:
            tries.append(f"claude failed: {str(e)[:80]}")
            continue
        probs = script_problems(cand, n)
        tries.append("claude: " + (", ".join(probs) or "ok"))
        if not probs:
            return cand, tries
    return None, tries


def write_script(info, dist, ms, day_no, n=3, intro=None):
    facts = {
        "date": dt.date.fromisoformat(info["date"]).strftime("%A %B %-d"), "trip_day": day_no,
        "moments": [dict({k: m[k] for k in ("id", "time", "what", "note", "place", "happened")}, **({"people": m["people"]} if m.get("people") else {})) for m in ms],
        "tonight_hotel": info.get("hotel"), "km_travelled": dist,
    }
    if info.get("callbacks"):
        facts["earlier_this_trip"] = info["callbacks"]  # similar moments from earlier days: great for running jokes
    intro = intro or "about one day of a married couple's Japan trip,\nYogesh and Partner"
    prompt = f"""You write a funny, warm {n}-panel comic {intro}. Facts (JSON): {json.dumps(facts, ensure_ascii=False)}

Choose exactly {n} memorable moments, in time order, by their "id" (if there are fewer good moments,
you may reuse one from a different angle or a quiet in-between moment like walking or waiting). Prefer ones with happened=true,
and especially "photo:"/"video:" moments - those are what they actually captured, so draw what they show.
When a moment includes "said on video", prefer a short real quote (lightly trimmed) for that panel's bubble.
Skip moments whose photo is just a document, receipt, ticket, screen, QR code or feet/shoes - use them only as story
details. Prefer places, sights, food and people, and the itinerary moments (e.g. landing, arriving at the hotel).
Gentle humour, no invented disasters. It is late autumn. Show the real transport (Shinkansen interior,
subway, bus), never cars. Do not describe clothing or weather (added separately).

Return JSON only:
{{"title": "<punchy comic title, max 6 words>",
  "panels": [{{"moment_id": <id>,
               "scene": "<illustrator brief: setting, landmark, action, expressions; the people listed for that moment (or Yogesh and Partner) in frame; max 40 words>",
               "caption": "<narration box, max 14 words>",
               "bubble": "<a short line one of them says, max 8 words, no name prefix, or empty>"}}, ... exactly {n} panels],
  "tagline": "<one-line summary of the day, max 12 words>"}}"""
    prompt = prompt.replace("\nReturn JSON only:", TONE_GUIDE + "\nReturn JSON only:")
    TRACE["llm_prompt"] = prompt
    s, tries = None, []
    TRACE["story_writer"] = "qwen"
    if not os.environ.get("COMIC_SCRIPT") and CFG.get("story_writer") == "claude":
        s, tries = claude_story(prompt, n)
        if s:
            TRACE["story_writer"] = "claude"
            TRACE["llm_reply"] = json.dumps(s, ensure_ascii=False)
    if os.environ.get("COMIC_SCRIPT"):  # a ready-made story (e.g. written by Claude for comparison)
        s = json.load(open(os.environ["COMIC_SCRIPT"]))
        TRACE["llm_reply"] = json.dumps(s, ensure_ascii=False)
        tries = ["external script"]
    for attempt in range(0 if s else 3):  # quietly retry if the story breaks the rules
        r = requests.post("http://127.0.0.1:11434/api/chat", timeout=600, json={
            "model": CFG["llm"], "stream": False, "format": "json", "think": False,
            "options": {"temperature": 0.8, "num_ctx": 8192},
            "messages": [{"role": "user", "content": prompt}]}).json()
        try:
            cand = json.loads(r["message"]["content"])
        except Exception:
            tries.append("invalid JSON")
            continue
        probs = script_problems(cand, n)
        tries.append(", ".join(probs) or "ok")
        if s is None or not probs:
            s, TRACE["llm_reply"] = cand, r["message"]["content"]
        if not probs:
            break
    TRACE["story_attempts"] = tries
    requests.post("http://127.0.0.1:11434/api/generate", json={"model": CFG["llm"], "keep_alive": 0}, timeout=60)
    s["panels"] = s["panels"][:n]
    assert len(s["panels"]) >= 3
    byid = {m["id"]: m for m in ms}
    s["panels"].sort(key=lambda p: p.get("moment_id") if isinstance(p.get("moment_id"), int) else 99)
    for p in s["panels"]:
        p["caption"] = re.sub(r"^\s*~?\d{1,2}:\d{2}\s*(AM|PM)?\s*[|:.\-–,]?\s*", "", p.get("caption") or "", flags=re.I)  # time is on the badge
        p["bubble"] = re.sub(r"^\s*(yogesh|partner)\s*:\s*", "", p.get("bubble") or "", flags=re.I).strip().strip('"')
        m = byid.get(p.get("moment_id"))
        txt = ((m or {}).get("what", "") + " " + (m or {}).get("note", "") + " " + p["scene"]).lower()
        if re.search(r"nozomi|hikari|kodama|shinkansen|bullet train", txt):
            p["scene"] = ("Inside a Japanese Shinkansen bullet train cabin, sitting side by side in reclining seats by a large window. "
                          + p["scene"])
        p["time"] = m["time"] if m else ""
        p["what"] = (m["what"] + " " + (m.get("note") or "")) if m else ""
        p["ll"] = m["ll"] if m else None
        if m and m.get("distilled"):
            p["distilled"] = m["distilled"]
    return s


def dress(script, day, fallback_ll, tz="Asia/Tokyo", notes=None):
    """Real weather per panel, and who looks like what: from the panel's own photo when there is one, else the day's
    cast sheet (what people were seen wearing), else the weather-matched wardrobe."""
    import distill
    notes = LAST_NOTES if notes is None else notes
    try:  # outfits: look at every photo already described that day, not only the ones offered to the writer
        seen = {n.get("asset") for n in notes}
        notes = list(notes) + [n for n in distill._cache().values()
                               if n.get("asset") not in seen and (n.get("taken") or "")[:10] in
                               {(dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat(), day}]
    except Exception:
        pass
    temps = []
    for p in script["panels"]:
        w = (weather_at(p.get("ll") or fallback_ll, day, p.get("time"), p.get("what", "") + " " + p.get("caption", ""), tz)
             if (p.get("ll") or fallback_ll) else None)
        p["weather"] = w
        if w:
            temps.append(w["temp"])
    for p in script["panels"]:
        w = p["weather"]
        wet = bool(w and w["rain"] >= 0.3)
        sky = ""
        if w:
            sky = (f"Weather: {w['cond']}, {w['temp']}°C" + (", visible rain falling, wet streets" if wet else "")
                   + (", windy" if w["wind"] >= 25 else "") + ("" if w["day"] else ", night time, lights glowing"))
        n = p.get("distilled")
        named_in_photo = [x for x in (n or {}).get("people") or [] if x.get("name") and x["name"] != "guest"]
        photo_setting = (f"Setting: {n.get('setting', '')}. " if n else "")
        if n and named_in_photo:
            # who is in the real photo, left to right, wearing what they actually wore
            ppl = [x for x in n["people"] if x.get("name") and x["name"] != "guest"]
            guests = len(n["people"]) - len(ppl)
            # whoever took the photo isn't in it, but the story may still put them in the scene: draw them as seen
            # closest in time that day (never as a stranger with no description)
            have = {x["name"] for x in ppl}
            want = [nm for nm in ("Yogesh", "Partner") if nm not in have and re.search(rf"\b{nm}\b", p.get("scene", ""))]
            if want:
                at = None
                try:
                    if re.match(r"\d{2}:\d{2}$", p.get("time") or ""):
                        at = dt.datetime.fromisoformat(f"{day}T{p['time']}").replace(tzinfo=ZoneInfo(tz))
                except Exception:
                    pass
                sheet = distill.cast_sheet(notes or [], at=at)
                for nm in want:
                    obs = sheet.get(nm)
                    if not obs:
                        yo, to = outfit(day, w["temp"] if w else None, wet)
                        obs = {"outfit": yo if nm == "Yogesh" else to,
                               "glasses": nm == "Yogesh" and dt.date.fromisoformat(day).toordinal() % 2 == 0}
                    ppl.append(dict(obs, name=nm))
            lines = [distill.person_line(x["name"], x) for x in ppl]
            names = [x["name"] for x in ppl]
            pr = distill.people()
            p["cast"] = {"count": len(ppl) or None, "people": lines, "names": names,
                         "expect": [{"name": x["name"], "outfit": x.get("outfit"),
                                     "glasses": False if "never glasses" in (pr.get(x["name"], {}).get("rule") or "")
                                     else bool(x.get("glasses"))} for x in ppl],
                         "avoid": [f"{nm} drawn with glasses" for nm, v in distill.people().items()
                                   if "never glasses" in (v.get("rule") or "") and nm in names]}
            setting = f"Setting: {n.get('setting', '')}. Action: {n.get('action', '')}."
            p["prompt_extra"] = f"{sky}. {setting} " + " ".join(f"{l}." for l in lines)
            p["frame_note"] = (f"Exactly {len(ppl)} main people, left to right: {', '.join(names)}"
                               + (f", plus {guests} background guests" if guests else "") + "; nobody else in the foreground."
                               if ppl else "")
            p["outfits"] = {x["name"]: x.get("outfit") for x in ppl}
            continue
        # no photo for this moment: Yogesh and Partner as seen closest in time, else dressed for the weather
        at = None
        try:
            hh = p.get("time") or ""
            if re.match(r"\d{2}:\d{2}$", hh):
                at = dt.datetime.fromisoformat(f"{day}T{hh}").replace(tzinfo=ZoneInfo(tz))
        except Exception:
            at = None
        sheet = distill.cast_sheet(notes or [], at=at)
        y_obs, t_obs = sheet.get("Yogesh"), sheet.get("Partner")
        if not (y_obs and t_obs):
            yo, to = outfit(day, min(temps) if temps else (w["temp"] if w else None), wet)
            glasses = dt.date.fromisoformat(day).toordinal() % 2 == 0
            y_obs = y_obs or {"outfit": yo, "glasses": glasses}
            t_obs = t_obs or {"outfit": to, "glasses": False}
        lines = [distill.person_line("Yogesh", y_obs), distill.person_line("Partner", t_obs)]
        p["frame_note"] = "Exactly 2 main people: Yogesh and Partner, as described."
        p["cast"] = {"count": 2, "people": lines, "avoid": [], "names": ["Yogesh", "Partner"],
                     "expect": [{"name": "Yogesh", "outfit": y_obs.get("outfit"), "glasses": bool(y_obs.get("glasses"))},
                                {"name": "Partner", "outfit": t_obs.get("outfit"), "glasses": bool(t_obs.get("glasses"))}]}
        p["prompt_extra"] = f"{sky}. {photo_setting}" + " ".join(f"{l}." for l in lines)
        p["outfits"] = {"Yogesh": y_obs.get("outfit"), "Partner": t_obs.get("outfit")}


# ------------------------------------------------------------------ draw
def free_gpu():
    """Unload any Ollama models (e.g. Gemma kept warm by the Food Map) so the image model fits in VRAM."""
    try:
        for m in requests.get("http://127.0.0.1:11434/api/ps", timeout=10).json().get("models", []):
            requests.post("http://127.0.0.1:11434/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=60)
        for _ in range(30):
            if not requests.get("http://127.0.0.1:11434/api/ps", timeout=10).json().get("models"):
                break
            time.sleep(2)
    except Exception as e:
        print("free_gpu:", e)


def gen_size(w, h, long_side=1024):
    f = long_side / max(w, h)
    return int(round(w * f / 16) * 16), int(round(h * f / 16) * 16)


def _panel_prompt(p):
    return (f"{STYLE}. {p['scene']}. {p['prompt_extra']} {p.get('frame_note') or 'Both Yogesh and Partner clearly in frame.'} "
            f"{p.get('text_rule', NO_TEXT)}")


def _draw_flux2(idx, script, seed, rects):
    """FLUX.2 [dev] 32B (4-bit): encode all prompts with the text encoder alone, free it, then load the drawing
    model alone - so both halves fit the 24 GB GPU and 32 GB of RAM. ~1.5 min per panel."""
    import gc, torch
    from diffusers import Flux2Pipeline
    repo = "diffusers/FLUX.2-dev-bnb-4bit"
    prompts = {}
    for i in idx:
        p = script["panels"][i]
        ir = panel_layout(p, rects[i])["img"]
        gw, gh = gen_size(ir[2], ir[3])
        shot = "wide establishing shot" if gw > gh * 1.4 else "close-up" if gh > gw * 1.2 else "medium shot"
        prompts[i] = (f"{shot}. " + _panel_prompt(p), gw, gh)
        TRACE.setdefault("image_prompts", []).append({"panel": i + 1, "seed": seed + i, "model": "flux2", "prompt": prompts[i][0]})
    te = Flux2Pipeline.from_pretrained(repo, transformer=None, torch_dtype=torch.bfloat16)
    te.text_encoder.to("cuda")
    embeds = {}
    with torch.no_grad():
        for i, (pr, _, _) in prompts.items():
            e = te.encode_prompt(prompt=pr, device="cuda")
            embeds[i] = (e[0] if isinstance(e, tuple) else e).to("cpu")
    del te; gc.collect(); torch.cuda.empty_cache()
    pipe = Flux2Pipeline.from_pretrained(repo, text_encoder=None, tokenizer=None, torch_dtype=torch.bfloat16)
    try:
        pipe.to("cuda")
    except Exception:
        torch.cuda.empty_cache()
        pipe.enable_model_cpu_offload()
    out = {}
    for i, (pr, gw, gh) in prompts.items():
        g = torch.Generator("cuda").manual_seed(seed + i)
        out[i] = pipe(prompt_embeds=embeds[i].to("cuda"), width=gw, height=gh, num_inference_steps=28,
                      guidance_scale=4.0, generator=g).images[0]
    del pipe; gc.collect(); torch.cuda.empty_cache()
    return out


def _draw(idx, script, seed, rects):
    """Draw the panels listed in idx with the configured picture model (FLUX.2 or Z-Image); returns {i: image}."""
    free_gpu()
    if CFG.get("image_model") == "flux2":
        try:
            TRACE["draw_model"] = "flux2"
            return _draw_flux2(list(idx), script, seed, rects)
        except Exception as e:
            print("FLUX.2 failed, falling back to Z-Image:", e)
            TRACE["draw_model"] = f"zimage (flux2 failed: {str(e)[:80]})"
            import torch, gc
            gc.collect(); torch.cuda.empty_cache()
    else:
        TRACE["draw_model"] = "zimage"
    import torch
    from diffusers import ZImagePipeline
    pipe = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16)
    lora = CFG.get("lora") or {}
    if lora.get("enabled") and os.path.exists(lora.get("path", "")):
        try:  # learned likeness of Yogesh and Partner
            pipe.load_lora_weights(lora["path"], adapter_name="couple")
            pipe.set_adapters(["couple"], adapter_weights=[float(lora.get("scale", 0.8))])
            TRACE["lora"] = {"path": lora["path"], "scale": lora.get("scale", 0.8)}
        except Exception as e:
            print("LoRA not loaded:", e)
    try:  # fits fully on the 24 GB GPU: ~3-5x faster and keeps ~20 GB out of system RAM
        pipe.to("cuda")
        on_gpu = True
    except torch.cuda.OutOfMemoryError:
        torch.cuda.empty_cache()
        pipe.enable_model_cpu_offload()
        on_gpu = False
    TRACE["draw_mode"] = "gpu" if on_gpu else "cpu-offload"
    out = {}
    for i in idx:
        p = script["panels"][i]
        prompt = _panel_prompt(p)
        TRACE.setdefault("image_prompts", []).append({"panel": i + 1, "seed": seed + i, "prompt": prompt})
        ir = panel_layout(p, rects[i])["img"]
        gw, gh = gen_size(ir[2], ir[3])
        shot = "wide establishing shot" if gw > gh * 1.4 else "close-up" if gh > gw * 1.2 else "medium shot"
        g = torch.Generator("cuda").manual_seed(seed + i)
        try:
            out[i] = pipe(prompt=f"{shot}. " + prompt, height=gh, width=gw, num_inference_steps=9, guidance_scale=0.0,
                          generator=g).images[0]
        except torch.cuda.OutOfMemoryError:  # e.g. something else grabbed VRAM: fall back for the rest
            torch.cuda.empty_cache()
            pipe.to("cpu")
            pipe.enable_model_cpu_offload()
            g = torch.Generator("cuda").manual_seed(seed + i)
            out[i] = pipe(prompt=f"{shot}. " + prompt, height=gh, width=gw, num_inference_steps=9, guidance_scale=0.0,
                          generator=g).images[0]
    del pipe
    torch.cuda.empty_cache()
    return out


def draw_panels(script, seed, rects, rounds=2):
    """Draw every panel, have Qwen check each against its brief, redraw the failures (up to `rounds` times),
    and keep the attempt with the fewest problems."""
    import distill
    cands = {i: [] for i in range(len(script["panels"]))}
    todo = list(cands)
    for r in range(rounds + 1):
        new = _draw(todo, script, seed + 1000 * r, rects)
        for i, im in new.items():
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=85)
            cast = script["panels"][i].get("cast") or {}
            if script["panels"][i].get("allowed_text"):
                cast = dict(cast, allowed_text=script["panels"][i]["allowed_text"])
            v = distill.qa(buf.getvalue(), cast)
            try:  # likeness: do the drawn faces resemble the right people? (Immich face embeddings)
                import embed
                lk = embed.likeness(buf.getvalue(), cast.get("names") or [])
                v["likeness"] = lk.get("score")
                if lk.get("confused"):
                    v.setdefault("problems", []).extend(lk["confused"])
                    v["ok"] = False
            except Exception as e:
                v["likeness_error"] = str(e)[:100]
            cost = len(v.get("problems") or []) + (0 if v.get("ok") else 1) - (v.get("likeness") or 0)
            cands[i].append((cost, im, v))
        distill.unload()
        TRACE.setdefault("qa", []).append({"round": r + 1, "results": {i + 1: cands[i][-1][2] for i in new}})
        todo = [i for i in new if not cands[i][-1][2].get("ok")]
        print(f"check round {r + 1}: {len(todo)} panel(s) to redraw", [cands[i][-1][2].get("problems") for i in todo])
        if not todo:
            break
    return [min(cands[i], key=lambda c: c[0])[1] for i in range(len(script["panels"]))]


def wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= width:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def panel_layout(p, rect):
    """Split a panel into: top strip (bubble + weather badge), picture, bottom strip (caption).
    Text never overlaps the picture, so faces are never covered."""
    from PIL import Image, ImageDraw, ImageFont
    x, y, w, h = rect
    small = w < 420
    d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    fcap = ImageFont.truetype(FONT_R, 19 if small else 23)
    fbub = ImageFont.truetype(FONT_B, 18 if small else 23)
    cap_lines = wrap(d, p.get("caption") or "", fcap, w - 28)[:3]
    cap_lh = 24 if small else 29
    cap_h = cap_lh * max(1, len(cap_lines)) + 18
    bub = p.get("bubble") or ""
    has_badge = bool(p.get("weather"))
    badge_w = 0
    if has_badge:
        badge_w = 150 if small else 190
    bub_lines = wrap(d, bub, fbub, w - badge_w - 60)[:3] if bub else []
    bub_lh = 23 if small else 29
    top_h = (bub_lh * len(bub_lines) + 34) if bub_lines else 0
    if has_badge:
        top_h = max(top_h, 50)
    return {"top": (x, y, w, top_h), "img": (x, y + top_h, w, h - top_h - cap_h), "cap": (x, y + h - cap_h, w, cap_h),
            "cap_lines": cap_lines, "cap_font": fcap, "cap_lh": cap_lh, "bub_lines": bub_lines, "bub_font": fbub,
            "bub_lh": bub_lh, "small": small, "badge_w": badge_w}


EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"


def weather_emoji(w):
    c = (w or {}).get("cond", "")
    night = w and not w.get("day", True)
    if "thunder" in c:
        return "⛈️"
    if "snow" in c:
        return "❄️"
    if "rain" in c or "shower" in c:
        return "🌧️"
    if "drizzle" in c:
        return "🌦️"
    if "fog" in c:
        return "🌫️"
    if "overcast" in c:
        return "☁️"
    if "partly" in c:
        return "⛅"
    if "mostly clear" in c:
        return "🌙" if night else "🌤️"
    return "🌙" if night else "☀️"


def emoji_img(ch, px):
    """Render a colour emoji (Noto Color Emoji only draws at 109 px) and scale it to px."""
    from PIL import Image, ImageDraw, ImageFont
    f = ImageFont.truetype(EMOJI_FONT, 109)
    im = Image.new("RGBA", (136, 128), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((0, 0), ch, font=f, embedded_color=True)
    bbox = im.getbbox() or (0, 0, 136, 128)
    im = im.crop(bbox)
    return im.resize((round(im.width * px / im.height), px))


def compose(script, imgs, info, day_no, dist, out_path, rects, body_h):
    from PIL import Image, ImageDraw, ImageFont
    fb = lambda z: ImageFont.truetype(FONT_B, z)
    fr = lambda z: ImageFont.truetype(FONT_R, z)
    top, foot_h = 150, 120
    page = Image.new("RGB", (PAGE_W, top + body_h + foot_h), "#fdf6e3")
    d = ImageDraw.Draw(page)
    date = dt.date.fromisoformat(info["date"]).strftime("%a %b %-d")
    d.text((MARGIN, 24), script.get("header") or f"DAY {day_no} · {date.upper()}", font=fb(28), fill="#c0392b")
    ts = 56
    while ts > 30 and d.textlength(script["title"], font=fb(ts)) > PAGE_W - 2 * MARGIN:
        ts -= 2
    d.text((MARGIN, 62), script["title"], font=fb(ts), fill="#1b1b1b")
    for p, img, rect in zip(script["panels"], imgs, rects):
        L = panel_layout(p, rect)
        x, y, w, h = rect
        y += top
        ix, iy, iw, ih = L["img"]
        iy += top
        # panel frame + strips
        d.rectangle([x, y, x + w, y + h], fill="#fffdf6")
        page.paste(img.resize((iw, ih)), (ix, iy))
        d.rectangle([x - 3, y - 3, x + w + 3, y + h + 3], outline="#1b1b1b", width=6)
        d.line([(x, iy - 1), (x + w, iy - 1)], fill="#1b1b1b", width=3)
        d.line([(x, iy + ih), (x + w, iy + ih)], fill="#1b1b1b", width=3)
        # caption strip (below the picture)
        cx, cy, cw, ch = L["cap"]
        cy += top
        d.rectangle([cx + 2, cy + 2, cx + cw - 2, cy + ch - 2], fill="#ffe08a")
        for k, line in enumerate(L["cap_lines"]):
            d.text((cx + 14, cy + 9 + k * L["cap_lh"]), line, font=L["cap_font"], fill="#1b1b1b")
        # weather badge (top strip, left)
        wth = p.get("weather")
        if wth:
            small = L["small"]
            f = fb(16 if small else 20)
            ep = 20 if small else 24
            left = f"{p.get('time') or wth['time']}  "
            right = f" {wth['temp']}°C"
            em = emoji_img(weather_emoji(wth), ep)
            bw = d.textlength(left, font=f) + em.width + d.textlength(right, font=f) + 22
            by0 = y + 9
            d.rounded_rectangle([x + 10, by0, x + 10 + bw, by0 + 32], 15, fill="#1b1b1b")
            tx = x + 21
            d.text((tx, by0 + 6), left, font=f, fill="white")
            tx += d.textlength(left, font=f)
            page.paste(em, (int(tx), by0 + 16 - ep // 2), em)
            tx += em.width
            d.text((tx, by0 + 6), right, font=f, fill="white")
        # speech bubble (top strip, right), tail pointing down into the picture
        if L["bub_lines"]:
            f, lh = L["bub_font"], L["bub_lh"]
            tw_ = max(d.textlength(l, font=f) for l in L["bub_lines"]) + 32
            bh = lh * len(L["bub_lines"]) + 18
            bx = x + w - tw_ - 12
            by = y + 8
            d.rounded_rectangle([bx, by, bx + tw_, by + bh], 18, fill="white", outline="#1b1b1b", width=3)
            tail_x = bx + tw_ * 0.35
            d.polygon([(tail_x, by + bh - 2), (tail_x - 10, iy + 16), (tail_x + 18, by + bh - 2)], fill="white", outline="#1b1b1b")
            d.line([(tail_x + 3, by + bh - 2), (tail_x + 15, by + bh - 2)], fill="white", width=5)
            for k, line in enumerate(L["bub_lines"]):
                d.text((bx + 16, by + 9 + k * lh), line, font=f, fill="#1b1b1b")
    y = top + body_h + 24
    foot = script.get("tagline") or ""
    dish = script.get("dish")
    text_w = PAGE_W - 2 * MARGIN
    if dish:  # Dish of the day: their own photo, bottom-right
        text_w -= 420
        bx = PAGE_W - MARGIN - 400
        try:
            th = Image.open(dish["thumb"]).convert("RGB")
            side = min(th.size)
            th = th.crop(((th.width - side) // 2, (th.height - side) // 2, (th.width + side) // 2, (th.height + side) // 2)).resize((92, 92))
            mask = Image.new("L", (92, 92), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, 92, 92], fill=255)
            page.paste(th, (bx, y - 6), mask)
            d.ellipse([bx - 2, y - 8, bx + 94, y + 88], outline="#c0392b", width=4)
        except Exception:
            pass
        d.text((bx + 108, y - 4), "DISH OF THE DAY", font=fb(18), fill="#c0392b")
        stars = ("★" * dish["rating"] + "☆" * (5 - dish["rating"])) if dish.get("rating") else ""
        for k, l in enumerate(wrap(d, f"{dish['name']}" + (f" · {dish['where'].split(' / ')[0]}" if dish["where"] else ""), fb(22), 290)[:2]):
            d.text((bx + 108, y + 22 + 27 * k), l, font=fb(22), fill="#1b1b1b")
        if stars:
            d.text((bx + 108, y + 76), stars, font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20), fill="#e0a800")
    for k, l in enumerate(wrap(d, foot, fb(28), text_w)[:2]):
        d.text((MARGIN, y + 34 * k), l, font=fb(28), fill="#1b1b1b")
    meta = " · ".join(x for x in [f"{dist} km travelled" if dist else "",
                                   f"tonight: {info['hotel']}" if info.get("hotel") else ""] if x)
    for k, l in enumerate(wrap(d, meta, fr(22), text_w)[:1]):
        d.text((MARGIN, y + 72), l, font=fr(22), fill="#7a6f5a")
    page.save(out_path, optimize=True)
    return out_path


def ntfy_put(path, title, message="", at=None, click=None, tags=None):
    """Upload a file to ntfy with a UTF-8 title (emoji-safe: sent as URL parameters, not HTTP headers)."""
    import urllib.parse as _u
    q = {"title": title, "message": message, "filename": os.path.basename(path)}
    if at:
        q["at"] = at
    if click:
        q["click"] = click
    if tags:
        q["tags"] = tags
    with open(path, "rb") as f:
        r = requests.put(f"{CFG['ntfy_url']}/{CFG['ntfy_topic']}?" + _u.urlencode(q), data=f, timeout=120)
    r.raise_for_status()
    return r


def deliver_at():
    """Unix time of the next 07:00 JST (comics are drawn at 03:00 but delivered at 07:00 so they don't wake anyone)."""
    now = dt.datetime.now(JST)
    t = now.replace(hour=7, minute=0, second=0, microsecond=0)
    if t <= now + dt.timedelta(minutes=5):
        return None  # it's already past 07:00 - send now
    return str(int(t.timestamp()))


def send(path, script, day_no):
    ntfy_put(path, f"📖 Day {day_no}: {script['title']}", script.get("tagline", "Today's comic"), at=deliver_at(), tags="book",
             click="https://ygpt.example.ts.net:8446/comics")

def make(day, do_send=True, demo=False, inputs_only=False):
    global STYLE
    STYLE = STYLES.get(CFG.get("trip_style", "anime"), STYLES["comic"])
    start = dt.date.fromisoformat(CFG["trip_start"])
    day_no = (dt.date.fromisoformat(day) - start).days + 1
    info = day_info(day)
    if demo:  # pretend the timed items all happened (no real trip data yet)
        info["events"] = [{"ts": f"{day}T{r['time']}", "event": "auto_done", "row": r["title"]}
                          for r in info["rows"] if r["time"] and r["type"] in ("event", "closes")]
        pts = []
    else:
        pts = trail(day)
    dist, stops = stats(pts)
    names = [place_name(st["ll"]) for st in sorted(stops, key=lambda st: -st["mins"])[:6]]
    pics = [] if demo else photos(day) + food_log(day)
    ms = moments(info, pts, stops, names, pics)
    print(f"Day {day_no}: {len(info['rows'])} rows, {len(info['events'])} events, {len(pts)} points, {dist} km, {len(ms)} moments")
    TRACE.update({"day": day, "made_at": dt.datetime.now(JST).isoformat(timespec="seconds"), "demo": demo,
                  "sources": {
                      "trip_copilot_sheet_rows": info["rows"], "trip_copilot_log_events": info["events"],
                      "tonight_hotel": info.get("hotel"),
                      "dawarich_points": {"count": len(pts), "first": pts[0][0] if pts else None,
                                          "last": pts[-1][0] if pts else None, "km_travelled": dist},
                      "dawarich_stops": [{"from": dt.datetime.fromtimestamp(st["from"], JST).strftime("%H:%M"),
                                          "minutes": st["mins"], "ll": st["ll"], "place_name_osm": n}
                                         for st, n in zip(sorted(stops, key=lambda st: -st["mins"])[:6], names)]},
                  "immich_photos_described": pics,
                  "moments_offered_to_writer": [{k: m[k] for k in ("id", "time", "what", "place", "ll", "happened")} for m in ms]})
    try:  # "earlier this trip" callbacks, found by meaning (CLIP text embeddings)
        import embed
        cb = embed.callbacks(day, ms)
    except Exception as e:
        print("callbacks unavailable:", e)
        cb = []
    TRACE["callbacks"] = cb
    info["callbacks"] = cb
    n, layout = plan_layout(day, len(ms))
    rects, body_h = cells(layout)
    TRACE["layout"] = {"panels": n, "rows": layout}
    script = write_script(info, dist, ms, day_no, n)
    if CFG.get("story_writer") == "claude" and TRACE.get("story_writer") != "claude" and not demo:
        try:
            requests.post(CFG["ntfy_url"], timeout=20, json={"topic": CFG["ntfy_topic"], "priority": 2,
                          "title": "ℹ️ Today's comic was written by Qwen",
                          "message": "Claude wasn't available (" + "; ".join(TRACE.get("story_attempts", []))[:150]
                                     + "). If this repeats, the Claude login on yGPT may need renewing."})
        except Exception:
            pass
    rects = rects[:len(script["panels"])]
    hotel_ll = next((geocode(r["place"]) for r in info["rows"] if r["type"] == "hotel" and r["place"]), None)
    fallback = (pts[-1][1] if pts else None) or hotel_ll or next((m["ll"] for m in ms if m["ll"]), None)
    dress(script, day, fallback)
    script["dish"] = None if demo else dish_of_day(day)
    TRACE["distilled_notes"] = LAST_NOTES
    TRACE["weather_and_outfits_per_panel"] = [{"panel": i + 1, "time": p.get("time"), "place_ll": p.get("ll") or fallback,
                                               "open_meteo": p.get("weather"), "outfits": p.get("outfits"),
                                               "cast": (p.get("cast") or {}).get("people")} for i, p in enumerate(script["panels"])]
    if inputs_only:
        path = os.path.join(OUT, f"{day}{'-demo' if demo else ''}.inputs.json")
        json.dump(TRACE, open(path, "w"), ensure_ascii=False, indent=1, default=str)
        print("inputs saved", path)
        return path
    print(json.dumps({k: v for k, v in script.items()}, ensure_ascii=False, indent=1, default=str))
    t0 = time.time()
    imgs = draw_panels(script, seed=int(day.replace("-", "")), rects=rects)
    print(f"drew {len(imgs)} panels in {time.time() - t0:.0f}s")
    os.makedirs(OUT, exist_ok=True)
    path = compose(script, imgs, info, day_no, dist, os.path.join(OUT, f"{day}{'-demo' if demo else ''}.png"),
                   rects, body_h)
    json.dump(script, open(path[:-4] + ".json", "w"), ensure_ascii=False, indent=1, default=str)
    json.dump(TRACE, open(path[:-4] + ".inputs.json", "w"), ensure_ascii=False, indent=1, default=str)
    os.system(f"{sys.executable} {os.path.join(HERE, 'inputs_page.py')} {path[:-4]}.inputs.json >/dev/null")
    if not demo:
        try:
            import embed
            embed.remember(day, ms)
        except Exception as e:
            print("trip memory not saved:", e)
    if do_send:
        send(path, script, day_no)
    print("saved", path)
    return path


def make_event(start, end, tz_name, header, out_name, do_send=False, intro=None, extra_facts=""):
    """A one-off comic for any time window (e.g. a weekend at home): photos + videos only, no trip sheet."""
    tz = ZoneInfo(tz_name)
    start, end = dt.datetime.fromisoformat(start).replace(tzinfo=tz), dt.datetime.fromisoformat(end).replace(tzinfo=tz)
    pics = photos(start.date().isoformat(), limit=24, tz=tz, start=start, end=end)
    ms = sorted(pics, key=lambda m: (dt.datetime.fromisoformat(m["distilled"]["taken"].replace("Z", "+00:00"))))
    for k, m in enumerate(ms):
        m["id"] = k
        day = dt.datetime.fromisoformat(m["distilled"]["taken"].replace("Z", "+00:00")).astimezone(tz)
        m["time"] = day.strftime("%a %H:%M")
        m["_date"] = day.date().isoformat()
    print(f"event: {len(ms)} moments")
    TRACE.update({"event": [start.isoformat(), end.isoformat()], "made_at": dt.datetime.now(tz).isoformat(timespec="seconds"),
                  "distilled_notes": LAST_NOTES,
                  "moments_offered_to_writer": [{k: m[k] for k in ("id", "time", "what", "place", "people")} for m in ms]})
    n = max(3, min(6, len(ms)))
    layout = {3: [(760, 1), (560, 2)], 4: [(560, 2), (560, 2)], 5: [(560, 2), (500, 2), (600, 1)],
              6: [(580, 2), (580, 2), (580, 2)]}[n]
    rects, body_h = cells(layout)
    info = {"date": start.date().isoformat(), "hotel": None}
    script = write_script(info, 0, ms, 0, n, intro=intro or "about this stretch of time with friends and family"
                          + (f". Extra facts from the user: {extra_facts}" if extra_facts else ""))
    rects = rects[:len(script["panels"])]
    script["header"] = header
    byid = {m["id"]: m for m in ms}
    for p in script["panels"]:
        m = byid.get(p.get("moment_id"))
        if m:
            p["time"], p["_date"] = m["time"], m["_date"]
    # weather per panel in the event's time zone
    for p in script["panels"]:
        p["_hhmm"] = (p.get("time") or "")[-5:]
    fallback = next((m["ll"] for m in ms if m.get("ll")), None)
    for p in script["panels"]:
        d_ = p.get("_date") or start.date().isoformat()
        shown = p.get("time") or ""
        p["time"] = p["_hhmm"] if re.match(r"\d{2}:\d{2}$", p.get("_hhmm") or "") else ""
        dress({"panels": [p]}, d_, p.get("ll") or fallback, tz=tz_name, notes=LAST_NOTES)
        p["time"] = shown
        if p.get("weather"):
            p["weather"]["time"] = p["time"]
    script["dish"] = None
    imgs = draw_panels(script, seed=int(start.strftime("%Y%m%d")), rects=rects)
    os.makedirs(os.path.join(HERE, "adhoc"), exist_ok=True)
    path = compose(script, imgs, info, 0, 0, os.path.join(HERE, "adhoc", out_name), rects, body_h)
    json.dump(script, open(path[:-4] + ".json", "w"), ensure_ascii=False, indent=1, default=str)
    json.dump(TRACE, open(path[:-4] + ".inputs.json", "w"), ensure_ascii=False, indent=1, default=str)
    if do_send:
        ntfy_put(path, f"📖 {script['title']}", script.get("tagline", ""))
    print("saved", path)
    return path


def wrapped(send_it=True):
    """Trip-end summary page (same 1080x2046 size), drawn the day after the trip and added to the book."""
    global STYLE
    STYLE = STYLES.get(CFG.get("trip_style", "anime"), STYLES["comic"])
    import sqlite3, collections
    from PIL import Image, ImageDraw, ImageFont
    fb = lambda z: ImageFont.truetype(FONT_B, z)
    fr = lambda z: ImageFont.truetype(FONT_R, z)
    start, end = CFG["trip_start"], CFG["trip_end"]
    comics = sorted(f for f in os.listdir(OUT) if re.match(r"\d{4}-\d\d-\d\d\.png$", f))
    km = 0.0
    for f in comics:
        try:
            km += json.load(open(os.path.join(OUT, f[:-4] + ".inputs.json")))["sources"]["dawarich_points"]["km_travelled"]
        except Exception:
            pass
    dishes = []
    try:
        c = sqlite3.connect("file:" + os.path.expanduser("~/foodmap/data/food.db") + "?mode=ro", uri=True)
        dishes = c.execute("select name_en, restaurant, city, rating, thumb, category from dishes where status='done' "
                           "and substr(taken_at,1,10) between ? and ? order by coalesce(rating,0) desc, taken_at",
                           (start, end)).fetchall()
    except Exception:
        pass
    cities, n_photos, per_day = collections.Counter(), 0, collections.Counter()
    try:
        for key in (CFG.get("immich_keys") or {"yogesh": CFG["immich_key"]}).values():
            page = 1
            while page:
                r = requests.post(f"{CFG['immich_url']}/api/search/metadata", headers={"x-api-key": key}, timeout=30, json={
                    "takenAfter": f"{start}T00:00:00+09:00", "takenBefore": f"{end}T23:59:59+09:00", "withExif": True,
                    "size": 500, "page": page}).json()["assets"]
                for a in r["items"]:
                    n_photos += 1
                    city = (a.get("exifInfo") or {}).get("city")
                    if city:
                        cities[city] += 1
                    per_day[dt.datetime.fromisoformat(a["fileCreatedAt"].replace("Z", "+00:00")).astimezone(JST).date().isoformat()] += 1
                page = int(r["nextPage"]) if r.get("nextPage") else None
    except Exception as e:
        print("immich stats:", e)
    for d_ in dishes:
        if d_[2]:
            cities[d_[2]] += 0
    cats = collections.Counter(x[5] for x in dishes if x[5])
    # illustration
    free_gpu()
    import torch
    from diffusers import ZImagePipeline
    pipe = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16)
    pipe.enable_model_cpu_offload()
    art = pipe(prompt=f"{STYLE}. wide establishing shot. Yogesh and Partner waving goodbye at Narita airport, a dreamy collage "
                      "behind them of Tokyo Tower, Senso-ji lantern, Kyoto torii gates, Osaka castle, Nara deer and Mount Fuji, "
                      f"autumn leaves. Yogesh is {CFG['yogesh_look']}, wearing a navy knit sweater and dark rectangular glasses. "
                      f"Partner is {CFG['tanvi_look']}, wearing a black puffer jacket. {NO_TEXT}",
               width=1024, height=560, num_inference_steps=9, guidance_scale=0.0,
               generator=torch.Generator("cuda").manual_seed(20261207)).images[0]
    del pipe
    torch.cuda.empty_cache()
    W, M = PAGE_W, MARGIN
    pg = Image.new("RGB", (W, 2046), "#fdf6e3")
    d = ImageDraw.Draw(pg)
    d.text((M, 24), "JAPAN · NOV 24 – DEC 6, 2026", font=fb(28), fill="#c0392b")
    d.text((M, 62), "Our Trip, Wrapped", font=fb(56), fill="#1b1b1b")
    pg.paste(art, ((W - 1024) // 2, 150))
    d.rectangle([(W - 1024) // 2 - 3, 147, (W + 1024) // 2 + 3, 713], outline="#1b1b1b", width=6)
    best_day = per_day.most_common(1)[0] if per_day else None
    tiles = [(f"{len(comics)}", "comic days"), (f"{km:.0f} km", "travelled"), (f"{n_photos}", "photos taken"),
             (f"{len(dishes)}", "dishes logged"),
             (cities.most_common(1)[0][0] if cities else "—", "most-photographed city"),
             (dt.date.fromisoformat(best_day[0]).strftime("%b %-d") if best_day else "—",
              f"busiest camera day ({best_day[1]} photos)" if best_day else "busiest camera day")]
    tw, th = (W - 2 * M - 2 * 18) // 3, 170
    for i, (big, small) in enumerate(tiles):
        x, y = M + (i % 3) * (tw + 18), 740 + (i // 3) * (th + 18)
        d.rounded_rectangle([x, y, x + tw, y + th], 18, fill="#ffe08a", outline="#1b1b1b", width=3)
        f = fb(54)
        while d.textlength(big, font=f) > tw - 30 and f.size > 24:
            f = fb(f.size - 4)
        d.text((x + 18, y + 22), big, font=f, fill="#1b1b1b")
        for k, l in enumerate(wrap(d, small, fr(22), tw - 36)[:2]):
            d.text((x + 18, y + 100 + 26 * k), l, font=fr(22), fill="#1b1b1b")
    y = 740 + 2 * (th + 18) + 20
    d.text((M, y), "Best bites", font=fb(36), fill="#1b1b1b")
    y += 56
    sz = (W - 2 * M - 3 * 18) // 4
    for i, (name, rest, city, rating, thumb, cat) in enumerate(dishes[:4]):
        x = M + i * (sz + 18)
        try:
            im = Image.open(os.path.expanduser(f"~/foodmap/data/thumbs/{thumb}")).convert("RGB")
            side = min(im.size)
            im = im.crop(((im.width - side) // 2, (im.height - side) // 2, (im.width + side) // 2, (im.height + side) // 2)).resize((sz, sz))
            pg.paste(im, (x, y))
        except Exception:
            d.rectangle([x, y, x + sz, y + sz], fill="#eee")
        d.rectangle([x - 2, y - 2, x + sz + 2, y + sz + 2], outline="#1b1b1b", width=4)
        for k, l in enumerate(wrap(d, name or "dish", fb(22), sz)[:2]):
            d.text((x, y + sz + 10 + 26 * k), l, font=fb(22), fill="#1b1b1b")
        if rating:
            d.text((x, y + sz + 64), "★" * rating, font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20), fill="#e0a800")
    if not dishes:
        d.text((M, y), "No dishes logged this trip.", font=fr(26), fill="#7a6f5a")
    fav = f"Favourite food type: {cats.most_common(1)[0][0]}" if cats else ""
    places = ", ".join(c for c, _ in cities.most_common(6))
    d.text((M, 1880), fav, font=fb(26), fill="#1b1b1b")
    for k, l in enumerate(wrap(d, ("Cities: " + places) if places else "", fr(24), W - 2 * M)[:2]):
        d.text((M, 1920 + 30 * k), l, font=fr(24), fill="#7a6f5a")
    path = os.path.join(OUT, "zz-wrapped.png")
    pg.save(path, optimize=True)
    if send_it:
        ntfy_put(path, "🎁 Our Japan trip, wrapped", "Your comic book PDF is ready too.", at=deliver_at())
    print("wrapped:", path)
    return path


def book():
    from PIL import Image
    files = sorted(f for f in os.listdir(OUT) if re.match(r"\d{4}-\d\d-\d\d\.png$", f))
    if not files:
        print("no comics yet")
        return
    files = [g for f in files for g in (f, f[:-4] + "-photos.png") if os.path.exists(os.path.join(OUT, g))]
    if os.path.exists(os.path.join(OUT, "zz-wrapped.png")):
        files.append("zz-wrapped.png")
    pages = [Image.open(os.path.join(OUT, f)).convert("RGB") for f in files]
    path = os.path.join(OUT, "japan-comic-book.pdf")
    pages[0].save(path, save_all=True, append_images=pages[1:])
    print("book:", path, len(pages), "pages")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make", "book", "nightly", "wrapped", "event"])
    ap.add_argument("day", nargs="?")
    ap.add_argument("--no-send", action="store_true")
    ap.add_argument("end", nargs="?")
    ap.add_argument("--tz", default="Asia/Tokyo")
    ap.add_argument("--header")
    ap.add_argument("--out")
    ap.add_argument("--facts", help="anything the photos can't show, e.g. 'Friend gave the speech'")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--inputs-only", action="store_true", help="gather + write the story, save inputs, skip drawing")
    a = ap.parse_args()
    if a.cmd == "book":
        return book()
    if a.cmd == "event":  # comic.py event "2026-11-21T18:00" "2026-11-23T02:00" --tz America/New_York --header "..."
        return make_event(a.day, a.end, a.tz, a.header or "", a.out or "event-comic.png", do_send=not a.no_send,
                          extra_facts=a.facts or "")
    if a.cmd == "wrapped":
        return wrapped(send_it=not a.no_send)
    day = a.day or dt.datetime.now(JST).date().isoformat()
    if a.cmd == "nightly":  # runs 07:00 JST: draws YESTERDAY, after the phone has charged and photos synced
        day = a.day or (dt.datetime.now(JST).date() - dt.timedelta(days=1)).isoformat()
        try:  # restaurant memory first, so the comic knows what you ate and where
            import restaurant_memory
            restaurant_memory.run()
        except Exception as e:
            print("restaurant memory failed:", e)
        if not (CFG["trip_start"] <= day <= CFG["trip_end"]):
            print("outside trip, nothing to do")
            return
        for attempt in (1, 2):  # one retry; tell the user if it still fails
            try:
                make(day)
                break
            except Exception as e:
                import traceback
                traceback.print_exc()
                if attempt == 2:
                    try:
                        requests.post(CFG["ntfy_url"], timeout=20, json={
                            "topic": CFG["ntfy_topic"], "priority": 4, "title": "⚠️ Today's comic failed",
                            "message": f"{type(e).__name__}: {str(e)[:200]}. It will try again tomorrow; Claude can rerun it."})
                    except Exception:
                        pass
                else:
                    time.sleep(60)
        try:  # photos of the day: Immich album + scrapbook page + trip map
            import highlights
            highlights.run(day, send=True)
        except Exception as e:
            print("highlights failed:", e)
        # Heavy model steps run as separate processes: each starts with all RAM/GPU free (models from the comic and
        # photo steps stay resident in this process; on trip day 7 that got the job OOM-killed).
        def step(code, label, timeout):
            r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {HERE!r}); {code}"],
                               cwd=HERE, timeout=timeout)
            if r.returncode != 0:
                print(f"{label} failed (exit {r.returncode})", flush=True)
        free_gpu()
        step(f"import living; living.run({day!r}, 3)", "living photos", 3600)
        step(f"import music; music.daily({day!r})", "daily music (reel falls back to the style track)", 1800)
        for attempt in (1, 2):  # the day's reel (the main thing): route + dishes + photos + music, delivered 07:15
            try:
                r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {HERE!r}); import reel; "
                                    f"reel.make({day!r}, send=True)"], cwd=HERE, timeout=3600)
                if r.returncode != 0:
                    raise RuntimeError(f"reel process exited {r.returncode}")
                # the ~40 s Instagram cut, from the same route export (07:16)
                route = os.path.join(HERE, "cache", f"route-{day}-{CFG.get('reel_style', 'ink')}.mp4")
                r2 = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {HERE!r}); import reel; "
                                     f"reel.make({day!r}, src={route!r} if __import__('os').path.exists({route!r}) else None, "
                                     f"send=True, variant='insta')"], cwd=HERE, timeout=3600)
                if r2.returncode != 0:
                    print("insta reel failed (the full reel was sent)", flush=True)
                break
            except Exception as e:
                import traceback
                traceback.print_exc()
                if attempt == 2:
                    try:
                        requests.post(CFG["ntfy_url"], timeout=20, json={
                            "topic": CFG["ntfy_topic"], "priority": 4, "title": "⚠️ Today's reel failed",
                            "message": f"{type(e).__name__}: {str(e)[:200]}. Ask Claude to rerun it."})
                    except Exception:
                        pass
                else:
                    time.sleep(120)
        if day == CFG["trip_end"]:
            try:
                wrapped()
            except Exception as e:
                print("wrapped failed:", e)
            book()
        return
    make(day, do_send=not a.no_send, demo=a.demo, inputs_only=a.inputs_only)


if __name__ == "__main__":
    sys.exit(main())
