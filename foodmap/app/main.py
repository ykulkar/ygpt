"""Japan Food Map - private food log for the trip. Single-file FastAPI backend."""
import base64, csv, hashlib, hmac, io, json, os, re, sqlite3, threading, time, uuid, zipfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from PIL.ExifTags import GPSTAGS, TAGS

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

DATA = os.environ.get("DATA_DIR", "/data")
PHOTOS, THUMBS = f"{DATA}/photos", f"{DATA}/thumbs"
DB = f"{DATA}/food.db"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("VISION_MODEL", "qwen3.5:27b")
DAWARICH = os.environ.get("DAWARICH_URL", "http://127.0.0.1:3010")
SECRET = os.environ["SESSION_SECRET"].encode()
TZ = ZoneInfo(os.environ.get("TRIP_TZ", "Asia/Tokyo"))
UA = "japan-food-map/1.0 (private trip app)"
CATEGORIES = ["ramen", "sushi", "street food", "sweets", "drinks", "convenience store",
              "izakaya", "noodles", "rice & donburi", "grilled & yakitori", "fried",
              "bakery & cafe", "breakfast", "other"]
# USERS="yogesh:<pbkdf2 hex>:<salt hex>,..."  DAWARICH_KEYS="yogesh:<api key>,..."
USERS = {u.split(":")[0]: u.split(":")[1:] for u in os.environ["USERS"].split(",") if u}
DKEYS = dict(k.split(":", 1) for k in os.environ.get("DAWARICH_KEYS", "").split(",") if ":" in k)

os.makedirs(PHOTOS, exist_ok=True); os.makedirs(THUMBS, exist_ok=True)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
lock = threading.Lock()


def db():
    c = sqlite3.connect(DB, timeout=30); c.row_factory = sqlite3.Row; return c


with db() as c:
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("""CREATE TABLE IF NOT EXISTS dishes(
      id TEXT PRIMARY KEY, user TEXT, created_at TEXT, taken_at TEXT,
      lat REAL, lon REAL, loc_source TEXT, photo TEXT, thumb TEXT,
      name_en TEXT, name_ja TEXT, category TEXT, description TEXT,
      neighbourhood TEXT, city TEXT, restaurant TEXT,
      rating INTEGER, note TEXT, status TEXT, error TEXT)""")


# ---------- auth ----------
def hash_pw(pw, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt_hex), 200_000).hex()


def sign(user):
    exp = str(int(time.time()) + 90 * 86400)
    sig = hmac.new(SECRET, f"{user}|{exp}".encode(), "sha256").hexdigest()
    return f"{user}|{exp}|{sig}"


def current_user(req: Request):
    try:
        user, exp, sig = req.cookies.get("fm", "").split("|")
        good = hmac.new(SECRET, f"{user}|{exp}".encode(), "sha256").hexdigest()
        if hmac.compare_digest(sig, good) and int(exp) > time.time() and user in USERS:
            return user
    except ValueError:
        pass
    return None


def need_user(req):
    u = current_user(req)
    if not u:
        raise HTTPException(401, "sign in")
    return u


@app.post("/api/login")
def login(username: str = Form(...), password: str = Form(...)):
    u = username.strip().lower()
    if u in USERS and hmac.compare_digest(hash_pw(password, USERS[u][1]), USERS[u][0]):
        r = JSONResponse({"user": u})
        r.set_cookie("fm", sign(u), max_age=90 * 86400, httponly=True, secure=True, samesite="lax")
        return r
    time.sleep(1)
    raise HTTPException(401, "wrong username or password")


@app.post("/api/logout")
def logout():
    r = JSONResponse({}); r.delete_cookie("fm"); return r


@app.get("/api/me")
def me(req: Request):
    return {"user": current_user(req), "categories": CATEGORIES}


# ---------- EXIF ----------
def exif_info(img):
    """Return (taken_at aware datetime or None, lat, lon)."""
    taken, lat, lon = None, None, None
    try:
        ex = img.getexif()
        sub = ex.get_ifd(0x8769)
        raw = sub.get(36867) or ex.get(306)
        if raw:
            off = sub.get(36881)  # OffsetTimeOriginal e.g. +09:00
            taken = datetime.strptime(raw.strip("\x00"), "%Y:%m:%d %H:%M:%S")
            taken = taken.replace(tzinfo=datetime.strptime(off, "%z").tzinfo if off else TZ)
        gps = {GPSTAGS.get(k, k): v for k, v in ex.get_ifd(0x8825).items()}
        if "GPSLatitude" in gps:
            f = lambda d: float(d[0]) + float(d[1]) / 60 + float(d[2]) / 3600
            lat = f(gps["GPSLatitude"]) * (-1 if gps.get("GPSLatitudeRef") == "S" else 1)
            lon = f(gps["GPSLongitude"]) * (-1 if gps.get("GPSLongitudeRef") == "W" else 1)
            if lat == 0 and lon == 0:
                lat = lon = None
    except Exception:
        pass
    return taken, lat, lon


# ---------- location from Dawarich ----------
def dawarich_location(user, when):
    key = DKEYS.get(user)
    if not key:
        return None
    try:
        r = httpx.get(f"{DAWARICH}/api/v1/points", timeout=20, params={
            "api_key": key, "start_at": (when - timedelta(hours=2)).isoformat(),
            "end_at": (when + timedelta(hours=2)).isoformat(), "per_page": 1000})
        pts = r.json()
        best = None
        for p in pts:
            m = re.match(r"POINT \(([-\d.]+) ([-\d.]+)\)", p.get("lonlat") or "")
            if not m:
                continue
            dt = abs(int(p["timestamp"]) - when.timestamp())
            if best is None or dt < best[0]:
                best = (dt, float(m.group(2)), float(m.group(1)))
        if best and best[0] <= 2 * 3600:
            return best[1], best[2]
    except Exception:
        pass
    return None


# ---------- geocoding ----------
_last_nom = [0.0]


def nominatim(lat, lon, zoom):
    with lock:  # respect 1 req/s policy
        wait = 1.1 - (time.time() - _last_nom[0])
        if wait > 0:
            time.sleep(wait)
        _last_nom[0] = time.time()
    r = httpx.get("https://nominatim.openstreetmap.org/reverse", timeout=20, headers={"User-Agent": UA},
                  params={"format": "jsonv2", "lat": lat, "lon": lon, "zoom": zoom, "accept-language": "en"})
    return r.json()


FOOD_AMENITY = "restaurant|cafe|fast_food|bar|pub|food_court|ice_cream|biergarten"
FOOD_SHOP = "convenience|bakery|confectionery|pastry|deli|tea|coffee|supermarket"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]


def nearest_place(lat, lon):
    q = (f'[out:json][timeout:15];(nwr(around:80,{lat},{lon})[amenity~"^({FOOD_AMENITY})$"][name];'
         f'nwr(around:80,{lat},{lon})[shop~"^({FOOD_SHOP})$"][name];);out tags center;')
    for attempt in range(2):
        for url in OVERPASS:
            try:
                r = httpx.post(url, data={"data": q}, timeout=25, headers={"User-Agent": UA})
                if r.status_code != 200:
                    continue
                best = None
                for e in r.json().get("elements", []):
                    c = e.get("center") or e
                    d = (c["lat"] - lat) ** 2 + ((c["lon"] - lon) * 0.82) ** 2
                    t = e["tags"]
                    name = t.get("name:en") or t.get("name")
                    if t.get("name:en") and t.get("name") and t["name"] != t["name:en"]:
                        name = f'{t["name:en"]} / {t["name"]}'
                    if best is None or d < best[0]:
                        best = (d, name)
                return best[1] if best else ""
            except Exception:
                continue
        time.sleep(3)
    return None  # unknown (services down) - fall back


def geocode(lat, lon):
    hood = city = rest = ""
    try:
        a = nominatim(lat, lon, 18)
        ad = a.get("address", {})
        hood = ad.get("neighbourhood") or ad.get("quarter") or ad.get("suburb") or ad.get("city_district") or ""
        city = ad.get("city") or ad.get("town") or ad.get("village") or ad.get("municipality") or ad.get("county") or ""
        if city.endswith(" City") is False and ad.get("province") and not city:
            city = ad["province"]
        if a.get("category") in ("amenity", "shop") and a.get("name"):
            rest = a["name"]
    except Exception:
        pass
    np = nearest_place(lat, lon)
    if np:
        rest = np
    return hood, city, rest


# ---------- vision ----------
PROMPT = ("You are a Japanese food expert. Look at this photo of food or drink from a trip to Japan. "
          "Reply with ONLY a JSON object with keys: name_en (specific dish name in English, e.g. 'Tonkotsu ramen'), "
          "name_ja (the dish name in Japanese script, e.g. '豚骨ラーメン'), category (exactly one of: "
          + ", ".join(CATEGORIES) + "), description (one appetising sentence, max 20 words). "
          "If it was bought at a konbini (7-Eleven, Lawson, FamilyMart), use category 'convenience store'.")


def identify(path):
    im = Image.open(path); im = ImageOps.exif_transpose(im).convert("RGB"); im.thumbnail((1024, 1024))
    b = io.BytesIO(); im.save(b, "JPEG", quality=85)
    r = httpx.post(f"{OLLAMA}/api/chat", timeout=300, json={
        "model": MODEL, "stream": False, "think": False, "format": "json", "keep_alive": "10m",
        "options": {"temperature": 0.2},
        "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(b.getvalue()).decode()]}]})
    txt = r.json()["message"]["content"]
    d = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
    cat = str(d.get("category", "other")).lower().strip()
    if cat not in CATEGORIES:
        cat = next((c for c in CATEGORIES if c in cat or cat in c), "other")
    return str(d.get("name_en", ""))[:80], str(d.get("name_ja", ""))[:80], cat, str(d.get("description", ""))[:200]


def process(did):
    with db() as c:
        row = dict(c.execute("SELECT * FROM dishes WHERE id=?", (did,)).fetchone())
    upd, errs = {}, []
    try:
        if row["lat"] is None and row["taken_at"]:
            loc = dawarich_location(row["user"], datetime.fromisoformat(row["taken_at"]))
            if loc:
                upd.update(lat=loc[0], lon=loc[1], loc_source="dawarich"); row.update(upd)
        if row["lat"] is not None and not row["city"]:
            h, ci, re_ = geocode(row["lat"], row["lon"])
            upd.update(neighbourhood=h, city=ci)
            if not row["restaurant"]:
                upd["restaurant"] = re_
    except Exception as e:
        errs.append(f"location: {e}")
    try:
        if not row["name_en"]:
            n_en, n_ja, cat, desc = identify(f'{PHOTOS}/{row["photo"]}')
            upd.update(name_en=n_en, name_ja=n_ja, category=cat, description=desc)
    except Exception as e:
        errs.append(f"vision: {e}")
    upd["status"] = "done" if not errs else "error"
    upd["error"] = "; ".join(errs)
    with db() as c:
        c.execute(f"UPDATE dishes SET {','.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), did))


# one worker thread so the GPU handles one photo at a time
import queue
jobs = queue.Queue()


def worker():
    while True:
        did = jobs.get()
        try:
            process(did)
        except Exception as e:
            with db() as c:
                c.execute("UPDATE dishes SET status='error', error=? WHERE id=?", (str(e), did))


threading.Thread(target=worker, daemon=True).start()
with db() as c:  # resume anything interrupted by a restart
    for r in c.execute("SELECT id FROM dishes WHERE status='pending'"):
        jobs.put(r["id"])


# ---------- API ----------
@app.post("/api/dishes")
async def add_dish(req: Request, photo: UploadFile = File(...), lat: str = Form(""), lon: str = Form(""),
                   acc: str = Form(""), rating: str = Form(""), note: str = Form(""), last_modified: str = Form("")):
    user = need_user(req)
    data = await photo.read()
    if len(data) > 40 * 2**20:
        raise HTTPException(413, "photo too large")
    try:
        im = Image.open(io.BytesIO(data)); im.load()
    except Exception:
        raise HTTPException(400, "not an image")
    did = uuid.uuid4().hex[:12]
    now = datetime.now(TZ)
    taken, elat, elon = exif_info(im)
    if not taken and last_modified.isdigit():  # file timestamp from the phone
        taken = datetime.fromtimestamp(int(last_modified) / 1000, TZ)
    taken = taken or now
    fresh = abs((now - taken).total_seconds()) < 1800  # photo taken in the last 30 min
    blat = float(lat) if lat else None; blon = float(lon) if lon else None
    # browser location is only trustworthy for photos taken just now
    if fresh and blat is not None:
        la, lo, src = blat, blon, "browser"
    elif elat is not None:
        la, lo, src = elat, elon, "exif"
    elif fresh and blat is None:
        la = lo = src = None
    else:
        la = lo = src = None  # old gallery photo -> Dawarich lookup in worker
    ext = "jpg" if im.format in ("JPEG", "MPO") else (im.format or "jpg").lower()
    if ext in ("heif", "heic"):
        ext = "heic"
    fn = f"{did}.{ext}"
    with open(f"{PHOTOS}/{fn}", "wb") as f:
        f.write(data)
    th = ImageOps.exif_transpose(im).convert("RGB"); th.thumbnail((480, 480))
    th.save(f"{THUMBS}/{did}.webp", "WEBP", quality=80)
    r = int(rating) if rating.isdigit() and 1 <= int(rating) <= 5 else None
    with db() as c:
        c.execute("""INSERT INTO dishes(id,user,created_at,taken_at,lat,lon,loc_source,photo,thumb,rating,note,status)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,'pending')""",
                  (did, user, now.isoformat(), taken.astimezone(TZ).isoformat(), la, lo, src, fn, f"{did}.webp", r, note[:500]))
    jobs.put(did)
    return {"id": did}


EDITABLE = {"name_en", "name_ja", "category", "description", "neighbourhood", "city", "restaurant", "rating", "note", "lat", "lon"}


@app.patch("/api/dishes/{did}")
async def edit_dish(did: str, req: Request):
    need_user(req)
    body = {k: v for k, v in (await req.json()).items() if k in EDITABLE}
    if "rating" in body:
        body["rating"] = int(body["rating"]) if str(body["rating"]).isdigit() and 1 <= int(body["rating"]) <= 5 else None
    if not body:
        return {}
    regeo = "lat" in body and "city" not in body
    if regeo:
        body.update(city="", neighbourhood="", loc_source="manual")
    with db() as c:
        if not c.execute("SELECT 1 FROM dishes WHERE id=?", (did,)).fetchone():
            raise HTTPException(404)
        c.execute(f"UPDATE dishes SET {','.join(k + '=?' for k in body)} WHERE id=?", (*body.values(), did))
    if regeo:
        jobs.put(did)
    return {"ok": True}


@app.post("/api/dishes/{did}/retry")
def retry(did: str, req: Request):
    need_user(req)
    with db() as c:
        c.execute("UPDATE dishes SET status='pending', error='' WHERE id=?", (did,))
    jobs.put(did)
    return {"ok": True}


@app.delete("/api/dishes/{did}")
def delete_dish(did: str, req: Request):
    need_user(req)
    with db() as c:
        row = c.execute("SELECT photo, thumb FROM dishes WHERE id=?", (did,)).fetchone()
        if row:
            c.execute("DELETE FROM dishes WHERE id=?", (did,))
            for p in (f"{PHOTOS}/{row['photo']}", f"{THUMBS}/{row['thumb']}"):
                if os.path.exists(p):
                    os.remove(p)
    return {"ok": True}


def all_dishes():
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM dishes ORDER BY taken_at")]
    for r in rows:
        r["day"] = r["taken_at"][:10]
    return rows


@app.get("/api/dishes")
def list_dishes(req: Request):
    need_user(req)
    return all_dishes()


@app.get("/api/stats")
def stats(req: Request):
    need_user(req)
    rows = [r for r in all_dishes() if r["status"] != "pending"] or []
    by = lambda k: sorted(((v, sum(1 for r in rows if (r[k] or "Unknown") == v)) for v in {r[k] or "Unknown" for r in rows}),
                          key=lambda x: -x[1])
    rated = [r for r in rows if r["rating"]]
    best = max(rated, key=lambda r: (r["rating"], r["taken_at"]), default=None)
    days = by("day")
    return {"total": len(rows), "ramen": sum(1 for r in rows if r["category"] == "ramen"),
            "best": best and {k: best[k] for k in ("id", "name_en", "name_ja", "rating", "restaurant", "city", "thumb")},
            "top_day": days[0] if days else None, "cities": by("city"), "categories": by("category"), "users": by("user")}


@app.get("/media/{kind}/{fn}")
def media(kind: str, fn: str, req: Request):
    need_user(req)
    if kind not in ("photos", "thumbs") or not re.fullmatch(r"[0-9a-f]{12}\.\w{3,4}", fn):
        raise HTTPException(404)
    p = f"{DATA}/{kind}/{fn}"
    if not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/api/export.zip")
def export(req: Request):
    need_user(req)
    rows = all_dishes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr("dishes.json", json.dumps(rows, ensure_ascii=False, indent=1))
        s = io.StringIO(); w = csv.DictWriter(s, fieldnames=list(rows[0].keys()) if rows else ["id"]); w.writeheader(); w.writerows(rows)
        z.writestr("dishes.csv", "﻿" + s.getvalue())
        for r in rows:
            for kind, fn in (("photos", r["photo"]), ("thumbs", r["thumb"])):
                p = f"{DATA}/{kind}/{fn}"
                if os.path.exists(p):
                    z.write(p, f"{kind}/{fn}")
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": "attachment; filename=japan-food-map.zip"})


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/sw.js")
def sw():
    return FileResponse("/app/static/sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


app.mount("/", StaticFiles(directory="/app/static", html=True), name="static")
