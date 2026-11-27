"""Embeddings from Immich's own machine-learning service (already running on yGPT - no new model):
  - CLIP image/text vectors: pick highlights that are genuinely different; "earlier this trip" callbacks
  - face vectors: how much a drawn face resembles each person's real reference faces (likeness check)
"""
import io, json, math, os, subprocess, time
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
PEOPLE_DIR = os.path.join(HERE, "people")
MEMORY = os.path.join(HERE, "out", "trip_memory.json")
CLIP = "ViT-B-32__openai"
FACE = "buffalo_l"
_URL = None


def ml_url():
    """Immich's ML container isn't published on a host port; find its address on the Docker network."""
    global _URL
    if _URL:
        return _URL
    for _ in range(2):
        try:
            ip = subprocess.run(["sudo", "-n", "docker", "inspect", "-f",
                                 "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", "immich_machine_learning"],
                                capture_output=True, text=True, timeout=20).stdout.strip()
            if ip and requests.get(f"http://{ip}:3003/ping", timeout=5).ok:
                _URL = f"http://{ip}:3003"
                return _URL
        except Exception:
            time.sleep(2)
    raise RuntimeError("Immich machine-learning service not reachable")


def _predict(entries, image=None, text=None):
    files = {"entries": (None, json.dumps(entries))}
    if image is not None:
        files["image"] = ("x.jpg", image, "image/jpeg")
    if text is not None:
        files["text"] = (None, text)
    r = requests.post(f"{ml_url()}/predict", files=files, timeout=300)
    r.raise_for_status()
    return r.json()


def _vec(v):
    return json.loads(v) if isinstance(v, str) else v


def cos(a, b):
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a)) or 1
    db = math.sqrt(sum(y * y for y in b)) or 1
    return num / (da * db)


def clip_image(img_bytes):
    return _vec(_predict({"clip": {"visual": {"modelName": CLIP}}}, image=img_bytes)["clip"])


def clip_text(text):
    return _vec(_predict({"clip": {"textual": {"modelName": CLIP}}}, text=text)["clip"])


def faces(img_bytes, min_score=0.5):
    d = _predict({"facial-recognition": {"detection": {"modelName": FACE, "options": {"minScore": min_score}},
                                         "recognition": {"modelName": FACE}}}, image=img_bytes)
    out = []
    for f in d.get("facial-recognition") or []:
        b = f["boundingBox"]
        out.append({"box": (b["x1"], b["y1"], b["x2"], b["y2"]), "score": f["score"], "emb": _vec(f["embedding"])})
    return out


# ------------------------------------------------------------------ 1. diverse picks
def diverse(cands, n, weight=0.6):
    """Greedy pick that balances quality (cand['score'] 1-10) against looking different from what's already picked.
    cands: [{"score":.., "vec": clip vector, ...}]"""
    picked, pool = [], list(cands)
    while pool and len(picked) < n:
        def value(c):
            sim = max((cos(c["vec"], p["vec"]) for p in picked), default=0)
            return weight * c["score"] / 10 - (1 - weight) * sim
        best = max(pool, key=value)
        if picked and max(cos(best["vec"], p["vec"]) for p in picked) > 0.93:  # near-duplicate of a pick
            pool.remove(best)
            continue
        picked.append(best)
        pool.remove(best)
    return picked


# ------------------------------------------------------------------ 2. likeness
def ref_faces():
    """Reference face vectors per person, from the confirmed reference photos (left-to-right order in refs.json)."""
    path = os.path.join(PEOPLE_DIR, "ref_faces.json")
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        pass
    import re
    out = {}
    for r in json.load(open(os.path.join(PEOPLE_DIR, "refs.json"))):
        plain = re.sub(r"\([^)]*\)", "", r["who"].split(":", 1)[-1])  # drop "(outfit, details)" first
        names = [x.strip() for x in plain.split(",") if x.strip()]
        fs = faces(open(os.path.join(PEOPLE_DIR, r["file"]), "rb").read())
        fs = sorted(fs, key=lambda f: -(f["box"][2] - f["box"][0]))[:len(names)]  # biggest faces = the posed group
        fs.sort(key=lambda f: f["box"][0])                                       # then left to right
        for nm, f in zip(names, fs):
            out.setdefault(nm, []).append(f["emb"])
    json.dump(out, open(path, "w"))
    return out


def likeness(img_bytes, expected):
    """For a drawn panel: detect faces, match each to the closest reference person.
    Returns {"score": mean similarity of expected people found (0..1), "matches": [...], "confused": [...]}."""
    refs = ref_faces()
    try:
        fs = faces(img_bytes, min_score=0.35)  # cartoon faces score lower
    except Exception as e:
        return {"score": None, "error": str(e)}
    matches = []
    for f in fs:
        sims = {nm: max(cos(f["emb"], e) for e in embs) for nm, embs in refs.items()}
        best = max(sims, key=sims.get) if sims else None
        matches.append({"x": f["box"][0], "best": best, "sim": round(sims.get(best, 0), 3),
                        "to_expected": {nm: round(sims[nm], 3) for nm in expected if nm in sims}})
    found = [max((m["to_expected"].get(nm, 0) for m in matches), default=0) for nm in expected if nm in refs]
    confused = [m for m in matches if m["best"] and m["best"] not in expected and m["sim"] > 0.35]
    return {"score": round(sum(found) / len(found), 3) if found else None, "matches": matches,
            "confused": [f"a face looks like {m['best']}, who shouldn't be in this panel" for m in confused]}


# ------------------------------------------------------------------ 3. trip memory (callbacks)
def remember(day, moments):
    """Store the day's moments (text + vector) so later days can call back to them."""
    try:
        mem = json.load(open(MEMORY))
    except (OSError, ValueError):
        mem = {}
    items = []
    for m in moments:
        txt = f"{m.get('what', '')} {m.get('place', '')}".strip()
        if len(txt) < 8:
            continue
        try:
            items.append({"time": m.get("time"), "text": txt[:200], "vec": clip_text(txt[:200])})
        except Exception:
            pass
    mem[day] = items
    os.makedirs(os.path.dirname(MEMORY), exist_ok=True)
    json.dump(mem, open(MEMORY, "w"))


def callbacks(day, moments, k=3, threshold=0.82):
    """Earlier-in-the-trip moments that are similar to today's (e.g. 'third temple', 'ramen again')."""
    try:
        mem = json.load(open(MEMORY))
    except (OSError, ValueError):
        return []
    past = [(d, it) for d, items in mem.items() if d < day for it in items]
    if not past:
        return []
    hits = []
    for m in moments:
        txt = f"{m.get('what', '')} {m.get('place', '')}".strip()
        if len(txt) < 8:
            continue
        try:
            v = clip_text(txt[:200])
        except Exception:
            continue
        for d, it in past:
            s = cos(v, it["vec"])
            if s >= threshold:
                hits.append((s, {"today": txt[:120], "earlier": it["text"][:120], "earlier_day": d}))
    hits.sort(key=lambda h: -h[0])
    seen, out = set(), []
    for s, h in hits:
        if h["earlier"] not in seen:
            seen.add(h["earlier"])
            out.append(h)
        if len(out) >= k:
            break
    return out
