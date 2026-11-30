#!/usr/bin/env python3
"""Trip Copilot - proactive trip alerts pushed through self-hosted ntfy.

Live mode:  python copilot.py run
Dry run:    python copilot.py dryrun sim/2026-04-04.json
Admin:      python copilot.py pause|resume|status|log [--all]|test
"""
import argparse, datetime as dt, hashlib, hmac, html, json, logging, math, os, re
import sqlite3, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

import requests

JST = ZoneInfo("Asia/Tokyo")
UA = "TripCopilot/1.0 (personal trip alerts; self-hosted)"
DATA = os.environ.get("DATA_DIR", "/data")
SECRETS = os.environ.get("SECRETS_DIR", "/secrets")
APP_DIR = os.path.dirname(os.path.abspath(__file__))

CFG = {
    "trip_start": os.environ.get("TRIP_START", "2026-04-01"),
    "trip_end": os.environ.get("TRIP_END", "2026-04-13"),
    "early_dates": os.environ.get("EARLY_DATES", "2026-04-04,2026-04-10").split(","),
    "sheet_id": os.environ.get("SHEET_ID", ""),
    "sheet_tab": os.environ.get("SHEET_TAB", "Copilot"),
    "ntfy_url": os.environ.get("NTFY_URL", "http://127.0.0.1:2586"),
    "ntfy_topic": os.environ.get("NTFY_TOPIC", ""),
    "public_base": os.environ.get("PUBLIC_BASE", "").rstrip("/"),
    "dawarich_url": os.environ.get("DAWARICH_URL", "http://127.0.0.1:3010"),
    "listen_port": int(os.environ.get("LISTEN_PORT", "8790")),
    "soft_cap": int(os.environ.get("DAILY_SOFT_CAP", "8")),
    "hard_cap": int(os.environ.get("DAILY_HARD_CAP", "10")),
}

log = logging.getLogger("copilot")


def secret(name, default=None):
    try:
        with open(os.path.join(SECRETS, name)) as f:
            return f.read().strip()
    except OSError:
        return default


# --------------------------------------------------------------------- utils
def hav_km(a, b):
    (la1, lo1), (la2, lo2) = a, b
    p = math.pi / 180
    h = (math.sin((la2 - la1) * p / 2) ** 2
         + math.cos(la1 * p) * math.cos(la2 * p) * math.sin((lo2 - lo1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def hm(t):
    return t.strftime("%H:%M")


def rid_for(row):
    s = "|".join([row["date"], row["time"], row["type"], row["title"]])
    return hashlib.sha1(s.encode()).hexdigest()[:10]


def parse_rows(values):
    """Sheet values -> list of row dicts. Active unless explicitly FALSE."""
    rows = []
    if not values:
        return rows
    for raw in values[1:]:
        raw = list(raw) + [""] * 7
        active, date, tm, typ, title, place, note = [str(x).strip() for x in raw[:7]]
        typ = typ.lower()
        if active.upper() == "FALSE" or not typ or not date:
            continue
        if typ not in ("event", "closes", "reminder", "tip", "hotel", "souvenir"):
            continue
        m = re.match(r"^(\d{1,2}):(\d{2})", tm)
        tm = f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            continue
        r = {"date": date, "time": tm, "type": typ, "title": title, "place": place, "note": note}
        r["id"] = rid_for(r)
        rows.append(r)
    return rows


def row_dt(r):
    if not r["time"]:
        return None
    h, m = map(int, r["time"].split(":"))
    return dt.datetime.fromisoformat(r["date"]).replace(hour=h, minute=m, tzinfo=JST)


# ------------------------------------------------------------------- storage
class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.lock = threading.Lock()
        self.db.executescript("""
        create table if not exists kv(k text primary key, v text);
        create table if not exists sent(key text primary key, ts real, day text, prio int,
                                        kind text, subject text, title text, body text, status text);
        create table if not exists subj(s text primary key, status text, until real, info text);
        """)

    def get(self, k, default=None):
        with self.lock:
            r = self.db.execute("select v from kv where k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, k, v):
        with self.lock:
            self.db.execute("insert or replace into kv values(?,?)", (k, json.dumps(v)))

    def was_sent(self, key):
        with self.lock:
            return self.db.execute("select 1 from sent where key=?", (key,)).fetchone() is not None

    def record(self, key, ts, day, prio, kind, subject, title, body, status):
        with self.lock:
            self.db.execute("insert or replace into sent values(?,?,?,?,?,?,?,?,?)",
                            (key, ts, day, prio, kind, subject, title, body, status))

    def count_today(self, day):
        with self.lock:
            return self.db.execute("select count(*) from sent where day=? and status='sent' and kind!='test'",
                                   (day,)).fetchone()[0]

    def last_sent(self, kind):
        with self.lock:
            r = self.db.execute("select max(ts) from sent where kind=? and status='sent'", (kind,)).fetchone()
        return r[0] or 0

    def alert(self, key):
        with self.lock:
            r = self.db.execute("select key,kind,subject,title,body from sent where key=?", (key,)).fetchone()
        return dict(zip(["key", "kind", "subject", "title", "body"], r)) if r else None

    def subj(self, s):
        with self.lock:
            r = self.db.execute("select status,until,info from subj where s=?", (s,)).fetchone()
        return {"status": r[0], "until": r[1], "info": json.loads(r[2] or "{}")} if r else {"status": "open", "until": 0, "info": {}}

    def set_subj(self, s, status=None, until=None, info=None):
        cur = self.subj(s)
        status = status if status is not None else cur["status"]
        until = until if until is not None else cur["until"]
        info = info if info is not None else cur["info"]
        with self.lock:
            self.db.execute("insert or replace into subj values(?,?,?,?)", (s, status, until, json.dumps(info)))


class EventLog:
    def __init__(self, path, echo=False):
        self.path, self.echo = path, echo

    def write(self, now, ev, **kw):
        rec = {"ts": now.isoformat(timespec="seconds"), "event": ev, **kw}
        if self.path:
            with open(self.path, "a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if self.echo:
            print(json.dumps(rec, ensure_ascii=False))


# ------------------------------------------------------------------ geocoding
class Geocoder:
    def __init__(self, cache_path, maps_key=None, offline=False):
        self.path, self.key, self.offline = cache_path, maps_key, offline
        self.cache = {}
        self.overrides = set()
        for p in (cache_path, os.path.join(APP_DIR, "places_override.json")):
            try:
                with open(p) as f:
                    self.cache.update(json.load(f))
            except (OSError, ValueError):
                pass

    def save(self):
        if self.path and not self.offline:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.cache, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def lookup(self, place):
        if not place:
            return None
        hit = self.cache.get(place)
        if hit is not None:
            return tuple(hit["ll"]) if hit.get("ll") else None
        if self.offline:
            return None
        ll, src = None, None
        try:
            if self.key:
                r = requests.get("https://maps.googleapis.com/maps/api/geocode/json",
                                 params={"address": place, "region": "jp", "key": self.key}, timeout=20).json()
                if r.get("results"):
                    g = r["results"][0]["geometry"]["location"]
                    ll, src = (g["lat"], g["lng"]), "google"
            if not ll:
                for q in [place]:  # no coarse fallback: a district centroid would misfire 300 m checks
                    r = requests.get("https://nominatim.openstreetmap.org/search",
                                     params={"q": q, "format": "json", "limit": 1, "countrycodes": "jp"},
                                     headers={"User-Agent": UA}, timeout=20).json()
                    time.sleep(1.1)  # Nominatim usage policy
                    if r:
                        ll, src = (float(r[0]["lat"]), float(r[0]["lon"])), "osm:" + q
                        break
        except Exception as e:  # network trouble: don't cache a miss
            log.warning("geocode %s failed: %s", place, e)
            return None
        self.cache[place] = {"ll": list(ll) if ll else None, "src": src}
        self.save()
        return ll


# ---------------------------------------------------------------- live inputs
OPERATOR_NAMES = {
    "JR-Central": "JR Central (Tokaido Shinkansen)", "JR-West": "JR West", "Kintetsu": "Kintetsu",
    "Hakone": "Hakone Tozan (train/cable car/ropeway/bus)", "JR-East": "JR East",
    "TokyoMetro": "Tokyo Metro", "Toei": "Toei", "Yurikamome": "Yurikamome", "Odakyu": "Odakyu",
}
ALTERNATIVES = {
    "JR-Central": "If your train is cancelled, JR ticket offices change reserved seats for free; other Nozomi/Hikari use the same tracks once service resumes.",
    "JR-West": "Inside Kyoto/Osaka, Keihan, Hankyu, the Kyoto subway or Osaka Metro cover most of the same trips. For Nara, take Kintetsu from Kyoto Station.",
    "Kintetsu": "Take the JR Nara Line instead (Kyoto to Nara, about 45 min on the Miyakoji Rapid).",
    "JR-East": "Use the Tokyo Metro or Toei subway for the same trip. For Narita, take the Keisei Skyliner from Ueno or Nippori.",
    "TokyoMetro": "Use the Toei subway or JR lines instead; a taxi is fine for short hops.",
    "Toei": "Use Tokyo Metro or JR instead (Asakusa is also on the Tokyo Metro Ginza Line).",
    "Yurikamome": "Take the Tokyo Metro Yurakucho Line to Toyosu, then walk about 10 min to teamLab Planets.",
    "Hakone": "Hakone Tozan buses run from Odawara to Gora and Sengokuhara. From Gora to Sengokuhara, take the Tozan bus (about 20 min).",
    "Ropeway": "Take the bus from Gora to Sengokuhara instead (Hakone Tozan bus, about 20 min).",
    "Odakyu": "From Odawara, take the Hakone Tozan bus instead of the train.",
}


def _text(html_s):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_s, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()


def classify(s):
    if re.search(r"運休|見合わせ|運転取り?止め|不通|suspend", s, re.I):
        return "suspended"
    if re.search(r"遅れ|遅延|ダイヤ.?乱れ|delay", s, re.I):
        return "delayed"
    return "ok"


class TrainStatus:
    """Official operator status feeds. Returns list of dicts {op,line,state,text}."""

    def __init__(self, odpt_key=None):
        self.odpt_key = odpt_key
        self.cache = {}

    def _get(self, url, **kw):
        r = requests.get(url, headers={"User-Agent": UA}, timeout=25, **kw)
        r.raise_for_status()
        return r

    def fetch(self, op, our_trains=()):
        if not hasattr(self, "f_" + op.replace("-", "_")):
            return None  # no live feed for this operator (yet): nothing to check, nothing to alert
        try:
            return getattr(self, "f_" + op.replace("-", "_"))(our_trains)
        except Exception as e:
            log.warning("train status %s failed: %s", op, e)
            return None  # unknown

    def f_JR_Central(self, our_trains):
        d = self._get("https://traininfo.jr-central.co.jp/shinkansen/var/train_info/suspension_info.json").json()
        out, n = [], 0
        for bound, trains in (d.get("suspensionInfo", {}).get("bounds") or {}).items():
            for t in trains:
                n += 1
                if t.get("trainNumber") in our_trains:
                    part = " (part of its route)" if t.get("partFlag") else ""
                    out.append({"op": "JR-Central", "line": f"Train {t['trainNumber']}", "state": "suspended",
                                "text": f"Your Shinkansen (train {t['trainNumber']}) is listed as cancelled{part}."})
        if n >= 15:
            out.append({"op": "JR-Central", "line": "Tokaido Shinkansen", "state": "suspended",
                        "text": f"{n} Tokaido Shinkansen trains are listed as cancelled today."})
        return out

    def f_JR_West(self, _):
        d = self._get("https://www.train-guide.westjr.co.jp/api/v3/area_kinki_trafficinfo.json").json()
        out = []
        for k, v in (d.get("lines") or {}).items():
            txt = f"{v.get('name', k)}: {v.get('status', '')} {('(' + v['cause'] + ')') if v.get('cause') else ''}"
            out.append({"op": "JR-West", "key": k, "line": v.get("name", k), "state": classify(v.get("status", "遅れ")),
                        "text": txt.strip()})
        return out

    def f_Kintetsu(self, _):
        r = self._get("https://www.kintetsu.jp/unkou/unkou.html")
        t = _text(r.content.decode("shift_jis", errors="ignore"))
        i = t.find("近鉄列車運行情報")
        seg = t[i:i + 400] if i >= 0 else t[:400]
        if "遅れはございません" in seg:
            return []
        m = re.search(r"近鉄列車運行情報 閉じる 近鉄列車運行情報 (.{0,160})", t) or re.search(r"(.{0,160})", seg)
        return [{"op": "Kintetsu", "line": "Kintetsu", "state": classify(seg) if classify(seg) != "ok" else "delayed",
                 "text": "Kintetsu: " + m.group(1)[:160]}]

    def _hakone_items(self):
        t = self._get("https://www.hakonenavi.jp/transportation/").text
        items = []
        for m in re.finditer(r'<div data-name="([^"]+)"[^>]*class="operation_item[^"]*"(.*?)</p>', t, re.S):
            name = m.group(1)
            st = re.search(r'class="operation_state[^"]*">\s*(.*?)\s*$', m.group(2), re.S)
            items.append((name, _text(st.group(1)) if st else ""))
        return items

    def f_Hakone(self, _):
        out = []
        for name, st in self._hakone_items():
            if st and "平常" not in st:
                key = "Ropeway" if "ロープウェイ" in name else "Hakone"
                out.append({"op": "Hakone", "line": name, "state": classify(st) if classify(st) != "ok" else "delayed",
                            "text": f"{name}: {st}", "alt": key})
        return out

    def ropeway(self):
        for name, st in self._hakone_items():
            if "ロープウェイ" in name:
                return st
        return None

    def odpt(self, operators):
        if not self.odpt_key:
            return None
        ops = ",".join("odpt.Operator:" + o for o in operators)
        d = self._get("https://api.odpt.org/api/v4/odpt:TrainInformation",
                      params={"odpt:operator": ops, "acl:consumerKey": self.odpt_key}).json()
        out = []
        for it in d:
            st = (it.get("odpt:trainInformationStatus") or {}).get("ja", "")
            txt = (it.get("odpt:trainInformationText") or {}).get("ja", "")
            if not st or "平常" in st:
                continue
            op = it.get("odpt:operator", "").split(":")[-1]
            line = (it.get("odpt:railway") or "").split(":")[-1] or op
            out.append({"op": op, "line": line, "state": classify(st + txt) if classify(st + txt) != "ok" else "delayed",
                        "text": f"{line}: {st} {txt[:140]}"})
        return out

    def f_JR_East(self, _):
        return self.odpt(["JR-East"])

    def f_TokyoMetro(self, _):
        return self.odpt(["TokyoMetro"])

    def f_Toei(self, _):
        return self.odpt(["Toei"])

    def f_Yurikamome(self, _):
        return self.odpt(["Yurikamome"])

    def f_Odakyu(self, _):
        return self.odpt(["Odakyu"])


class Live:
    """Real-world inputs."""

    def __init__(self, store):
        self.store = store
        self.maps_key = secret("maps_api_key")
        self.ts = TrainStatus(secret("odpt_key"))
        self.route_cache = {}

    def now(self):
        return dt.datetime.now(JST)

    # location ---------------------------------------------------------------
    def location(self):
        try:
            keys = json.loads(secret("dawarich_keys.json", "{}"))
        except ValueError:
            keys = {}
        best = None
        for who, key in keys.items():
            try:
                r = requests.get(f"{CFG['dawarich_url']}/api/v1/points",
                                 params={"per_page": 1, "order": "desc"},
                                 headers={"Authorization": f"Bearer {key}", "Host": "localhost"}, timeout=15)
                pts = r.json()
                if not pts:
                    continue
                p = pts[0]
                m = re.match(r"POINT \(([-\d.]+) ([-\d.]+)\)", p.get("lonlat", ""))
                if not m:
                    continue
                cand = {"ll": (float(m.group(2)), float(m.group(1))), "ts": int(p["timestamp"]), "who": who,
                        "battery": p.get("battery"), "charging": p.get("battery_status") in (2, 3, "charging", "full")}
                if not best or cand["ts"] > best["ts"]:
                    best = cand
            except Exception as e:
                log.warning("dawarich %s: %s", who, e)
        return best

    # weather ----------------------------------------------------------------
    def rain_next30(self, ll):
        r = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": ll[0], "longitude": ll[1], "minutely_15": "precipitation",
            "forecast_minutely_15": 4, "timezone": "Asia/Tokyo"}, timeout=20).json()
        m = r["minutely_15"]
        now = self.now().replace(tzinfo=None)
        out = []
        for t, p in zip(m["time"], m["precipitation"]):
            ts = dt.datetime.fromisoformat(t)
            # value = precipitation in the 15 min before ts; keep slots ending within 30 min
            if now < ts <= now + dt.timedelta(minutes=45) and p is not None:
                out.append((ts.replace(tzinfo=JST) - dt.timedelta(minutes=15), p * 4))
        return out[:2]

    def day_weather(self, ll, day):
        r = requests.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": ll[0], "longitude": ll[1], "timezone": "Asia/Tokyo", "start_date": day, "end_date": day,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code"}, timeout=20).json()
        d = r["daily"]
        return {"tmax": d["temperature_2m_max"][0], "tmin": d["temperature_2m_min"][0],
                "pop": d["precipitation_probability_max"][0], "code": d["weather_code"][0]}

    # travel -----------------------------------------------------------------
    def travel(self, o, d, depart=None, arrive=None):
        km = hav_km(o, d)
        if km < 1.0:
            return {"min": max(2, round(km * 1.3 / 4.8 * 60)), "summary": f"Walk {km * 1000:.0f} m", "mode": "walk", "est": False}
        if self.maps_key:
            try:
                r = self.routes(o, d, depart=depart, arrive=arrive)
                if r:
                    return r
            except Exception as e:
                log.warning("routes api: %s", e)
        return heuristic_travel(o, d)

    def routes(self, o, d, depart=None, arrive=None):
        key = (round(o[0], 3), round(o[1], 3), round(d[0], 4), round(d[1], 4),
               int((depart or arrive or self.now()).timestamp() // 300), bool(arrive))
        if key in self.route_cache:
            return self.route_cache[key]
        body = {"origin": {"location": {"latLng": {"latitude": o[0], "longitude": o[1]}}},
                "destination": {"location": {"latLng": {"latitude": d[0], "longitude": d[1]}}},
                "travelMode": "TRANSIT", "languageCode": "en", "regionCode": "JP"}
        if arrive:
            body["arrivalTime"] = arrive.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        elif depart:
            body["departureTime"] = depart.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
        fm = ("routes.duration,routes.legs.steps.travelMode,routes.legs.steps.transitDetails.transitLine.name,"
              "routes.legs.steps.transitDetails.transitLine.nameShort,routes.legs.steps.transitDetails.transitLine.agencies.name,"
              "routes.legs.steps.transitDetails.stopDetails.departureStop.name,routes.legs.steps.transitDetails.stopDetails.departureTime,"
              "routes.legs.steps.transitDetails.stopDetails.arrivalStop.name,routes.legs.steps.staticDuration")
        r = requests.post("https://routes.googleapis.com/directions/v2:computeRoutes", json=body, timeout=25,
                          headers={"X-Goog-Api-Key": self.maps_key, "X-Goog-FieldMask": fm}).json()
        res = None
        if r.get("routes"):
            rt = r["routes"][0]
            mins = round(int(rt["duration"].rstrip("s")) / 60)
            parts, lines, first_dep = [], [], None
            for st in rt["legs"][0].get("steps", []):
                td = st.get("transitDetails")
                if td:
                    ln = td.get("transitLine", {})
                    name = ln.get("nameShort") or ln.get("name") or "train"
                    sd = td.get("stopDetails", {})
                    parts.append(f"{name} {sd.get('departureStop', {}).get('name', '')} → {sd.get('arrivalStop', {}).get('name', '')}")
                    lines.append({"name": ln.get("name", ""), "agency": ",".join(a.get("name", "") for a in ln.get("agencies", []))})
                    if not first_dep and sd.get("departureTime"):
                        first_dep = dt.datetime.fromisoformat(sd["departureTime"].replace("Z", "+00:00")).astimezone(JST)
            res = {"min": mins, "summary": "; ".join(parts) or "Walk", "mode": "transit", "est": False,
                   "lines": lines, "first_dep": first_dep.isoformat() if first_dep else None}
        self.route_cache[key] = res
        return res

    def last_train(self, o, hotel, day):
        """Latest time we can leave and still get back by public transit."""
        if not self.maps_key:
            return heuristic_last_train(o, hotel, day)
        base = dt.datetime.fromisoformat(day).replace(hour=21, minute=30, tzinfo=JST)
        best = None
        for mins in range(0, 241, 30):  # 21:30 .. 01:30
            t = base + dt.timedelta(minutes=mins)
            try:
                r = self.routes(o, hotel, depart=t)
            except Exception:
                r = None
            if not r or r.get("mode") != "transit" or not r.get("first_dep"):
                break
            fd = dt.datetime.fromisoformat(r["first_dep"])
            if fd - t > dt.timedelta(minutes=75):  # next service is tomorrow morning
                break
            best = t
        if best is None:
            return None
        return {"leave": best.isoformat(), "est": False}

    def overpass(self, ll, radius, filters, limit=5):
        """Nearby OSM places. filters: list of tag filter strings like '["cuisine"~"takoyaki"]'."""
        key = (round(ll[0], 3), round(ll[1], 3), radius, tuple(filters))
        if key in self.route_cache:
            return self.route_cache[key]
        q = "[out:json][timeout:25];(" + "".join(
            f'nwr(around:{radius},{ll[0]},{ll[1]}){f};' for f in filters) + f");out center {limit * 3};"
        out, ok = [], False
        urls = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
                "https://overpass.private.coffee/api/interpreter")
        for attempt, url in enumerate(urls * 2):  # public servers get overloaded: try all three, twice
            if attempt == len(urls):
                time.sleep(8)
            try:
                els = requests.post(url, data={"data": q}, headers={"User-Agent": UA}, timeout=40).json()["elements"]
                ok = True
                for e in els:
                    t = e.get("tags", {})
                    c = e.get("center") or e
                    if not t.get("name") or "lat" not in c:
                        continue
                    out.append({"name": t.get("name:en") or t["name"], "tags": t, "ll": (c["lat"], c["lon"]),
                                "m": round(hav_km(ll, (c["lat"], c["lon"])) * 1000)})
                break
            except Exception as e:
                log.warning("overpass %s: %s", url, e)
        out = sorted(out, key=lambda x: x["m"])[:limit]
        if ok:  # never cache a failed lookup as "nothing here"
            self.route_cache[key] = out
        return out

    def jma(self, kind, code=None):
        url = {"quake": "https://www.jma.go.jp/bosai/quake/data/list.json",
               "tsunami": "https://www.jma.go.jp/bosai/tsunami/data/list.json",
               "warning": f"https://www.jma.go.jp/bosai/warning/data/warning/{code}.json"}[kind]
        return requests.get(url, headers={"User-Agent": UA}, timeout=25).json()

    def fuji_clouds(self, when):
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=25, params={
            "latitude": 35.3606, "longitude": 138.7274, "hourly": "cloud_cover", "timezone": "Asia/Tokyo",
            "start_date": when.date().isoformat(), "end_date": when.date().isoformat()}).json()["hourly"]
        return r["cloud_cover"][when.hour]

    def trains(self, op, our_trains=()):
        return self.ts.fetch(op, our_trains)

    def ropeway_status(self):
        return self.ts.ropeway()


def heuristic_travel(o, d):
    km = hav_km(o, d)
    if km < 1.0:
        return {"min": max(2, round(km * 1.3 / 4.8 * 60)), "summary": f"Walk {km * 1000:.0f} m", "mode": "walk", "est": False}
    road = km * 1.35
    if km < 15:
        m = 10 + road / 22 * 60
    elif km < 80:
        m = 15 + road / 40 * 60
    else:
        m = 25 + road / 160 * 60
    return {"min": round(m * 1.2), "summary": f"Public transit, {km:.1f} km straight-line (estimate, +20%)",
            "mode": "transit", "est": True}


def heuristic_last_train(o, hotel, day):
    """No timetable source without the Routes API: city last trains are ~00:00-00:30,
    so aim to be back by 00:15 (Hakone/rural: 20:30)."""
    rural = 35.1 < hotel[0] < 35.35 and 138.9 < hotel[1] < 139.15
    arrive_by = dt.datetime.fromisoformat(day).replace(tzinfo=JST) + (
        dt.timedelta(hours=20, minutes=30) if rural else dt.timedelta(days=1, minutes=15))
    leave = arrive_by - dt.timedelta(minutes=heuristic_travel(o, hotel)["min"])
    return {"leave": leave.isoformat(), "est": True}


# -------------------------------------------------------------------- engine
REGIONS = {
    "tokyo": (35.45, 35.95, 139.4, 140.45),   # incl. Narita
    "kansai": (34.4, 35.2, 135.2, 136.0),
    "hakone": (35.1, 35.35, 138.9, 139.2),
}


def region_of(ll):
    if not ll:
        return None
    for k, (a, b, c, d) in REGIONS.items():
        if a <= ll[0] <= b and c <= ll[1] <= d:
            return k
    return None


WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "fog", 51: "drizzle",
       53: "drizzle", 55: "drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 71: "snow", 73: "snow",
       75: "heavy snow", 80: "showers", 81: "showers", 82: "heavy showers", 95: "thunderstorms"}


# ------------------------------------------------------------------- which lines we actually ride
# Each allowed line: (label, operator id used by the feeds, regex on the feed's line key/name/text or None = any line
# of that operator). A disruption alerts ONLY if it matches a line allowed for that day; everything else is
# logged as "disruption_suppressed".
LINES = {
    "Tokyo Metro": ("TokyoMetro", None),
    "Toei": ("Toei", None),
    "JR Yamanote": ("JR-East", r"Yamanote|山手"),
    "JR Chuo": ("JR-East", r"Chuo|中央"),
    "Keisei": ("Keisei", None),
    "Yurikamome": ("Yurikamome", None),
    "JR Tokaido Shinkansen": ("JR-Central", None),
    "JR Nara line": ("JR-West", r"^nara$|奈良線"),
    "JR Sagano line": ("JR-West", r"^sagano$|嵯峨野線"),
    "Kyoto city subway": ("KyotoSubway", None),
    "Kintetsu Kyoto line": ("Kintetsu", r"京都線|Kyoto Line"),
    "Osaka Metro Midosuji": ("OsakaMetro", r"御堂筋|Midosuji"),
    "JR Special Rapid Kyoto-Osaka": ("JR-West", r"^kyoto$|JR京都線"),
    "JR Kobe line (Himeji)": ("JR-West", r"^kobesanyo$|JR神戸線"),
    "Hakone Tozan": ("Hakone", r"登山電車|登山鉄道|登山ケーブル|Tozan"),
    "Hakone Ropeway": ("Hakone", r"ロープウェイ|Ropeway"),
    "Fujikyu buses": ("Fujikyu", None),
    "Highway bus": ("HighwayBus", None),
    "Keisei Access Express": ("Keisei", r"アクセス特急|Access Express|成田スカイアクセス|Sky ?Access"),
}
CITY_LINES = {
    "tokyo": ["Tokyo Metro", "Toei", "JR Yamanote", "JR Chuo", "Keisei", "Yurikamome"],
    "kyoto": ["JR Nara line", "JR Sagano line", "Kyoto city subway"],
    "osaka": ["Osaka Metro Midosuji", "JR Special Rapid Kyoto-Osaka", "JR Kobe line (Himeji)"],
}
DAY_LINES = {  # date-specific additions
    "2026-04-04": ["JR Tokaido Shinkansen"],
    "2026-04-07": ["Kintetsu Kyoto line"],
    "2026-04-11": ["Fujikyu buses", "Highway bus"],
    "2026-04-13": ["Keisei Access Express"],
}
DAY_ONLY = {  # days whose list is exactly this (no city lists added)
    "2026-04-10": ["Osaka Metro Midosuji", "JR Tokaido Shinkansen", "Hakone Tozan", "Hakone Ropeway"],
}


def city_of(ll):
    """tokyo / kyoto / osaka (Kyoto vs Osaka split by latitude inside the Kansai box)."""
    r = region_of(ll)
    if r == "kansai":
        if ll[0] >= 34.85:
            return "kyoto"
        if ll[1] < 135.62:
            return "osaka"
        return None  # Nara etc.: only via date-specific lines
    return r if r == "tokyo" else None


def line_matches(label, d):
    op, rx = LINES[label]
    if d.get("op") != op:
        return False
    if rx is None:
        return True
    return any(re.search(rx, str(d.get(k) or ""), re.I) for k in ("key", "line", "text"))  # each field on its own


class Engine:
    def __init__(self, ctx, store, elog, geo, publisher):
        self.ctx, self.store, self.elog, self.geo, self.pub = ctx, store, elog, geo, publisher
        self.rows = []
        self.last_poll = {}
        self.hist = []  # recent (ts, ll) for speed

    def speed_kmh(self):
        if len(self.hist) < 2 or self.hist[-1][0] - self.hist[0][0] < 300:
            return 0.0
        (t0, a), (t1, b) = self.hist[0], self.hist[-1]
        return hav_km(a, b) / ((t1 - t0) / 3600)

    # -- helpers
    def ll(self, r):
        return self.geo.lookup(r["place"]) if r.get("place") else None

    def hotel_for(self, day):
        hs = [r for r in self.rows if r["type"] == "hotel" and r["date"] <= day]
        return max(hs, key=lambda r: r["date"]) if hs else None

    def due(self, name, every_s, now):
        last = self.last_poll.get(name, 0)
        if now.timestamp() - last >= every_s:
            self.last_poll[name] = now.timestamp()
            return True
        return False

    def is_quiet(self, now, prio=2):
        t = now.time()
        early = now.date().isoformat() in CFG["early_dates"] and prio == 1
        end = dt.time(5, 30) if early else dt.time(6, 30)
        return t >= dt.time(23, 0) or t < end

    def subj_closed(self, s, now):
        st = self.store.subj(s)
        if st["status"] in ("done", "skip", "dropped"):
            return True
        return st["until"] and now.timestamp() < st["until"]  # snoozed

    def day_lines(self, day, here=None):
        """The lines we actually use that day: cities from that day's rows, the hotel and where we are now,
        plus date-specific lines. Returns (sorted labels, cities)."""
        if day in DAY_ONLY:
            return sorted(DAY_ONLY[day]), set()
        rows = [r for r in self.rows if r["date"] == day]
        h = self.hotel_for(day)
        lls = [self.ll(r) for r in rows] + ([self.ll(h)] if h else []) + ([here] if here else [])
        cities = {city_of(x) for x in lls if x} - {None}
        labels = set(DAY_LINES.get(day, []))
        for c in cities:
            labels |= set(CITY_LINES[c])
        return sorted(labels), cities

    def day_ops(self, day):
        rows = [r for r in self.rows if r["date"] == day]
        h = self.hotel_for(day)
        lls = [self.ll(r) for r in rows] + ([self.ll(h)] if h else [])
        regs = {region_of(x) for x in lls if x}
        text = " ".join(r["title"] + " " + r["place"] + " " + r["note"] for r in rows).lower()
        ops = set()
        if "tokyo" in regs:
            ops |= {"JR-East", "TokyoMetro", "Toei"}
            if re.search(r"yurikamome|toyosu|odaiba", text):
                ops.add("Yurikamome")
        if "kansai" in regs:
            ops.add("JR-West")
            if "nara" in text:
                ops.add("Kintetsu")
        if "hakone" in regs or "hakone" in text:
            ops |= {"Hakone", "Odakyu"}
        if re.search(r"shinkansen|nozomi|hikari|kodama", text):
            ops.add("JR-Central")
        trains = set(re.findall(r"(?:nozomi|hikari|kodama)\s*(\d+)", text))
        return sorted(ops), trains

    # -- the gate every alert goes through
    def emit(self, now, key, kind, title, body, prio=2, subject=None, bypass_quiet=False):
        if self.store.was_sent(key):
            return False
        day = now.date().isoformat()
        why = None
        if self.store.get("paused"):
            why = "paused"
        elif self.is_quiet(now, prio) and not bypass_quiet:
            self.elog.write(now, "held_quiet_hours", key=key, title=title)
            return False  # not recorded; may still go out later if still relevant
        else:
            n = self.store.count_today(day)
            essential = kind in ("lasttrain", "safety")  # never blocked by the daily limit
            if not essential and (n >= CFG["hard_cap"] or (prio >= 2 and n >= CFG["soft_cap"])):
                why = f"daily cap ({n} sent)"
        if why:
            self.store.record(key, now.timestamp(), day, prio, kind, subject, title, body, "suppressed")
            self.elog.write(now, "suppressed", key=key, reason=why, title=title)
            return False
        ok = self.pub.send(key, title, body, prio=prio, now=now)
        self.store.record(key, now.timestamp(), day, prio, kind, subject, title, body, "sent" if ok else "failed")
        self.elog.write(now, "sent" if ok else "send_failed", key=key, kind=kind, title=title, body=body)
        return ok

    # -- main tick
    def tick(self):
        now = self.ctx.now()
        day = now.date().isoformat()
        if not (CFG["trip_start"] <= day <= CFG["trip_end"]):
            return
        self.process_snoozes(now)
        loc = self.ctx.location()
        here = None
        if loc and now.timestamp() - loc["ts"] <= 6 * 3600:
            here = loc["ll"]
            if not self.hist or self.hist[-1][0] != loc["ts"]:
                self.hist.append((loc["ts"], here))
            self.hist = [h for h in self.hist if now.timestamp() - h[0] <= 900]
        todays = [r for r in self.rows if r["date"] == day]
        self.watchdog(now, day, loc)

        # arrival: auto-done events / closes, and tips
        if here:
            for r in self.rows:
                ll = self.ll(r)
                if not ll or hav_km(here, ll) > 0.3:
                    continue
                if r["type"] in ("event", "closes") and r["date"] == day and r["time"]:
                    if self.store.subj(r["id"])["status"] == "open":
                        self.store.set_subj(r["id"], status="done")
                        self.elog.write(now, "auto_done", row=r["title"])
                if r["type"] == "souvenir" and not self.subj_closed(r["id"], now):
                    self.emit(now, f"souv:{r['id']}", "souvenir", f"🎁 Souvenir here: {r['title']}",
                              (r["note"] or "On your shopping list.") + "\nTap Done once bought.", prio=2, subject=r["id"])
                if r["type"] == "tip" or (r["type"] == "event" and not r["time"]):
                    if r["date"] <= day and not self.subj_closed(r["id"], now):
                        self.emit(now, f"tip:{r['id']}", "tip", f"📍 {r['title']}",
                                  r["note"] or "You're here.", prio=2, subject=r["id"])

        self.morning(now, day, todays, here)
        self.timed(now, day, todays, here)
        if here:
            self.last_train(now, here)
            self.rain(now, day, here)
        self.disruptions(now, day, here)
        self.ropeway(now, day)
        self.safety(now, here, todays)
        self.fuji(now, day, todays, here)
        self.eat_nearby(now, day, todays, here)
        self.queue_escape(now, day, todays, here, loc if here else None)
        self.checkout(now, day, todays, here)

    def watchdog(self, now, day, loc):
        """Tell us when the phone's location feed looks broken, or the battery is low."""
        if not (dt.time(11, 0) <= now.time() < dt.time(21, 0)):  # phones stay quiet overnight in the hotel
            return
        age_h = (now.timestamp() - loc["ts"]) / 3600 if loc else 99
        AIRPORTS = [(42.3656, -71.0096), (22.308, 113.918), (35.772, 140.393), (35.549, 139.780), (34.434, 135.244),
                    (14.509, 121.019), (47.450, -122.309)]  # Logan, HKG, Narita, Haneda, Kansai, Manila, Seattle
        flying = loc and any(hav_km(loc["ll"], a) < 6 for a in AIRPORTS)  # last seen at an airport: probably in the air
        if age_h >= 3 and not (flying and age_h < 20):
            last = dt.datetime.fromtimestamp(loc["ts"], JST).strftime("%a %H:%M") if loc else "never"
            self.emit(now, f"stale:{day}", "watchdog", "📍 Location not updating",
                      f"No location from your phone since {last}. If you've been in one place, ignore this. "
                      "Otherwise open OwnTracks and check Tailscale is on — leave-now, rain and arrival alerts need it.",
                      prio=2, subject=f"stale:{day}")
        elif loc and loc.get("battery") is not None and loc["battery"] < 20 and not loc.get("charging"):
            self.emit(now, f"battery:{day}", "watchdog", f"🔋 Phone at {loc['battery']}%",
                      "Time for the power bank — location alerts stop if the phone dies.", prio=2, subject=f"battery:{day}")

    # ---------------------------------------------------------- trip extras
    PREFS = [((35.69, 139.69), "130000"), ((35.77, 140.39), "120000"), ((35.23, 139.05), "140000"),
             ((35.50, 138.77), "190000"), ((35.00, 138.40), "220000"), ((35.17, 136.90), "230000"),
             ((35.00, 136.00), "250000"), ((35.01, 135.76), "260000"), ((34.69, 135.50), "270000"),
             ((34.68, 135.83), "290000")]
    WARN = {"02": "Blizzard warning", "03": "Heavy rain warning", "04": "Flood warning", "05": "Storm warning",
            "06": "Heavy snow warning", "07": "High wave warning", "08": "Storm surge warning",
            "32": "EMERGENCY: blizzard", "33": "EMERGENCY: heavy rain", "35": "EMERGENCY: storm",
            "36": "EMERGENCY: heavy snow", "37": "EMERGENCY: high waves", "38": "EMERGENCY: storm surge"}
    SHINDO = ["1", "2", "3", "4", "5-", "5+", "6-", "6+", "7"]

    def pref_code(self, ll):
        return min(self.PREFS, key=lambda p: hav_km(ll, p[0]))[1] if ll else None

    def safety(self, now, here, todays):
        """Earthquakes, tsunami and weather warnings from the Japan Meteorological Agency."""
        if not self.due("jma", 300, now):
            return
        lls = [here] if here else [self.ll(r) for r in todays if self.ll(r)][:1]
        pref = self.pref_code(lls[0]) if lls else None
        if not pref:
            return
        try:
            for q in self.ctx.jma("quake")[:15]:
                at = dt.datetime.fromisoformat(q["at"])
                if now - at > dt.timedelta(minutes=30):
                    continue
                mine = [i for i in q.get("int", []) if i.get("code") == pref[:2]]
                if not mine:
                    continue
                mx = mine[0].get("maxi", "1")
                if self.SHINDO.index(mx) < 3:  # below shindo 4: you'd barely notice
                    continue
                big = self.SHINDO.index(mx) >= 4
                self.emit(now, f"quake:{q['eid']}", "safety", f"{'🚨' if big else '⚠️'} Earthquake: shindo {mx} in your area",
                          f"{q.get('en_anm') or q.get('anm')} · M{q.get('mag')} at {at.strftime('%H:%M')}.\n"
                          "Trains may stop for safety checks. Follow staff instructions; check NHK World for updates.",
                          prio=1, subject="quake", bypass_quiet=big)
            for t in self.ctx.jma("tsunami")[:5]:
                rdt = dt.datetime.fromisoformat(t["rdt"])
                if now - rdt < dt.timedelta(minutes=60) and re.search("津波警報|大津波", t.get("ttl", "")):
                    self.emit(now, f"tsunami:{t.get('eid', t['rdt'])}", "safety", "🚨 TSUNAMI WARNING",
                              "Move away from the coast and up to high ground now. Follow local announcements.",
                              prio=1, subject="tsunami", bypass_quiet=True)
            w = self.ctx.jma("warning", pref)
            active = set()
            for at_ in w.get("areaTypes", [])[:1]:
                for a in at_.get("areas", []):
                    for x in a.get("warnings", []):
                        if x.get("code") in self.WARN and x.get("status") in ("発表", "継続"):
                            active.add(x["code"])
            for code in sorted(active):
                special = code.startswith("3")
                self.emit(now, f"warn:{now.date()}:{pref}:{code}", "safety",
                          f"{'🚨' if special else '⚠️'} {self.WARN[code]} for your area",
                          "Official JMA warning. Expect delays or suspended trains; consider indoor plans."
                          + ("\nThis is the highest level - follow evacuation advice." if special else ""),
                          prio=1, subject=f"warn:{code}", bypass_quiet=special)
        except Exception as e:
            log.warning("jma: %s", e)

    def fuji(self, now, day, todays, here):
        """'Look out the window' on Shinkansen days, from the sheet note's Fuji window."""
        for r in todays:
            m = re.search(r"Fuji\s*~?\s*(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})", r["note"] or "")
            if not m:
                continue
            seat = re.search(r"from seat\s+([A-E])", r["note"] or "")
            h, mi = map(int, m.group(1).split(":"))
            start = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            near = here and 8 < hav_km(here, (35.1425, 138.6633)) < 45 and self.speed_kmh() > 100
            if not (start - dt.timedelta(minutes=6) <= now < start + dt.timedelta(minutes=10) or (near and now < start + dt.timedelta(minutes=20))):
                continue
            side = {"D": "right", "E": "right", "A": "left", "B": "left", "C": "left"}.get(seat.group(1) if seat else "", "")
            try:
                cc = self.ctx.fuji_clouds(start)
                vis = ("clear skies — great chance!" if cc < 30 else "some cloud — fingers crossed." if cc < 70
                       else "heavy cloud — it may hide.")
                vis = f"Clouds over Fuji ~{cc}%: {vis}"
            except Exception:
                vis = ""
            self.emit(now, f"fuji:{r['id']}", "fuji", "🗻 Fuji coming up in a few minutes",
                      f"Look out the {side + ' ' if side else ''}window" + (f" (seat {seat.group(1)})" if seat else "")
                      + f" around {m.group(1)}–{m.group(2)}.\n{vis}", prio=1, subject=f"fuji:{r['id']}")

    SPECIALITY = {  # (area test, OSM cuisine regex, line)
        "osaka": (lambda ll: ll[0] < 34.76 and ll[1] < 135.6, "takoyaki|okonomiyaki|kushikatsu|kushiage",
                  "Osaka is famous for takoyaki, okonomiyaki and kushikatsu."),
        "nara": (lambda ll: ll[0] < 34.75 and ll[1] > 135.75, "kakinoha|sushi|udon|soba|noodle",
                 "Nara's speciality is kakinoha-zushi (sushi wrapped in persimmon leaf)."),
        "kyoto": (lambda ll: 34.9 < ll[0] < 35.1 and 135.6 < ll[1] < 135.85, "tofu|yudofu|soba|udon|kaiseki|wagashi",
                  "Kyoto is known for yudofu (hot tofu), yuba, soba and wagashi sweets."),
        "hakone": (lambda ll: 35.1 < ll[0] < 35.35 and 138.9 < ll[1] < 139.2, "soba|tofu|udon",
                   "Hakone is great for soba; try kuro-tamago (black eggs) at Owakudani."),
        "tokyo": (lambda ll: 35.5 < ll[0] < 35.85 and 139.5 < ll[1] < 139.95, "monja|monjayaki|tempura|tonkatsu|soba|sushi",
                  "Tokyo classics: monjayaki, tempura, tonkatsu and edomae sushi."),
    }

    def eat_nearby(self, now, day, todays, here):
        t = now.time()
        if not here or not (dt.time(11, 30) <= t < dt.time(13, 30) or dt.time(17, 30) <= t < dt.time(19, 30)):
            return
        if self.store.was_sent(f"eat:{day}") or self.speed_kmh() > 8 or not self.due("eat", 600, now):
            return
        nxt = [row_dt(r) for r in todays if row_dt(r) and now < row_dt(r) < now + dt.timedelta(minutes=60)
               and r["type"] in ("event", "closes")]
        if nxt:
            return  # busy - don't distract
        for name, (inside, cuisines, line) in self.SPECIALITY.items():
            if not inside(here):
                continue
            hits = self.ctx.overpass(here, 450, [f'["amenity"~"restaurant|fast_food|cafe"]["cuisine"~"{cuisines}"]'], 3)
            if hits:
                h = hits[0]
                more = "".join(f"\n• {x['name']} ({x['tags'].get('cuisine', '').split(';')[0]}, {x['m']} m)" for x in hits[1:])
                self.emit(now, f"eat:{day}", "eat", f"🍡 Local food nearby: {h['name']}",
                          f"{h['tags'].get('cuisine', '').split(';')[0].replace('_', ' ')} · {h['m']} m away. {line}{more}",
                          prio=2, subject=f"eat:{day}")
            return

    def queue_escape(self, now, day, todays, here, loc):
        """Long queue? At mealtime, if we've stood ~still beside a restaurant for 25+ min (not at the hotel or a planned
        stop), suggest nearby places - same kind of food if we can tell - with walking times. Once per spot."""
        if not here or not loc:
            return
        ts = loc["ts"]
        d = getattr(self, "dwell", None)
        if not d or hav_km(d["ll"], here) > 0.08:  # moved: start a new dwell here
            self.dwell = {"ll": here, "since": ts}
            return
        t = now.time()
        if not (dt.time(11, 0) <= t < dt.time(14, 30) or dt.time(17, 0) <= t < dt.time(21, 0)):
            return
        # Phones stop reporting while standing still (battery saving), so silence after arriving IS the signal:
        # count from arrival to now, as long as the last point is here and within 3 hours.
        if now.timestamp() - ts > 3 * 3600 or now.timestamp() - d["since"] < 25 * 60:
            return
        key = f"qesc:{day}:{round(d['ll'][0], 3)},{round(d['ll'][1], 3)}"
        if self.store.was_sent(key) or not self.due("qesc", 300, now):
            return
        h = self.hotel_for(day)
        if h and self.ll(h) and hav_km(here, self.ll(h)) < 0.2:
            return  # at the hotel
        for r in todays:  # a planned stop (tea ceremony, a booked dinner) isn't a queue
            if self.ll(r) and hav_km(here, self.ll(r)) < 0.15:
                return
        try:
            at = self.ctx.overpass(here, 45, ['["amenity"~"restaurant|fast_food"]'], 3)
        except Exception:
            return
        if not at:
            return  # not beside a restaurant (or the lookup failed: the next check tries again)
        q = at[0]
        if q["tags"].get("brand") or q["tags"].get("brand:wikidata"):
            return  # chains (KFC, Ootoya...): long queues are rare there, and in busy streets they're often just nearest
        try:
            if self.ctx.overpass(here, 400, ['["aeroway"~"terminal|aerodrome"]'], 1):
                return  # at an airport
        except Exception:
            pass
        parts = [x.strip() for x in (q["tags"].get("cuisine") or "").split(";") if x.strip()]
        generic = {"noodle", "japanese", "asian", "regional", "fast_food"}
        cuisine = next((x for x in parts if x not in generic), parts[0] if parts else "")  # "ramen", not "noodle"
        filt = [f'["amenity"~"restaurant|fast_food"]["cuisine"~"{cuisine}"]'] if cuisine else []
        alts = []
        try:
            if filt:
                alts = [x for x in self.ctx.overpass(here, 600, filt, 8) if x["name"] != q["name"] and x["m"] > 60]
            if len(alts) < 3:
                more = self.ctx.overpass(here, 450, ['["amenity"~"restaurant|fast_food"]["cuisine"]'], 12)
                alts += [x for x in more if x["name"] != q["name"] and x["m"] > 60 and x not in alts]
        except Exception:
            return
        if not alts:
            return
        mins = int((now.timestamp() - d["since"]) / 60)
        lines = "".join(f"\n• {x['name']} — {(x['tags'].get('cuisine') or 'food').split(';')[0].replace('_', ' ')}, "
                        f"{max(1, round(x['m'] / 80))} min walk" for x in alts[:3])
        self.emit(now, key, "queue", f"⏳ Waiting {mins} min at {q['name']}?",
                  f"If you're still in line, these are close by{(' (also ' + cuisine.replace('_', ' ') + ')') if cuisine and filt else ''}:"
                  f"{lines}\nTip: ask \"Dono kurai machimasu ka?\" (how long is the wait?). Already eating? Ignore this.",
                  prio=2, subject=key)

    def checkout(self, now, day, todays, here):
        prev = (now.date() - dt.timedelta(days=1)).isoformat()
        h_prev, h_now = self.hotel_for(prev), self.hotel_for(day)
        leaving = h_prev and (day == CFG["trip_end"] or (h_now and h_now["title"] != h_prev["title"]))
        if not leaving or self.store.was_sent(f"checkout:{day}"):
            return
        first = min([row_dt(r) for r in todays if row_dt(r) and r["type"] in ("event", "reminder")], default=None)
        at = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if first:
            at = min(at, first - dt.timedelta(minutes=45))
        if not (at <= now < at + dt.timedelta(minutes=60)):
            return
        hl = self.ll(h_prev)
        if here and hl and hav_km(here, hl) > 1.0:
            return  # already gone
        self.emit(now, f"checkout:{day}", "checkout", f"🧳 Checkout day: {h_prev['title'].split(' (')[0]}",
                  "Before you leave:\n☐ Passports\n☐ Phones, chargers, adapters, power bank\n☐ Allpa / suitcases\n"
                  "☐ Room safe, fridge, bathroom, under the bed\n☐ IC cards and tax-free receipts\n☐ Return the key card",
                  prio=1, subject=f"checkout:{day}")

    def indoor_near(self, here):
        try:
            hits = self.ctx.overpass(here, 900, ['["tourism"~"museum|gallery|aquarium"]', '["shop"~"department_store|mall"]'], 3)
        except Exception:
            return ""
        if not hits:
            return ""
        kind = lambda t: t.get("tourism") or t.get("shop", "").replace("_", " ")
        return "\nIndoor nearby: " + "; ".join(f"{h['name']} ({kind(h['tags'])}, {h['m']} m)" for h in hits)

    def morning(self, now, day, todays, here):
        at = dt.time(6, 15) if day in CFG["early_dates"] else dt.time(7, 0)
        start = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        if not (start <= now < start + dt.timedelta(minutes=45)) or self.store.was_sent(f"morning:{day}"):
            return
        timed = sorted([r for r in todays if r["time"] and r["type"] != "hotel"], key=lambda r: r["time"])
        lines = [f"{r['time']} {r['title']}" + (" (closes)" if r["type"] == "closes" else "") for r in timed]
        for r in todays:
            if not r["time"] and r["type"] in ("tip", "event") and not r["place"]:
                lines.append(f"• {r['title']}: {r['note']}")
            elif not r["time"] and r["type"] == "event":
                lines.append(f"• {r['title']} (no time set)")
        todo = [r["title"] for r in self.rows if r["type"] == "souvenir" and self.store.subj(r["id"])["status"] == "open"]
        if todo:
            lines.append("🎁 Still to buy: " + ", ".join(todo[:6]) + ("…" if len(todo) > 6 else ""))
        h = self.hotel_for(day)
        if h:
            lines.append(f"🏨 Tonight: {h['title']}")
        wl = None
        anchor = self.ll(h) if h else None
        for r in timed:  # weather where the day mostly happens: first timed place, else hotel
            if self.ll(r):
                anchor = self.ll(r)
                break
        try:
            if anchor:
                w = self.ctx.day_weather(anchor, day)
                wl = f"{WMO.get(w['code'], 'mixed')}, {w['tmin']:.0f}–{w['tmax']:.0f}°C, rain chance {w['pop']}%"
        except Exception as e:
            log.warning("weather: %s", e)
        body = (("☁️ " + wl + "\n") if wl else "") + ("\n".join(lines) if lines else "Nothing scheduled.")
        self.emit(now, f"morning:{day}", "morning", f"Good morning! {now.strftime('%a %b %-d')}", body, prio=1)

    def timed(self, now, day, todays, here):
        for r in todays:
            t = row_dt(r)
            if not t or now >= t:
                continue  # never alert for anything already past
            sid = r["id"]
            st = self.store.subj(sid)
            if r["type"] == "reminder" or (r["type"] == "tip" and not r["place"]):
                continue
            ll = self.ll(r)
            if r["type"] in ("event", "closes") and ll and here:
                if self.subj_closed(sid, now):
                    continue
                # 15 min after a leave-now: are we heading there?
                # check 15 min after the alert, but never before the leave-by time (+10 min) has passed
                if (st["info"].get("leave_ts") and not st["info"].get("checked")
                        and now.timestamp() >= max(st["info"]["leave_ts"] + 900, st["info"].get("leave_by", 0) + 600)):
                    d0, d1 = st["info"]["leave_km"], hav_km(here, ll)
                    if d1 > 0.3 and d1 >= d0 - max(0.2, 0.1 * d0):
                        self.store.set_subj(sid, status="dropped")
                        self.elog.write(now, "dropped", row=r["title"], reason=f"not heading there ({d0:.1f}→{d1:.1f} km)")
                        continue
                    info = dict(st["info"], checked=True)
                    self.store.set_subj(sid, info=info)
                km = hav_km(here, ll)
                if km > 60:  # still on the plane / Shinkansen / in another city: not a leave-now situation
                    continue
                if t - now > dt.timedelta(hours=4):
                    continue
                if r["type"] == "event" and re.match(r"leave\b", r["title"], re.I):
                    # "Leave X for Y" rows: the time is when to walk out the door
                    if t - dt.timedelta(minutes=15) <= now:
                        self.emit(now, f"leave:{sid}", "leave", f"🚶 {r['title']} at {r['time']}",
                                  f"In {max(1, round((t - now).total_seconds() / 60))} min. " + (r["note"] or ""),
                                  prio=1, subject=sid)
                elif r["type"] == "event":
                    if any(o is not r and re.match(r"leave\b", o["title"], re.I) and o["time"] and o["time"] < r["time"]
                           and self.ll(o) and hav_km(self.ll(o), ll) < 0.5 for o in todays):
                        continue  # a "Leave ... for <same place>" row already covers this trip
                    if self.speed_kmh() > 60:
                        continue  # on a fast train: already travelling, a leave-now makes no sense
                    self.leave_now(now, r, t, here, ll)
                else:
                    self.closing(now, r, t, here, ll)
        # reminders: exactly at their time (up to 10 min late after a restart)
        for r in todays:
            t = row_dt(r)
            if t and (r["type"] == "reminder" or (r["type"] == "tip" and not r["place"])):
                if t <= now < t + dt.timedelta(minutes=10) and not self.subj_closed(r["id"], now):
                    self.emit(now, f"rem:{r['id']}", "reminder", f"⏰ {r['title']}", r["note"] or r["title"],
                              prio=1, subject=r["id"])

    def leave_now(self, now, r, t, here, ll, snooze_n=0):
        tr = self.ctx.travel(here, ll, arrive=t)
        leave_by = t - dt.timedelta(minutes=tr["min"] + 10)
        if now < leave_by - dt.timedelta(minutes=15):
            return
        key = f"leave:{r['id']}" + (f":snz{snooze_n}" if snooze_n else "")
        late = (now - leave_by).total_seconds() / 60
        head = f"Leave now: {r['title']}" if late >= -2 else f"Leave by {hm(leave_by)}: {r['title']}"
        lines = [f"{r['time']} at {r['place']}.",
                 f"~{tr['min']} min ({tr['summary']}) + 10 min buffer."]
        if late > 2:
            lines.append(f"You're about {late:.0f} min behind.")
        if r["note"]:
            lines.append(r["note"])
        if self.emit(now, key, "leave", "🚶 " + head, "\n".join(lines), prio=1, subject=r["id"]):
            self.store.set_subj(r["id"], info={"leave_ts": now.timestamp(), "leave_km": hav_km(here, ll),
                                               "leave_by": leave_by.timestamp()})

    def closing(self, now, r, t, here, ll):
        if now < t - dt.timedelta(minutes=45):
            return
        tr = self.ctx.travel(here, ll, depart=now)
        eta = now + dt.timedelta(minutes=tr["min"])
        verdict = f"You'd get there ~{hm(eta)}" + (" — tight!" if eta > t - dt.timedelta(minutes=5) else ".")
        if eta > t:
            verdict = f"At ~{tr['min']} min away you probably won't make it."
        body = f"{r['title']} at {hm(t)}. {verdict}\n{tr['summary']}." + (f"\n{r['note']}" if r["note"] else "")
        if "ropeway" in r["title"].lower():
            st = self.store.get(f"checked:rope:{now.date().isoformat()}:12") or self.store.get(f"checked:rope:{now.date().isoformat()}:8") or ""
            if re.search(r"運休|見合わせ", st):
                body = f"⚠️ The ropeway was suspended at the last check ({st}).\n" + ALTERNATIVES["Ropeway"] + "\n" + body
        self.emit(now, f"close:{r['id']}", "closes", f"⏳ Closing soon: {r['title']}", body, prio=1, subject=r["id"])

    def last_train(self, now, here):
        t = now.time()
        if not (t >= dt.time(21, 30) or t < dt.time(2, 0)):
            return
        night = (now - dt.timedelta(hours=6)).date().isoformat()  # 00:30 still belongs to last night
        h = self.hotel_for(night)
        hll = self.ll(h) if h else None
        if not hll or hav_km(here, hll) <= 2.0 or self.subj_closed(f"lasttrain:{night}", now):
            return
        cache = self.store.get("lt_cache") or {}
        if (cache.get("night") != night or now.timestamp() - cache.get("ts", 0) > 600
                or hav_km(here, tuple(cache.get("from", here))) > 1.0):
            lt = self.ctx.last_train(here, hll, night)
            cache = {"night": night, "ts": now.timestamp(), "from": list(here), "lt": lt}
            self.store.put("lt_cache", cache)
        lt = cache.get("lt")
        if not lt:
            return
        leave = dt.datetime.fromisoformat(lt["leave"])
        est = " (estimate — no live timetable)" if lt.get("est") else ""
        tr = self.ctx.travel(here, hll, depart=now)
        if leave - dt.timedelta(minutes=15) <= now < leave:
            mins = 15
        elif leave - dt.timedelta(minutes=45) <= now < leave - dt.timedelta(minutes=15):
            mins = 45
        else:
            return
        self.emit(now, f"lt{mins}:{night}", "lasttrain",
                  f"🚇 Last train back in ~{max(1, round((leave - now).total_seconds() / 60))} min",
                  f"Leave by {hm(leave)}{est} to get back to {h['title']}.\n~{tr['min']} min: {tr['summary']}.",
                  prio=1, subject=f"lasttrain:{night}", bypass_quiet=True)

    def rain(self, now, day, here):
        if not (dt.time(7, 0) <= now.time() < dt.time(21, 0)) or not self.due("rain", 600, now):
            return
        if now.timestamp() - self.store.last_sent("rain") < 3 * 3600 or self.subj_closed(f"rain:{day}", now):
            return
        try:
            slots = self.ctx.rain_next30(here)
        except Exception as e:
            log.warning("rain: %s", e)
            return
        wet = [(t, mmh) for t, mmh in slots if mmh >= 0.5]
        if not wet:
            return
        n = (self.store.get(f"rain_n:{day}") or 0) + 1
        start, peak = wet[0][0], max(m for _, m in wet)
        when = "now" if start <= now + dt.timedelta(minutes=5) else f"around {hm(start)}"
        if self.emit(now, f"rain:{day}:{n}", "rain", "☔ Rain soon",
                     f"Rain expected {when} (up to {peak:.1f} mm/h). Grab the umbrella." + self.indoor_near(here),
                     prio=2, subject=f"rain:{day}"):
            self.store.put(f"rain_n:{day}", n)

    def disruptions(self, now, day, here=None, dry_run=False, extra=None):
        """Alert only on lines we use that day (see LINES / day_lines). Everything else is logged as suppressed.
        dry_run: don't send, return what would happen. extra: recorded disruptions to replay through the filter."""
        if not dry_run and (not self.due("trains", 300, now)
                            or not (dt.time(5, 30) <= now.time() or now.time() < dt.time(1, 0))):
            return
        labels, cities = self.day_lines(day, here)
        ops = sorted({LINES[l][0] for l in labels})
        _, our = self.day_ops(day)
        report = []
        items = list(extra or [])
        checked, no_feed = [], []
        for op in ops:
            if not hasattr(self.ctx, "trains"):
                break
            res = self.ctx.trains(op, our)
            if res is None:
                no_feed.append(op)
                continue
            checked.append(op)
            items += res
        for d in items:
            if d["state"] == "ok":
                continue
            hit = next((l for l in labels if line_matches(l, d)), None)
            h = hashlib.sha1((d["line"] + d["state"]).encode()).hexdigest()[:8]
            if not hit:
                sk = f"disr_supp:{day}:{d['op']}:{h}"
                if not dry_run and not self.store.get(sk):  # log each suppressed disruption once per day
                    self.store.put(sk, 1)
                    self.elog.write(now, "disruption_suppressed", op=d["op"], line=d["line"], state=d["state"],
                                    reason="not a line we use today", allowed=labels, text=d.get("text", "")[:160])
                report.append(("suppressed", d["op"], d["line"], d["state"]))
                continue
            report.append(("alert", d["op"], d["line"], d["state"], hit))
            if dry_run or self.subj_closed(f"disr:{day}:{d['op']}", now):
                continue
            alt = ALTERNATIVES.get(d.get("alt") or d["op"], "")
            word = "Suspended" if d["state"] == "suspended" else "Delays"
            self.emit(now, f"disr:{day}:{d['op']}:{h}", "disruption",
                      f"🚧 {word}: {d['line']}", f"{d['text']}\nAlternative: {alt}",
                      prio=1 if d["state"] == "suspended" or "Train" in d["line"] else 2,
                      subject=f"disr:{day}:{d['op']}")
        return {"day": day, "cities": sorted(cities), "lines": labels, "fetched": checked, "no_feed": no_feed,
                "report": report}

    def ropeway(self, now, day):
        if day != "2026-04-10":
            return
        for hh in (8, 12):
            start = now.replace(hour=hh, minute=0, second=0, microsecond=0)
            if not (start <= now < start + dt.timedelta(minutes=30)):
                continue
            k = f"rope:{day}:{hh}"
            if self.store.get("checked:" + k):
                continue
            st = self.ctx.ropeway_status()
            if st is None:
                continue  # retry next minute within the window
            self.store.put("checked:" + k, st)
            self.elog.write(now, "ropeway_check", status=st)
            if re.search(r"運休|見合わせ", st):
                maybe = "may be suspended" if "場合" in st else "is suspended"
                self.emit(now, k, "ropeway", f"🚡 Hakone Ropeway {maybe}",
                          f"Official status: {st}\nAlternative: {ALTERNATIVES['Ropeway']}", prio=1, subject=f"rope:{day}")

    # -- button handling
    def action(self, key, act, now):
        a = self.store.alert(key)
        if not a:
            return False
        subject = a["subject"] or key
        if act in ("done", "skip"):
            self.store.set_subj(subject, status=act)
        elif act == "snooze":
            info = self.store.subj(subject)["info"]
            n = info.get("snoozes", 0) + 1
            self.store.set_subj(subject, until=now.timestamp() + 900,
                                info=dict(info, snoozes=n, snooze_key=key))
            pend = self.store.get("snoozes") or []
            pend.append({"key": key, "due": now.timestamp() + 900, "n": n})
            self.store.put("snoozes", pend)
        else:
            return False
        self.elog.write(now, "button", key=key, action=act, title=a["title"])
        return True

    def process_snoozes(self, now):
        pend = self.store.get("snoozes") or []
        keep = []
        for p in pend:
            if now.timestamp() < p["due"]:
                keep.append(p)
                continue
            a = self.store.alert(p["key"])
            if not a:
                continue
            subj = a["subject"] or a["key"]
            if self.store.subj(subj)["status"] in ("done", "skip", "dropped"):
                continue
            row = next((r for r in self.rows if r["id"] == subj), None)
            t = row_dt(row) if row else None
            if row and row["type"] in ("event", "closes") and t and now >= t:
                continue  # its time has passed
            title = a["title"] if a["title"].startswith("⏰") else "⏰ " + a["title"]
            self.emit(now, f"{p['key']}:snz{p['n']}", a["kind"], title + " (snoozed)", a["body"], prio=1, subject=subj)
        self.store.put("snoozes", keep)


# ---------------------------------------------------------------- publishing
def sign(key, act):
    return hmac.new(secret("action_secret", "dev").encode(), f"{key}|{act}".encode(), hashlib.sha256).hexdigest()[:20]


def page_token():
    return hmac.new(secret("action_secret", "dev").encode(), b"page", hashlib.sha256).hexdigest()[:20]


class NtfyPublisher:
    def send(self, key, title, body, prio=2, now=None, buttons=True):
        msg = {"topic": CFG["ntfy_topic"], "title": title, "message": body,
               "priority": 4 if prio == 1 else 3}
        if buttons and CFG["public_base"]:
            def act(label, a):
                q = urllib.parse.urlencode({"k": key, "a": a, "s": sign(key, a)})
                return {"action": "http", "label": label, "url": f"{CFG['public_base']}/copilot/act?{q}",
                        "method": "POST", "clear": a != "snooze"}
            msg["actions"] = [act("Done", "done"), act("Skip", "skip"), act("Snooze 15 min", "snooze")]
        try:
            r = requests.post(CFG["ntfy_url"], json=msg, timeout=20)
            r.raise_for_status()
            return True
        except Exception as e:
            log.error("ntfy publish failed: %s", e)
            return False


class PrintPublisher:
    def __init__(self):
        self.out = []

    def send(self, key, title, body, prio=2, now=None, buttons=True):
        self.out.append((now, key, title, body))
        star = "!" if prio == 1 else " "
        print(f"\n[{hm(now)}]{star} {title}   <{key}>")
        for line in body.splitlines():
            print(f"         {line}")
        return True


# ------------------------------------------------------------------- sheet
class Sheet:
    def __init__(self, store):
        self.store = store
        self.creds = None

    def fetch(self):
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
        if not self.creds:
            self.creds = service_account.Credentials.from_service_account_file(
                os.path.join(SECRETS, "google_sa.json"),
                scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
        if not self.creds.valid:
            self.creds.refresh(Request())
        rng = urllib.parse.quote(f"{CFG['sheet_tab']}!A1:G500")
        r = requests.get(f"https://sheets.googleapis.com/v4/spreadsheets/{CFG['sheet_id']}/values/{rng}",
                         headers={"Authorization": f"Bearer {self.creds.token}"}, timeout=30)
        r.raise_for_status()
        return r.json().get("values", [])

    def rows(self, elog, now):
        try:
            values = self.fetch()
            self.store.put("sheet_cache", {"ts": now.timestamp(), "values": values})
            if self.store.get("sheet_error"):
                elog.write(now, "sheet_ok")
            self.store.put("sheet_error", None)
        except Exception as e:
            err = str(e)[:200]
            if self.store.get("sheet_error") != err:
                elog.write(now, "sheet_error", error=err)
            self.store.put("sheet_error", err)
            cache = self.store.get("sheet_cache")
            if not cache:
                try:
                    with open(os.path.join(DATA, "sheet_seed.json")) as f:
                        cache = {"ts": 0, "values": json.load(f)}
                except OSError:
                    return []
            values = cache["values"]
        return parse_rows(values)


# ------------------------------------------------------------------- web
def make_handler(engine, store, elog):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _q(self):
            u = urllib.parse.urlparse(self.path)
            path = u.path[len("/copilot"):] if u.path.startswith("/copilot") else u.path
            return path, dict(urllib.parse.parse_qsl(u.query))

        def _send(self, code, text, ctype="text/plain; charset=utf-8"):
            b = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_POST(self):
            path, q = self._q()
            if path == "/act":
                k, a, s = q.get("k", ""), q.get("a", ""), q.get("s", "")
                if not hmac.compare_digest(s, sign(k, a)):
                    return self._send(403, "bad signature")
                ok = engine.action(k, a, dt.datetime.now(JST))
                return self._send(200 if ok else 404, "ok" if ok else "unknown alert")
            return self._send(404, "not found")

        def do_GET(self):
            path, q = self._q()
            if path in ("/pause", "/resume", "/status", "/log"):
                if not hmac.compare_digest(q.get("t", ""), page_token()):
                    return self._send(403, "forbidden")
                now = dt.datetime.now(JST)
                if path == "/pause":
                    store.put("paused", True)
                    elog.write(now, "paused", via="web")
                elif path == "/resume":
                    store.put("paused", False)
                    elog.write(now, "resumed", via="web")
                if path == "/log":
                    return self._send(200, tail_log(200))
                return self._send(200, status_text(store))
            if path == "/health":
                return self._send(200, "ok")
            if path == "/day":
                if not hmac.compare_digest(q.get("t", ""), page_token()):
                    return self._send(403, "forbidden")
                d = q.get("d", dt.datetime.now(JST).date().isoformat())
                evs = []
                try:
                    for ln in open(os.path.join(DATA, "events.jsonl")):
                        x = json.loads(ln)
                        if x["ts"].startswith(d) and x["event"] in ("sent", "button", "auto_done", "dropped") and x.get("kind") != "test":
                            evs.append({k: x.get(k) for k in ("ts", "event", "title", "row", "action", "kind")})
                except OSError:
                    pass
                h = engine.hotel_for(d)
                out = {"date": d, "rows": [r for r in engine.rows if r["date"] == d],
                       "hotel": h["title"] if h else None, "events": evs}
                return self._send(200, json.dumps(out, ensure_ascii=False), "application/json")
            if path in ("", "/"):
                if not hmac.compare_digest(q.get("t", ""), page_token()):
                    return self._send(403, "forbidden")
                return self._send(200, dashboard(engine, store), "text/html; charset=utf-8")
            return self._send(404, "not found")
    return H


def dashboard(engine, store):
    e = html.escape
    now = dt.datetime.now(JST)
    day = now.date().isoformat()
    tok = page_token()
    paused = store.get("paused")
    c = store.get("sheet_cache") or {}
    sheet = dt.datetime.fromtimestamp(c["ts"], JST).strftime("%b %-d %H:%M JST") if c.get("ts") else "using saved copy"
    err = store.get("sheet_error")
    upcoming = [r for r in engine.rows if r["date"] >= day and r["type"] != "hotel"]
    days = {}
    for r in sorted(upcoming, key=lambda r: (r["date"], r["time"] or "99")):
        days.setdefault(r["date"], []).append(r)
    plan = ""
    for d, rs in list(days.items())[:3]:
        h = engine.hotel_for(d)
        label = dt.date.fromisoformat(d).strftime("%a %b %-d") + (" · today" if d == day else "")
        items = "".join(
            f"<li><b>{e(r['time'] or '—')}</b> {e(r['title'])} <span class=k>{e(r['type'])}</span>"
            f"<span class=st>{e(store.subj(r['id'])['status']) if store.subj(r['id'])['status'] != 'open' else ''}</span></li>"
            for r in rs)
        plan += f"<h3>{e(label)}</h3><ul>{items}</ul>" + (f"<p class=d>🏨 {e(h['title'])}</p>" if h else "")
    try:
        lines = open(os.path.join(DATA, "events.jsonl")).read().splitlines()[-40:]
    except OSError:
        lines = []
    logrows = ""
    for ln in reversed(lines):
        d = json.loads(ln)
        if d["event"] in ("started",):
            continue
        what = d.get("title") or d.get("row") or d.get("error") or d.get("status") or ""
        extra = d.get("action") or d.get("reason") or ""
        logrows += (f"<tr><td>{e(d['ts'][5:16].replace('T', ' '))}</td><td class='ev {e(d['event'])}'>{e(d['event'])}</td>"
                    f"<td>{e(what)}</td><td>{e(str(extra))}</td></tr>")
    topic = CFG["ntfy_topic"]
    return f"""<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Trip Copilot</title><style>
body{{margin:0;background:#101418;color:#e8edf2;font:15px/1.45 system-ui,-apple-system,sans-serif;padding:24px 16px;max-width:900px;margin:auto}}
a{{color:#7cc4ff}}h1{{margin:0 0 4px}}h2{{font-size:17px;margin:26px 0 8px}}h3{{font-size:15px;margin:14px 0 4px;color:#c3c2b7}}
.card{{background:#ffffff0d;border:1px solid #ffffff14;border-radius:14px;padding:14px}}
.row{{display:flex;gap:10px;flex-wrap:wrap;align-items:center}}.pill{{padding:4px 10px;border-radius:99px;font-weight:600}}
.on{{background:#0ca30c33;color:#5fe35f}}.off{{background:#fab21933;color:#fab219}}
.btn{{padding:8px 14px;border-radius:10px;background:#ffffff1a;color:#e8edf2;text-decoration:none;border:1px solid #ffffff22}}
ul{{margin:0;padding-left:18px}}.k{{color:#8a97a5;font-size:12px;margin-left:6px}}.st{{color:#5fe35f;font-size:12px;margin-left:6px}}
.d{{color:#8a97a5;font-size:13px;margin:4px 0}}table{{width:100%;border-collapse:collapse;font-size:13px}}
td{{padding:4px 6px;border-top:1px solid #ffffff10;vertical-align:top}}.ev.sent{{color:#5fe35f}}.ev.button{{color:#7cc4ff}}
.ev.suppressed,.ev.dropped,.ev.sheet_error,.ev.error,.ev.send_failed{{color:#fab219}}
</style></head><body>
<h1>🧭 Trip Copilot</h1><div class=d>Japan · a two-week trip · {e(now.strftime('%a %b %-d %H:%M JST'))}</div>
<div class="card row" style="margin-top:14px">
<span class="pill {'off' if paused else 'on'}">{'Paused' if paused else 'Active'}</span>
<a class=btn href="/copilot/{'resume' if paused else 'pause'}?t={tok}" onclick="return go(this)">{'▶ Resume alerts' if paused else '⏸ Pause all alerts'}</a>
<a class=btn href="/{e(topic)}">🔔 Open alert feed</a>
<span class=d>Sent today: {store.count_today(day)} · Sheet read: {e(sheet)}{(' · ⚠️ ' + e(err[:80])) if err else ''}</span></div>
<h2>Coming up</h2><div class=card>{plan or '<p class=d>Nothing upcoming.</p>'}</div>
<h2>Recent activity</h2><div class=card><table>{logrows or '<tr><td>No activity yet.</td></tr>'}</table></div>
<script>function go(a){{fetch(a.href).then(()=>location.reload());return false}}</script>
</body></html>"""


def status_text(store):
    c = store.get("sheet_cache") or {}
    ts = dt.datetime.fromtimestamp(c.get("ts", 0), JST).strftime("%Y-%m-%d %H:%M") if c.get("ts") else "never (using seed copy)"
    return (f"Trip Copilot: {'PAUSED' if store.get('paused') else 'ACTIVE'}\n"
            f"Sheet last read: {ts}\nSheet error: {store.get('sheet_error') or 'none'}\n"
            f"Alerts sent today: {store.count_today(dt.datetime.now(JST).date().isoformat())}\n")


def tail_log(n=60, all_=False):
    p = os.path.join(DATA, "events.jsonl")
    try:
        lines = open(p).read().splitlines()
    except OSError:
        return "(no log yet)"
    out = []
    for ln in lines if all_ else lines[-n:]:
        d = json.loads(ln)
        extra = d.get("title") or d.get("row") or d.get("error") or d.get("status") or ""
        more = " ".join(f"{k}={v}" for k, v in d.items() if k in ("action", "reason", "key"))
        out.append(f"{d['ts'][:16].replace('T', ' ')}  {d['event']:<16} {extra}  {more}")
    return "\n".join(out)


# ------------------------------------------------------------------- main
def run_live():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = Store(os.path.join(DATA, "state.db"))
    elog = EventLog(os.path.join(DATA, "events.jsonl"))
    live = Live(store)
    geo = Geocoder(os.path.join(DATA, "geocache.json"), live.maps_key)
    eng = Engine(live, store, elog, geo, NtfyPublisher())
    sheet = Sheet(store)
    srv = ThreadingHTTPServer(("127.0.0.1", CFG["listen_port"]), make_handler(eng, store, elog))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    elog.write(live.now(), "started")
    last_sheet = 0
    while True:
        now = live.now()
        try:
            if now.timestamp() - last_sheet >= 600 or not eng.rows:
                eng.rows = sheet.rows(elog, now)
                last_sheet = now.timestamp()
                for r in eng.rows:  # geocode every place once (cached)
                    geo.lookup(r["place"])
            eng.tick()
        except Exception as e:
            log.exception("tick failed")
            elog.write(now, "error", error=str(e)[:300])
        time.sleep(30)


class Sim:
    """Replays a day: simulated clock + locations; scripted rain/train events."""

    def __init__(self, scen):
        self.s = scen
        self.day = scen["date"]
        self.t = None
        self.pts = [(self.at(p[0]), (p[1], p[2])) for p in scen["path"]]

    def at(self, hhmm):
        h, m = map(int, hhmm.split(":"))
        base = dt.datetime.fromisoformat(self.day).replace(tzinfo=JST)
        return base + dt.timedelta(days=1 if h < 4 else 0, hours=h, minutes=m)

    def now(self):
        return self.t

    def location(self):
        pts = self.pts
        if self.t <= pts[0][0]:
            ll = pts[0][1]
        elif self.t >= pts[-1][0]:
            ll = pts[-1][1]
        else:
            for (t0, a), (t1, b) in zip(pts, pts[1:]):
                if t0 <= self.t <= t1:
                    f = (self.t - t0) / (t1 - t0) if t1 > t0 else 0
                    ll = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
                    break
        return {"ll": ll, "ts": self.t.timestamp(), "who": "sim"}

    def travel(self, o, d, depart=None, arrive=None):
        return heuristic_travel(o, d)

    def last_train(self, o, hotel, day):
        return heuristic_last_train(o, hotel, day)

    def rain_next30(self, ll):
        out = []
        for a, b, mmh in self.s.get("rain", []):
            s, e = self.at(a), self.at(b)
            for k in (0, 15):
                slot = self.t + dt.timedelta(minutes=k)
                if s <= slot < e:
                    out.append((slot, mmh))
        return out

    def day_weather(self, ll, day):
        return self.s.get("weather", {"tmax": 15, "tmin": 7, "pop": 10, "code": 1})

    def trains(self, op, our):
        res = []
        for a, b, o, line, state, text in self.s.get("disruptions", []):
            if o == op and self.at(a) <= self.t < self.at(b):
                res.append({"op": o, "line": line, "state": state, "text": text,
                            "alt": "Ropeway" if "ロープウェイ" in line else None})
        return res

    def overpass(self, ll, radius, filters, limit=5):
        return [y for y in (dict(x, m=round(hav_km(ll, tuple(x["ll"])) * 1000)) for x in self.s.get("places", [])
                            if any(k in json.dumps(filters) for k in x.get("match", []))) if y["m"] <= radius][:limit]

    def jma(self, kind, code=None):
        if kind == "warning":
            return {"areaTypes": [{"areas": [{"warnings": [{"code": c, "status": "発表"} for a_, b_, c in self.s.get("warnings", [])
                                                         if self.at(a_) <= self.t < self.at(b_)]}]}]}
        if kind == "quake":
            return [dict(q, at=self.at(q["at"]).isoformat()) for q in self.s.get("quakes", []) if self.at(q["at"]) <= self.t]
        return []

    def fuji_clouds(self, when):
        return self.s.get("fuji_clouds", 25)

    def ropeway_status(self):
        for a, b, st in self.s.get("ropeway", []):
            if self.at(a) <= self.t < self.at(b):
                return st
        return "平常通り運行中"


def run_dry(path, taps=True):
    scen = json.load(open(path))
    sim = Sim(scen)
    store = Store(":memory:")
    elog = EventLog(None)
    geo = Geocoder(os.path.join(DATA, "geocache.json"), offline=True)
    pub = PrintPublisher()
    eng = Engine(sim, store, elog, geo, pub)
    try:
        values = (Store(os.path.join(DATA, "state.db")).get("sheet_cache") or {}).get("values")
    except Exception:
        values = None
    if not values:
        values = json.load(open(os.path.join(DATA, "sheet_seed.json")))
    eng.rows = parse_rows(values)
    taps = {k: v for k, v in scen.get("taps", [])} if taps else {}
    sim.t = sim.at(scen.get("start", "05:00"))
    end = sim.at(scen.get("end", "01:30"))
    print(f"=== Dry run {scen['date']} ({scen.get('label', '')}) — simulated locations, offline ===")
    held = []
    elog.write = lambda now, ev, **kw: held.append((now, ev, kw))
    while sim.t <= end:
        eng.tick()
        for now, kind, kw in held:
            if kind in ("auto_done", "dropped", "suppressed", "ropeway_check"):
                print(f"[{hm(now)}]  · {kind}: {kw.get('row') or kw.get('title') or kw.get('status')}"
                      + (f" ({kw['reason']})" if kw.get("reason") else ""))
        held.clear()
        stamp = hm(sim.t)
        if stamp in taps:
            k, a = taps[stamp]
            match = [x[1] for x in pub.out if x[1].startswith(k)]
            if match:
                eng.action(match[-1], a, sim.t)
                print(f"[{stamp}]  · tapped “{a}” on <{match[-1]}>")
        sim.t += dt.timedelta(minutes=1)
    print(f"\n=== {len(pub.out)} alerts sent ===")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "dryrun", "pause", "resume", "status", "log", "test", "geocode", "trains"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    if a.cmd == "run":
        return run_live()
    if a.cmd == "dryrun":
        return run_dry(a.arg)
    store = Store(os.path.join(DATA, "state.db"))
    elog = EventLog(os.path.join(DATA, "events.jsonl"))
    now = dt.datetime.now(JST)
    if a.cmd in ("pause", "resume"):
        store.put("paused", a.cmd == "pause")
        elog.write(now, a.cmd + "d", via="cli")
        print(status_text(store))
    elif a.cmd == "status":
        print(status_text(store))
        print(f"Pause:  {CFG['public_base']}/copilot/pause?t={page_token()}")
        print(f"Resume: {CFG['public_base']}/copilot/resume?t={page_token()}")
        print(f"Log:    {CFG['public_base']}/copilot/log?t={page_token()}")
    elif a.cmd == "log":
        print(tail_log(60, a.all))
    elif a.cmd == "geocode":
        geo = Geocoder(os.path.join(DATA, "geocache.json"), secret("maps_api_key"))
        try:
            values = (store.get("sheet_cache") or {}).get("values") or json.load(open(os.path.join(DATA, "sheet_seed.json")))
        except OSError:
            values = []
        for r in parse_rows(values):
            if r["place"]:
                print(f"{str(geo.lookup(r['place'])):<42} {r['place']}")
    elif a.cmd == "trains":  # dry run of the disruption filter for a day: nothing is sent or recorded
        day = a.arg or now.date().isoformat()

        class NoSend:
            def send(self, *a_, **k_):
                return False
        live = Live(store)
        eng = Engine(live, store, elog, Geocoder(os.path.join(DATA, "geocache.json"), live.maps_key), NoSend())
        values = (store.get("sheet_cache") or {}).get("values") or []
        eng.rows = parse_rows(values)
        recorded = []  # disruption alerts that actually went out that day, replayed through the new filter
        try:
            for line in open(os.path.join(DATA, "events.jsonl")):
                e = json.loads(line)
                if e.get("kind") == "disruption" and e.get("event") == "sent" and f":{day}:" in e.get("key", ""):
                    op = e["key"].split(":")[2]
                    ln = re.sub(r"^🚧 (Delays|Suspended): ", "", e.get("title", ""))
                    recorded.append({"op": op, "line": ln, "key": ln, "state": "delayed", "text": e.get("body", "")[:160],
                                     "_recorded": e["ts"]})
        except OSError:
            pass
        r = eng.disruptions(now.replace(hour=12), day, None, dry_run=True, extra=recorded)
        print(f"Day {day}  cities: {', '.join(r['cities']) or '-'}")
        print("Lines we use: " + ", ".join(r["lines"]))
        print("Feeds checked: " + (", ".join(r["fetched"]) or "-"))
        print("No live feed (can't alert): " + (", ".join(r["no_feed"]) or "-"))
        print(f"Replayed {len(recorded)} recorded alert(s) + live feeds now:")
        for x in r["report"]:
            print(("  WOULD ALERT  " if x[0] == "alert" else "  suppressed   ") + f"{x[1]:<11} {x[2]:<28} {x[3]}"
                  + (f"   (matches {x[4]})" if x[0] == "alert" else ""))
        if not r["report"]:
            print("  (no disruptions reported right now)")
    elif a.cmd == "test":
        key = f"test:{int(now.timestamp())}"
        store.record(key, now.timestamp(), now.date().isoformat(), 2, "test", key,
                     "✅ Trip Copilot test", "", "pending")
        ok = NtfyPublisher().send(key, "✅ Trip Copilot test",
                                  "If you can read this, alerts work. Try a button — taps are logged.", prio=2, now=now)
        store.record(key, now.timestamp(), now.date().isoformat(), 2, "test", key, "✅ Trip Copilot test", "",
                     "sent" if ok else "failed")
        elog.write(now, "sent" if ok else "send_failed", key=key, kind="test", title="Trip Copilot test")
        print("sent" if ok else "FAILED")


if __name__ == "__main__":
    sys.exit(main())
