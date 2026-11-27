"""Real moments for the reel, from the day's own videos in Immich.

  real clips:    the day's actual videos (not motion photos); the best ~3 s of each is chosen by sound (voices,
                 laughter, crowd) and on-screen motion, and plays in the reel with its real audio.
  living photos: Pixel motion photos record ~1-3 s around the shot; a photo with one moves in its polaroid.
                 Photos without one can be brought to life by an image-to-video model (living.py).
"""
import datetime as dt, json, os, subprocess, sys
import numpy as np
import imageio_ffmpeg, requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import distill  # noqa: E402

CFG = distill.CFG
FF = imageio_ffmpeg.get_ffmpeg_exe()
JST = dt.timezone(dt.timedelta(hours=9))
CACHE = os.path.join(HERE, "cache", "clips")


def _api(path, key, **kw):
    return requests.post(f"{CFG['immich_url']}/api/{path}", headers={"x-api-key": key}, timeout=30, **kw).json()


def videos(day):
    """All videos taken that day (JST), across phones, with their kind."""
    start = dt.datetime.fromisoformat(day).replace(tzinfo=JST)
    out = []
    for who, key in distill.keys().items():
        try:
            r = _api("search/metadata", key, json={"type": "VIDEO", "takenAfter": start.isoformat(),
                                                    "takenBefore": (start + dt.timedelta(days=1)).isoformat(),
                                                    "size": 500, "withExif": True})
        except Exception:
            continue
        for a in r.get("assets", {}).get("items", []):
            name = a.get("originalFileName") or ""
            if "WA" in name.upper().split("-")[0:2] or name.upper().startswith("VID-"):  # WhatsApp forwards
                continue
            ms = _ms(a.get("duration"))
            ex = a.get("exifInfo") or {}
            out.append({"id": a["id"], "key": key, "phone": who, "name": name, "ms": ms,
                        "ll": (ex["latitude"], ex["longitude"]) if ex.get("latitude") else None,
                        "taken": a.get("localDateTime") or a.get("fileCreatedAt"),
                        "ts": dt.datetime.fromisoformat(a["fileCreatedAt"].replace("Z", "+00:00")).timestamp(),
                        "motion_photo": ".MP." in name or ms < 3500})
    return sorted(out, key=lambda v: v["ts"])


def _ms(d):
    if isinstance(d, (int, float)):
        return int(d)
    try:
        h, m, s = str(d).split(":")
        return int((int(h) * 3600 + int(m) * 60 + float(s)) * 1000)
    except Exception:
        return 0


def fetch(v):
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, v["id"] + ".mp4")
    if not os.path.exists(p) or os.path.getsize(p) < 1000:
        with requests.get(f"{CFG['immich_url']}/api/assets/{v['id']}/original", headers={"x-api-key": v["key"]},
                          stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(p + ".part", "wb") as f:
                for b in r.iter_content(1 << 20):
                    f.write(b)
        os.replace(p + ".part", p)
    return p


def probe(path):
    r = subprocess.run([FF, "-i", path], capture_output=True, text=True).stderr
    import re
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", r)
    w, h = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    rot = re.search(r"rotation of (-?\d+)", r) or re.search(r"rotate\s*:\s*(-?\d+)", r)
    if rot and abs(int(rot.group(1))) in (90, 270):
        w, h = h, w
    return {"dur": dur, "w": w, "h": h, "audio": "Audio:" in r}


def audio_env(path, rate=10):
    """Loudness per 1/rate s (mono), or None if the video has no sound."""
    r = subprocess.run([FF, "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True)
    a = np.frombuffer(r.stdout, "<i2").astype(np.float32) / 32768
    if len(a) < 1600:
        return None
    n = 16000 // rate
    return np.array([np.sqrt((a[i:i + n] ** 2).mean()) for i in range(0, len(a) - n, n)])


def motion_env(path, rate=10):
    """How much the picture changes per 1/rate s (small grey frames)."""
    r = subprocess.run([FF, "-loglevel", "error", "-i", path, "-vf", f"fps={rate},scale=64:64,format=gray",
                        "-f", "rawvideo", "-"], capture_output=True)
    f = np.frombuffer(r.stdout, np.uint8).reshape(-1, 64, 64).astype(np.float32)
    if len(f) < 2:
        return np.zeros(1), f
    return np.r_[0, np.abs(np.diff(f, axis=0)).mean((1, 2))], f


def best_window(path, length=3.0):
    """Start time of the liveliest `length` seconds: loud (voices, laughter) + moving, not dark, not shaky-blur."""
    info = probe(path)
    rate = 10
    mot, frames = motion_env(path, rate)
    aud = audio_env(path, rate) if info["audio"] else None
    n = len(mot)
    win = int(length * rate)
    if n <= win:
        return 0.0, min(length, info["dur"]), info
    z = lambda x: (x - x.mean()) / (x.std() + 1e-6)  # noqa: E731
    score = np.clip(z(mot), -2, 1.5)  # some motion is good; whip-pans are not
    score -= 2.0 * (np.clip(z(mot), 2.5, None) - 2.5)  # penalise frantic camera shake
    if aud is not None and len(aud) >= n // 2:
        aud = np.interp(np.arange(n), np.linspace(0, n - 1, len(aud)), aud)
        score = score + 1.4 * z(aud)
    bright = frames.mean((1, 2)) if len(frames) == n else np.full(n, 128)
    score -= (bright < 35) * 3  # too dark
    score[: int(0.3 * rate)] -= 2  # the first fraction of a second is usually the phone settling
    sums = np.convolve(score, np.ones(win), "valid")
    s = int(np.argmax(sums))
    return s / rate, length, info


_QA = {}


def quality(path, at):
    """CLIP: 'a great travel moment' minus 'an accidental phone shot' for the frame at `at` s (None if unavailable)."""
    try:
        import io
        import embed
        if not _QA:
            _QA["good"] = embed.clip_text("a beautiful travel video moment, a scenic place, people enjoying a trip")
            _QA["bad"] = embed.clip_text("an accidental blurry phone shot, upside down reflection, floor, pocket, out of focus")
        fr = frames_of(path, at, 0.04, size=(360, 640))[0]
        b = io.BytesIO()
        fr.save(b, "JPEG")
        v = embed.clip_image(b.getvalue())
        return float(np.dot(v, _QA["good"]) - np.dot(v, _QA["bad"]))
    except Exception:
        return None


def real_clips(day, max_n=4, length=3.0):
    """The day's real videos (not motion photos), each trimmed to its best moment."""
    out = []
    for v in videos(day):
        if v["motion_photo"] or v["ms"] < 3500:
            continue
        try:
            p = fetch(v)
            start, dur, info = best_window(p, length)
        except Exception as e:
            print("clip skipped:", v["name"], e)
            continue
        q = quality(p, start + dur / 2)
        if q is not None and q < -0.02:
            print("clip skipped (looks accidental):", v["name"], round(q, 3))
            continue
        out.append(dict(v, path=p, start=start, dur=dur, info=info, quality=q))
    if len(out) > max_n:  # spread through the day rather than the first few
        idx = np.linspace(0, len(out) - 1, max_n).round().astype(int)
        out = [out[i] for i in sorted(set(idx))]
    return out


def motion_for(asset_id, key):
    """The motion-photo clip behind a still photo, if the phone recorded one."""
    try:
        a = requests.get(f"{CFG['immich_url']}/api/assets/{asset_id}", headers={"x-api-key": key}, timeout=30).json()
    except Exception:
        return None
    lv = a.get("livePhotoVideoId")
    if not lv:
        return None
    try:
        return fetch({"id": lv, "key": key})
    except Exception:
        return None


def motion_at(ts, key=None):
    """Motion clip of the photo taken at unix time ts (e.g. a Food Map dish) - found by time in Immich."""
    for who, k in distill.keys().items():
        if key and k != key:
            continue
        t = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
        try:
            r = _api("search/metadata", k, json={"type": "IMAGE", "takenAfter": (t - dt.timedelta(seconds=2)).isoformat(),
                                                  "takenBefore": (t + dt.timedelta(seconds=2)).isoformat(), "size": 5})
        except Exception:
            continue
        for a in r.get("assets", {}).get("items", []):
            if a.get("livePhotoVideoId"):
                try:
                    return fetch({"id": a["livePhotoVideoId"], "key": k})
                except Exception:
                    return None
    return None


def frames_of(path, start=0.0, dur=None, size=(640, 640), fit="cover", fps=30):
    """Decoded RGB frames (PIL) of a clip segment, cropped to fill `size`."""
    from PIL import Image
    w, h = size
    vf = (f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}" if fit == "cover"
          else f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease")
    args = [FF, "-loglevel", "error", "-ss", f"{start:.2f}", "-i", path]
    if dur:
        args += ["-t", f"{dur:.2f}"]
    args += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    if fit != "cover":
        info = probe(path)
        sc = min(w / max(1, info["w"]), h / max(1, info["h"]))
        w, h = int(info["w"] * sc) // 2 * 2, int(info["h"] * sc) // 2 * 2
        args[args.index("-vf") + 1] = f"fps={fps},scale={w}:{h}"
    r = subprocess.run(args, capture_output=True)
    n = w * h * 3
    return [Image.frombytes("RGB", (w, h), r.stdout[i:i + n]) for i in range(0, len(r.stdout) - n + 1, n)]


if __name__ == "__main__":
    day = sys.argv[1]
    for c in real_clips(day):
        print(c["name"], f"{c['ms'] / 1000:.1f}s", "best at", f"{c['start']:.1f}s", c["info"])
