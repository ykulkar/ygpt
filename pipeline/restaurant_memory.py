#!/usr/bin/env python3
"""Restaurant memory: food photos backed up to Immich -> Japan Food Map, automatically.

For each new trip photo in Immich, Gemma 4 (on yGPT) decides whether it shows food or a drink.
Food photos are uploaded to the Food Map, which names the dish, finds the restaurant
(OpenStreetMap, from the photo's location or Dawarich) and pins it on the map.
A summary goes to the phone so you can rate them.

  restaurant_memory.py run [YYYY-MM-DD]   # default: all trip days not yet processed
"""
import base64, datetime as dt, json, os, sys, time
from zoneinfo import ZoneInfo

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json")))
JST = ZoneInfo("Asia/Tokyo")
STATE = os.path.join(HERE, "cache", "restaurant_memory.json")
FOODMAP = "http://127.0.0.1:3020"
FOODMAP_PUBLIC = "https://ygpt.example.ts.net:8443"
KEYS = CFG.get("immich_keys") or {"yogesh": CFG["immich_key"]}


def load_state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {"done": {}}


def save_state(s):
    json.dump(s, open(STATE, "w"), indent=1)


def foodmap_session():
    import re
    line = open(os.path.expanduser("~/foodmap/credentials.txt")).read()
    user = re.search(r"name:\s*(\S+)", line).group(1)
    pw = re.search(r"password:\s*(\S+)", line).group(1)
    s = requests.Session()
    r = s.post(f"{FOODMAP}/api/login", data={"username": user, "password": pw}, timeout=20)
    r.raise_for_status()
    # the cookie is marked Secure (HTTPS); we talk to the app on localhost over HTTP, so send it explicitly
    s.headers["Cookie"] = f"fm={r.cookies.get('fm')}"
    return s


def trip_photos(day):
    """Photos from every Immich account (Yogesh's and Partner's phones)."""
    start = dt.datetime.fromisoformat(day).replace(tzinfo=JST)
    items = []
    for who, key in KEYS.items():
        page = 1
        while page:
            try:
                r = requests.post(f"{CFG['immich_url']}/api/search/metadata", headers={"x-api-key": key}, timeout=30, json={
                    "takenAfter": start.isoformat(), "takenBefore": (start + dt.timedelta(days=1)).isoformat(),
                    "type": "IMAGE", "withExif": True, "size": 250, "page": page}).json()["assets"]
            except Exception as e:
                print("immich", who, e)
                break
            items += [dict(a, _key=key) for a in r["items"]]
            page = int(r["nextPage"]) if r.get("nextPage") else None
    return items


def is_food(asset_id, key):
    img = requests.get(f"{CFG['immich_url']}/api/assets/{asset_id}/thumbnail", params={"size": "preview"},
                       headers={"x-api-key": key}, timeout=60).content
    r = requests.post("http://127.0.0.1:11434/api/chat", timeout=300, json={
        "model": CFG.get("vision_llm", "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-IQ4_NL"), "stream": False, "think": False, "format": "json",
        "options": {"num_ctx": 4096},
        "messages": [{"role": "user", "images": [base64.b64encode(img).decode()],
                      "content": 'Is the main subject of this photo food or a drink someone is about to have '
                                 '(a meal, dish, snack, dessert, street food, coffee, cocktail)? A menu, a shop front '
                                 'or a food sample display does not count. Reply JSON {"food": true|false}.'}]}).json()
    return bool(json.loads(r["message"]["content"]).get("food")), img


def upload(fm, a, preview):
    """Prefer the original (keeps EXIF time + GPS); fall back to the preview JPEG."""
    taken_ms = str(int(dt.datetime.fromisoformat(a["fileCreatedAt"].replace("Z", "+00:00")).timestamp() * 1000))
    ex = a.get("exifInfo") or {}
    form = {"last_modified": taken_ms, "note": "Added automatically from your photos"}
    if ex.get("latitude"):
        form.update(lat=str(ex["latitude"]), lon=str(ex["longitude"]))
    orig = requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}/original", headers={"x-api-key": a["_key"]}, timeout=120)
    for name, data in ((a.get("originalFileName") or "photo.jpg", orig.content), ("photo.jpg", preview)):
        r = fm.post(f"{FOODMAP}/api/dishes", files={"photo": (name, data)}, data=form, timeout=120)
        if r.ok:
            return r.json()["id"]
    r.raise_for_status()


def _at():
    now = dt.datetime.now(JST)
    t = now.replace(hour=7, minute=10, second=0, microsecond=0)
    return str(int(t.timestamp())) if t > now + dt.timedelta(minutes=5) else None


def run(days=None, notify=True):
    st = load_state()
    if days is None:
        start = dt.date.fromisoformat(CFG["trip_start"])
        last = min(dt.datetime.now(JST).date(), dt.date.fromisoformat(CFG["trip_end"]))
        days = [(start + dt.timedelta(d)).isoformat() for d in range((last - start).days + 1)]
    fm, added = None, []
    for day in days:
        for a in trip_photos(day):
            if a["id"] in st["done"]:
                continue
            try:
                food, preview = is_food(a["id"], a["_key"])
                did = None
                if food:
                    fm = fm or foodmap_session()
                    did = upload(fm, a, preview)
                    added.append(did)
                st["done"][a["id"]] = {"day": day, "food": food, "dish": did}
                save_state(st)
            except Exception as e:
                print("skipped", a["id"], e)
    requests.post("http://127.0.0.1:11434/api/generate",
                  json={"model": CFG.get("vision_llm", "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-IQ4_NL"), "keep_alive": 0}, timeout=60)
    print(f"added {len(added)} dishes")
    if not added:
        return []
    # wait for the Food Map to name them and find the restaurants
    fm = fm or foodmap_session()
    for _ in range(60):
        ds = {d["id"]: d for d in fm.get(f"{FOODMAP}/api/dishes", timeout=30).json()}
        if all(ds.get(i, {}).get("status") in ("done", "error") for i in added):
            break
        time.sleep(10)
    lines = []
    for i in added:
        d = ds.get(i, {})
        where = f" at {d['restaurant']}" if d.get("restaurant") else (f" in {d['neighbourhood']}" if d.get("neighbourhood") else "")
        lines.append(f"• {d.get('name_en') or 'a dish'}{where}")
    if notify:
        requests.post(f"{CFG['ntfy_url']}", timeout=20, json={
            "topic": CFG["ntfy_topic"], "title": f"🍜 Added {len(added)} dish{'es' if len(added) > 1 else ''} to your Food Map",
            "message": "\n".join(lines[:8]) + ("\n…" if len(lines) > 8 else "") + "\nTap to rate them.",
            "click": FOODMAP_PUBLIC, "tags": ["ramen"], **({"delay": _at()} if _at() else {}),
            "actions": [{"action": "view", "label": "Rate in Food Map", "url": FOODMAP_PUBLIC}]})
    return added


if __name__ == "__main__":
    day = sys.argv[2] if len(sys.argv) > 2 else None
    run([day] if day else None)
