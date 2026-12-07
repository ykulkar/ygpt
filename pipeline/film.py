"""The trip film: the whole journey in one story, from hand-picked moments.

The story itself (chapters, lines, numbers) is in film_story.py, which stays private: see film_story.example.py.

Each chapter is one landing on the map. Its line is spoken as the camera flies there, so the flights tell the story and
the pictures don't have to wait. A pick is (day number, "HH:MM", kind, words in its caption, title shown on the card[, options]); options: where = place
shown, start = where in a clip to begin (seconds), focus = which part of a tall photo to keep (0 top .. 1 bottom), facts=False = no info label."""
import datetime as dt, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402

try:
    import film_story as story  # noqa: E402
except ImportError:
    sys.exit("film: copy film_story.example.py to film_story.py and write your own story")

TITLE = story.TITLE
ROUTE = []  # the whole journey as one line of (lat, lon), filled in by build()


def _pair(x):
    return x if isinstance(x, tuple) else (x, x)


def build():
    """(moments in order, chapters for the map, narration lines except the ending)"""
    import reel
    t0 = dt.date.fromisoformat(comic.CFG["trip_start"])
    pool, ms, groups = {}, [], []
    lines = [{"anchor": "open", "text": a, "caption": b} for a, b in story.OPEN]
    for c, (name, ja, line, picks, extra) in enumerate(story.CHAPTERS):
        a, b = _pair(line)
        lines.append({"anchor": f"c{c}", "text": a, "caption": b})
        got = []
        for i, (n, hm, kind, words, title, *opt) in enumerate(picks):
            if n not in pool:
                pool[n] = reel.moments((t0 + dt.timedelta(days=n - 1)).isoformat(), motion=False)
            hit = [m for m in pool[n] if m["kind"] == kind and words.lower() in (m["title"] or "").lower()
                   and dt.datetime.fromtimestamp(m["ts"], comic.JST).strftime("%H:%M") == hm]
            if not hit:
                print(f"film: day {n} {hm} {kind} '{words}' not found, skipped")
                continue
            m = dict(hit[0], day_no=n)
            if title:
                m["title"] = title
            if title and m.get("where") and m["where"].lower() in title.lower():
                m["where"] = ""
            opt = opt[0] if opt else {}
            m.update({k: v for k, v in opt.items() if k in ("where", "focus")})
            if opt.get("facts") is False:
                m["facts"] = None
            if "start" in opt and m.get("clip"):
                m["clip"] = dict(m["clip"], start=opt["start"])
            if "where" in opt:
                m["pin"] = opt["where"]
            if i in extra:
                a, b = _pair(extra[i])
                lines.append({"anchor": f"m{len(ms)}", "text": a, "caption": b})
            got.append(m); ms.append(m)
        ground = [m for m in got if m.get("ll") and m["ll"][0] > story.AREA[0] and m["ll"][1] > story.AREA[1]]   # on the ground
        if ground:
            days = sorted({m["day_no"] for m in got})
            label = f"Day {days[0]}" + (f"–{days[-1]}" if len(days) > 1 else "")
            groups.append({"t0": ground[0]["ts"], "t1": ground[-1]["ts"], "ll": tuple(ground[0]["ll"]), "n": c,
                           "chip": f"{name}<small>{ja} · {label}</small>"})
    ROUTE[:] = route(groups)
    reel.load_motion(ms)
    for m in ms:
        if "focus" in m:
            m.pop("motion", None)   # the moving version is cropped differently
    return ms, groups, lines


def route(groups):
    """The journey from chapter to chapter as one line: the same path the map's tracer follows."""
    import routemap
    t0 = dt.date.fromisoformat(comic.CFG["trip_start"])
    pts = []
    for k in range((dt.datetime.fromtimestamp(groups[-1]["t1"], comic.JST).date() - t0).days + 1):
        pts += routemap.clean(comic.trail((t0 + dt.timedelta(days=k)).isoformat()))
    pts, out = routemap.clean(sorted(pts)), []
    for g, h in zip(groups, groups[1:]):
        out += routemap.leg_path([p[1] for p in pts if g["t0"] < p[0] < h["t0"]], tuple(g["ll"]), tuple(h["ll"]), step=1.0)
    return out


def ending(shape):
    line = story.END_LINE.format(shape=shape)
    out = [{"anchor": "end", "text": line, "caption": line}] if shape else []
    return out + [{"anchor": "goodbye", "text": story.GOODBYE_LINE, "caption": story.GOODBYE_LINE}]


INK, RED, SOFT = (35, 28, 24), (178, 34, 28), (110, 96, 86)


def tracer(im, box, p):
    """The route in red ink, drawn up to fraction p of its length. im is RGBA; box is where it goes."""
    import math
    import numpy as np
    import reel
    from PIL import Image, ImageDraw
    S, (bx, by, bw, bh) = 2, box
    if not hasattr(tracer, "xy"):
        la, lo = np.array(ROUTE).T
        kx = math.cos(math.radians(la.mean()))
        X, Y = lo * kx, -la
        z = min(bw / np.ptp(X), bh / np.ptp(Y))
        fx = lambda x: (x - (X.min() + X.max()) / 2) * z + bw / 2
        fy = lambda y: (y - (Y.min() + Y.max()) / 2) * z + bh / 2
        tracer.at = lambda ll: (float(fx(ll[1] * kx)), float(fy(-ll[0])))
        tracer.xy = np.stack([fx(X), fy(Y)], 1)
        tracer.d = np.r_[0, np.cumsum(np.hypot(*np.diff(tracer.xy, axis=0).T))]
        tracer.seen = {n: tracer.d[int(np.argmax(np.hypot(*(tracer.xy - tracer.at(ll)).T) < 25))] for n, ll, *_ in story.CITIES}
    xy, d = tracer.xy, tracer.d
    M = 60   # room for the dot and the labels
    lay = Image.new("RGBA", ((bw + 2 * M) * S, (bh + 2 * M) * S), (240, 231, 210, 0))
    g = ImageDraw.Draw(lay)
    P = lambda q: ((q[0] + M) * S, (q[1] + M) * S)
    g.line([P(q) for q in xy], fill=(150, 134, 112, 110), width=2 * S, joint="curve")   # pencil first
    cut = p * d[-1]
    n = int(np.searchsorted(d, cut, side="right"))
    head = (float(np.interp(cut, d, xy[:, 0])), float(np.interp(cut, d, xy[:, 1])))
    if p > 0:
        g.line([P(q) for q in xy[:n]] + [P(head)], fill=RED + (255,), width=5 * S, joint="curve")
    f = reel.F(30 * S, "Bold")
    for name, ll, (ox, oy), anchor in story.CITIES:
        on = reel.smooth((cut - tracer.seen[name]) / 25 + 0.4) if p > 0 else 0
        x, y = tracer.at(ll)
        r = 7 * S
        cx, cy = P((x, y))
        g.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(240, 231, 210, 255), outline=INK + (255,), width=3 * S)
        tx, ty = P((x + ox, y + oy))
        c = tuple(int(b + (a - b) * on) for a, b in zip(INK, (176, 162, 142)))
        g.text((tx, ty), name, font=f, fill=c + (255,), anchor=anchor)
    if 0 < p < 1:
        cx, cy = P(head)
        for r, c in ((17, RED + (60,)), (10, RED + (255,)), (4, (255, 250, 240, 255))):
            t = Image.new("RGBA", lay.size, (0, 0, 0, 0))
            ImageDraw.Draw(t).ellipse([cx - r * S, cy - r * S, cx + r * S, cy + r * S], fill=c)
            lay.alpha_composite(t)
    im.alpha_composite(lay.resize((bw + 2 * M, bh + 2 * M), Image.LANCZOS), (bx - M, by - M))


def goodbye_page(k, n, paper, fps=30):
    """The last image: the trip comic's closing drawing, the trip in numbers, and its route
    drawing itself along the bottom, like a page in a sketchbook."""
    import reel
    from PIL import Image, ImageDraw, ImageFont
    W, H = paper.size
    if not hasattr(goodbye_page, "art"):
        pg = Image.open(os.path.join(HERE, "out", story.ART[0])).convert("RGB")
        goodbye_page.art = pg.crop(story.ART[1]).resize((2034, 1106), Image.LANCZOS)
    art, pw, ph = goodbye_page.art, 984, 535
    z = 1 + 0.035 * reel.smooth(k / n)                       # a slow push-in
    cw, ch = art.width / z, art.height / z
    x0, y0 = (art.width - cw) / 2, (art.height - ch) / 2
    im = art.resize((pw, ph), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch))
    fr = paper.copy()
    d = ImageDraw.Draw(fr)
    x, y = (W - pw) // 2, 385
    d.rectangle([x + 8, y + 12, x + pw + 14, y + ph + 18], fill=(206, 194, 168))
    d.rectangle([x - 8, y - 8, x + pw + 7, y + ph + 7], fill=INK)
    fr.paste(im, (x, y))
    p = min(1.0, max(0.0, (k / fps - 1.3) / 5.2))            # the pen draws for about five seconds
    p = p * p * (3 - 2 * p) * 0.5 + p * 0.5                  # easing in and out, gently
    km = int(round(story.KM * p / 10)) * 10 if p < 1 else story.KM
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    jp = lambda s: ImageFont.truetype(reel.SERIF_JP, s, index=0)
    d.text((W / 2, 220), story.GOODBYE[0], font=jp(92), fill=RED, anchor="mm")
    d.text((W / 2, 308), story.GOODBYE[1], font=reel.F(38, "Regular"), fill=(90, 76, 66), anchor="mm")
    rows = [(1020, 310, story.STATS),
            (1195, 465, ((f"{km:,} km", "travelled"), story.OLDEST))]
    for y, gap, row in rows:
        for i, (a, b) in enumerate(row):
            cx = W / 2 + (i - (len(row) - 1) / 2) * gap
            d.text((cx, y), a, font=jp(80), fill=INK, anchor="mm")
            d.text((cx, y + 70), b, font=reel.F(34, "Regular"), fill=SOFT, anchor="mm")
            if i:
                d.line([(cx - gap / 2, y - 38), (cx - gap / 2, y + 82)], fill=RED, width=2)
    tracer(lay, (110, 1395, 860, 240), p)
    a = reel.smooth((k - 8) / 18)
    lay.putalpha(lay.split()[3].point(lambda v: int(v * a)))
    fr.alpha_composite(lay)
    return fr


def soundtrack():
    """The story's tracks, loudness-matched and cross-faded, so three minutes don't sound like one loop."""
    out = os.path.join(HERE, "music", "film.wav")
    if os.path.exists(out):
        return out
    import imageio_ffmpeg  # needs at least two tracks
    L = lambda n: os.path.join(HERE, "music", n)
    parts = [L(n) for n in story.MUSIC]
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y"] + [x for p in parts for x in ("-i", p)]
    f = "".join(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a{i}];"
                for i in range(len(parts)))
    for i in range(1, len(parts)):
        f += f"[{'a0' if i == 1 else f'x{i - 1}'}][a{i}]acrossfade=d=5:c1=tri:c2=tri[x{i}];"
    f = f.rstrip(";")
    subprocess.run(cmd + ["-filter_complex", f, "-map", f"[x{len(parts) - 1}]", out], check=True)
    return out
