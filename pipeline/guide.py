"""yGPT audio guide: when we arrive somewhere notable, a short spoken guide arrives on the phone (play in earbuds).

  where we are   latest Dawarich point (phone reports about every 5 min)
  what's here    Wikipedia places within ~350 m (geosearch), filtered to sights (shrines, temples, gardens...)
  the script     Claude writes ~90-120 s of narration using ONLY the Wikipedia text (+ general etiquette);
                 local Qwen as fallback
  the voice      Kokoro TTS, locally -> small MP3
  delivery       ntfy push with the MP3 attached + a "Guide me here" button (on-demand guide for the current spot)

Run: guide.py serve   (loop every 2 min + http://127.0.0.1:8791/now?t=TOKEN for the button)
     guide.py now     (guide for where we are right now)
     guide.py at LAT LON  (test anywhere)"""
import datetime as dt, html, json, os, re, secrets, subprocess, sys, threading, time
import numpy as np
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402
import sources  # noqa: E402

JST = comic.JST
STATE = os.path.join(HERE, "cache", "guide.json")
OUT = os.path.join(HERE, "cache", "guide")
TOKEN_FILE = os.path.join(HERE, "cache", "guide_token")
UA = {"User-Agent": "yGPT-guide/1.0 (personal travel guide; https://github.com/ykulkar/ygpt)"}
GEO_CACHE = os.path.join(HERE, "cache", "guide_wiki.json")
_wc = None


def wiki(params):
    """Wikipedia API call: cached, polite, and backs off when rate-limited (429)."""
    global _wc
    if _wc is None:
        try:
            _wc = json.load(open(GEO_CACHE))
        except (OSError, ValueError):
            _wc = {}
    key = json.dumps(params, sort_keys=True)
    if key in _wc:
        return _wc[key]
    for attempt in range(4):
        r = requests.get("https://en.wikipedia.org/w/api.php", headers=UA, timeout=20, params=dict(params, format="json"))
        if r.status_code == 429:
            time.sleep(min(60, int(r.headers.get("Retry-After", 5 * (attempt + 1)))))
            continue
        r.raise_for_status()
        d = r.json()
        _wc[key] = d
        json.dump(_wc, open(GEO_CACHE, "w"))
        return d
    raise RuntimeError("Wikipedia is rate-limiting; try again shortly")
SIGHT = re.compile(r"shrine|temple|jinja|taisha|-ji\b|-dera|garden|castle|palace|museum|pagoda|gate|bamboo|park|"
                   r"villa|market|street|district|tower|bridge|monument|cemetery|hall|pond|teahouse|geisha|machiya", re.I)
NOT_SIGHT = re.compile(r"station|line\b|railway|school|university|college|hospital|hotel|company|bus|expressway|"
                       r"route \d|city hall|post office|bank|stadium|apartment|kofun|tumulus|"
                       r"fire\b|disaster|earthquake|incident|attack|accident|murder|massacre|bombing|crash|flood", re.I)
AREA = re.compile(r"district|area\b|neighbo(u)?rhood|quarter|town in|onsen|hot spring|entertainment|shopping", re.I)
TOWN = re.compile(r"^(city|town|village)\b|\b(city|town|village) in\b|designated city|capital of", re.I)


def token():
    if not os.path.exists(TOKEN_FILE):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        open(TOKEN_FILE, "w").write(secrets.token_urlsafe(18))
        os.chmod(TOKEN_FILE, 0o600)
    return open(TOKEN_FILE).read().strip()


def state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {"guided": {}, "last_push": 0}


def save(s):
    json.dump(s, open(STATE, "w"), ensure_ascii=False, indent=1)


def where():
    """(timestamp, (lat, lon)) of the newest point today, or None."""
    day = dt.datetime.now(JST).date().isoformat()
    pts = comic.trail(day)
    return pts[-1] if pts else None


def nearby(ll, radius=350, limit=15):
    """Notable places around ll, best first. One batched call for descriptions; articles fetched later, lazily."""
    r = wiki({"action": "query", "list": "geosearch", "gscoord": f"{ll[0]:.4f}|{ll[1]:.4f}", "gsradius": radius,
              "gslimit": limit})
    places = r.get("query", {}).get("geosearch", [])
    if not places:
        return []
    d = wiki({"action": "query", "pageids": "|".join(str(p["pageid"]) for p in places), "prop": "description|info"})
    info = d.get("query", {}).get("pages", {})
    out = []
    for p in places:
        title, desc = p["title"], info.get(str(p["pageid"]), {}).get("description", "")
        if NOT_SIGHT.search(f"{title} {desc}"):
            continue
        sight = bool(SIGHT.search(f"{title} {desc}"))
        kind = "town" if TOWN.search(desc) else "area" if AREA.search(desc) else "sight" if sight else "other"
        out.append({"title": title, "desc": desc, "pageid": p["pageid"], "dist": p["dist"],
                    "size": info.get(str(p["pageid"]), {}).get("length", 0),
                    "sight": sight or kind in ("area", "town"), "kind": kind})
    return sorted(out, key=lambda x: (not x["sight"], x["dist"]))


def town_of(ll):
    """The municipality we're in (OpenStreetMap), as a Wikipedia place."""
    try:
        r = requests.get("https://nominatim.openstreetmap.org/reverse", headers=UA, timeout=20,
                         params={"lat": ll[0], "lon": ll[1], "format": "json", "zoom": 10, "accept-language": "en",
                                 "extratags": 1}).json()
    except Exception:
        return None
    a = r.get("address", {})
    name = (a.get("city") or a.get("town") or a.get("village") or "").replace(" City", "")
    wp = (r.get("extratags") or {}).get("wikipedia", "")  # e.g. "ja:箱根町" or "en:Hakone, Kanagawa"
    title = wp[3:] if wp.startswith("en:") else None
    if not title and name:
        s = wiki({"action": "query", "list": "search", "srsearch": f"{name} {a.get('state', '')} Japan", "srlimit": 1})
        hits = s.get("query", {}).get("search", [])
        title = hits[0]["title"] if hits else None
    if not title:
        return None
    d = wiki({"action": "query", "titles": title, "prop": "description|info", "redirects": 1})
    pg = next(iter(d.get("query", {}).get("pages", {}).values()), {})
    if "pageid" not in pg:
        return None
    return {"title": pg["title"], "desc": pg.get("description", ""), "pageid": pg["pageid"], "dist": 0,
            "size": pg.get("length", 0), "sight": True, "kind": "town"}


def article(place):
    """The Wikipedia text for one place (cached)."""
    # full article: Wikipedia's own "exchars" limit can cut a long article to its first ~1,200 characters
    d = wiki({"action": "query", "pageids": str(place["pageid"]), "prop": "extracts", "explaintext": 1})
    text = d.get("query", {}).get("pages", {}).get(str(place["pageid"]), {}).get("extract", "")
    return text.split("\n== See also")[0].split("\n== References")[0][:12000]


def write_script(place, others):
    now = dt.datetime.now(JST)
    prompt = (
        f"You are a warm, knowledgeable private tour guide speaking into a traveller's earbuds. They are standing at "
        f"or near {place['title']} ({place['desc']}) in Japan right now ({now:%A %H:%M}). They are a curious couple "
        f"visiting Japan for the first time and don't know what this place is.\n\n"
        f"Write about 90-120 seconds of narration (240-300 words) to be read aloud by a text-to-speech voice:\n"
        f"- open with what this place is and why it matters, in one or two sentences\n"
        f"- the most interesting story or history behind it\n"
        f"- what to look at around them right now, and what it means\n"
        f"- one practical etiquette tip that fits this kind of place (e.g. at a shrine: bow at the torii, rinse hands at "
        f"the purification basin, walk to the side of the path)\n"
        f"- end with one short fun detail\n"
        f"Use ONLY facts from the sources below, plus widely known general etiquette. Never invent dates, "
        f"numbers, names or legends. Where it helps trust, credit a source once in passing ('according to UNESCO...'). "
        f"Plain spoken English, no headings, no lists, no markdown, no emojis. Write "
        f"Japanese words so an English voice can say them (e.g. 'torii', 'kami'), and say what they mean once.\n"
        + sources.FRAMING
        + (f"Other places close by (mention at most one, only if it helps): {', '.join(others)}.\n" if others else "")
        + f"\nSOURCES for {place['title']}:\n{sources.reference(sources.gather(place))[:14000]}")
    sandbox = os.path.join(HERE, "cache", "claude-empty")
    os.makedirs(sandbox, exist_ok=True)
    try:
        r = subprocess.run([comic.CLAUDE_BIN, "-p", "--tools", "", "--no-session-persistence", "--output-format", "json",
                            "--system-prompt", "You write spoken tour-guide narration. Output only the words to be spoken."],
                           input=prompt, capture_output=True, text=True, timeout=180, cwd=sandbox)
        d = json.loads(r.stdout)
        if not d.get("is_error") and len(d.get("result", "")) > 400:
            return d["result"].strip(), "claude"
    except Exception as e:
        print("claude unavailable:", str(e)[:80])
    r = requests.post("http://127.0.0.1:11434/api/generate", timeout=300, json={
        "model": comic.CFG.get("llm"), "prompt": prompt, "stream": False, "think": False}).json()
    return r.get("response", "").strip(), "qwen"


_TTS = None


def speak(text, path_mp3):
    global _TTS
    from kokoro import KPipeline
    if _TTS is None:
        _TTS = KPipeline(lang_code="a", device="cpu")  # never hold GPU memory: the nightly comic needs all of it
    text = re.sub(r"[*_#>`]", "", text)
    chunks = [a.numpy() if hasattr(a, "numpy") else a for _, _, a in _TTS(text, voice="af_heart", speed=0.95)]
    audio = np.concatenate(chunks)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    import imageio_ffmpeg
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
                    "-i", "-", "-c:a", "libmp3lame", "-b:a", "64k", path_mp3], input=pcm, check=True)
    return len(audio) / 24000


def push(path, place, script, secs):
    first = re.split(r"(?<=[.!?])\s", script, maxsplit=1)[0]
    base = comic.CFG["ntfy_url"].rstrip("/")
    public = os.environ.get("GUIDE_PUBLIC", "").rstrip("/")
    import urllib.parse as up
    q = {"title": f"🎧 Guide: {place['title']}", "message": f"{first}\nTap to listen ({secs / 60:.0f} min).",
         "filename": os.path.basename(path), "tags": "headphones"}
    if public:  # a button that asks for a fresh guide wherever we are
        q["actions"] = f"http, 🎧 Guide me here, {public}/now?t={token()}, method=POST, clear=false"
    with open(path, "rb") as f:
        requests.put(f"{base}/{comic.CFG['ntfy_topic']}?" + up.urlencode(q), data=f, timeout=60).raise_for_status()


def guide(ll, force=False, why="auto"):
    """Guide for the best notable place near ll. Returns a short status string."""
    s = state()
    now = time.time()
    fresh = (lambda p: force or p["title"] not in s["guided"])
    # 1) a sight right here  2) the district / area we're in  3) the town itself (once per trip: "welcome to...")
    near = nearby(ll, 350)
    places = sorted([p for p in near if fresh(p) and p["kind"] in ("sight", "area") and p["dist"] <= 250],
                    key=lambda p: -p.get("size", 0))  # the main place (Sensō-ji), not the nearest side hall
    if not places:  # the most famous sight a short walk away (bigger article ~ more notable): Tōdai-ji, not a café
        wider = nearby(ll, 700, 25)
        famous = [p for p in wider if fresh(p) and p["kind"] == "sight" and p["size"] >= 15000]
        places = sorted(famous, key=lambda p: -p["size"])[:1]
        if not places:
            places = [p for p in wider if fresh(p) and p["kind"] == "area"]
    if not places:
        places = [p for p in nearby(ll, 1000) if fresh(p) and p["kind"] == "area"]
    if not places:  # the town we're in, once per trip ("welcome to Hakone")
        t = town_of(ll)
        if t and fresh(t):
            places = [t]
    if not places and force:
        places = [p for p in near if p["sight"]] or near
    if not places:
        return "nothing notable nearby" if force else "no new sight here"
    place = None
    for cand in places[:4]:  # first one with a real article behind it
        cand["text"] = article(cand)
        if len(cand["text"]) >= 500:
            place = cand
            break
    if not place:
        return "nothing with enough to say here"
    others = [p["title"] for p in places if p is not place][:3]
    script, writer = write_script(place, others)
    os.makedirs(OUT, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", place["title"]).strip("-")[:40]
    path = os.path.join(OUT, f"{dt.datetime.now(JST):%Y%m%d-%H%M}-{slug}.mp3")
    secs = speak(script, path)
    push(path, place, script, secs)
    s["guided"][place["title"]] = {"at": dt.datetime.now(JST).isoformat(timespec="minutes"), "why": why,
                                   "writer": writer, "secs": round(secs), "file": os.path.basename(path)}
    s["last_push"] = now
    save(s)
    open(path[:-4] + ".txt", "w").write(script)
    return f"guided {place['title']} ({round(secs)} s, {writer}, {why})"


def tick():
    """Auto mode: a fresh point at a new sight, in daytime, not too often."""
    now = dt.datetime.now(JST)
    if not (8 <= now.hour < 20):
        return "quiet hours"
    p = where()
    if not p or time.time() - p[0] > 20 * 60:
        return "no fresh location"
    s = state()
    if time.time() - s.get("last_push", 0) < 15 * 60:
        return "recent guide, waiting"
    if s.get("last_point") == p[0]:
        return "no new point"
    s["last_point"] = p[0]
    save(s)
    return guide(p[1])


def serve():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def _go(self):
            from urllib.parse import parse_qs, urlparse
            u = urlparse(self.path)
            if not u.path.rstrip("/").endswith("/now") or parse_qs(u.query).get("t", [""])[0] != token():
                self.send_response(404); self.end_headers(); return
            self.send_response(202); self.end_headers()
            self.wfile.write(b"On its way - about a minute.")

            def run():
                with lock:
                    p = where()
                    print(dt.datetime.now(JST), "button:", guide(p[1], force=True, why="button") if p else "no location")
            threading.Thread(target=run, daemon=True).start()

        do_GET = do_POST = _go

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 8791), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    while True:
        try:
            with lock:
                msg = tick()
            if msg.startswith("guided"):
                print(dt.datetime.now(JST), msg, flush=True)
        except Exception as e:
            print(dt.datetime.now(JST), "guide error:", type(e).__name__, str(e)[:150], flush=True)
        time.sleep(120)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "now"
    if cmd == "serve":
        serve()
    elif cmd == "now":
        p = where()
        print(guide(p[1], force=True, why="manual") if p else "no location today")
    elif cmd == "at":
        print(guide((float(sys.argv[2]), float(sys.argv[3])), force=True, why="test"))
    elif cmd == "places":
        for x in nearby((float(sys.argv[2]), float(sys.argv[3]))):
            print(round(x["dist"]), "sight" if x["sight"] else "-", x["title"], "|", x["desc"])
