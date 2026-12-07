"""Visual styles for the day reel. Each style decides:
  look       - Dawarich Video Studio settings for the route export (all exported dark, so the clock can be read)
  grade      - how each map frame is coloured / textured
  fx         - particles: follow(marker xy), emit(x, y, n, burst=True) at a pin, draw(img)
  hud        - overlays drawn on every map frame (readouts, score, seal...)
  intro/outro- the title card and the end card extras
  music      - music/style-<name>.wav if present
Styles: teamlab (default), physics, ink, arcade, constellation."""
import math, os
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1080, 1920
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONO_B = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
SERIF_JP = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Black.ttc"


def R():
    import reel  # lazy: reel imports this module
    return reel


def font(path, sz, index=0):
    try:
        return ImageFont.truetype(path, sz, index=index)
    except OSError:
        return ImageFont.truetype(MONO, sz)


def soft_dot(r, color):
    s = int(r * 6)
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([s / 2 - r, s / 2 - r, s / 2 + r, s / 2 + r], fill=color + (255,))
    halo = im.filter(ImageFilter.GaussianBlur(r * 1.2))
    halo.alpha_composite(im)
    return halo


def paste_clip(im, sp, x, y, alpha=1.0):
    """alpha_composite a sprite centred at x,y, clipped to the frame."""
    x, y = int(x - sp.width / 2), int(y - sp.height / 2)
    if not (-sp.width < x < W and -sp.height < y < H):
        return
    if alpha < 0.99:
        sp = sp.copy()
        sp.putalpha(sp.split()[3].point(lambda v: int(v * max(0, alpha))))
    sx, sy = max(0, -x), max(0, -y)
    sw, sh = min(sp.width, W - x), min(sp.height, H - y)
    if sw > sx and sh > sy:
        im.alpha_composite(sp.crop((sx, sy, sw, sh)), (max(0, x), max(0, y)))


def grad(c0, c1, alpha=255):
    yy = np.linspace(0, 1, H)[:, None, None]
    g = np.array(c0) * (1 - yy) + np.array(c1) * yy
    return Image.fromarray(np.concatenate([np.broadcast_to(g, (H, W, 3)), np.full((H, W, 1), alpha)], -1)
                           .astype(np.uint8), "RGBA")


class Style:
    name = "teamlab"
    look = {}
    text = (255, 255, 255)          # colour for tally / end text
    brand = (205, 205, 205)
    intro_cols = ["#e8b4a0", "white", "white", "#d9d9d9", "#bdbdbd", "#bdbdbd", "#ffd79a"]
    intro_glow = True
    pin_icons = True
    needs_ref = False
    card = "polaroid"

    def __init__(self, day, day_no, ctx):
        self.day, self.day_no, self.ctx = day, day_no, ctx
        self.f = 0

    def grade(self, im, summary=False):
        return im

    def fx(self):
        return None

    def hud(self, im, st):
        return im

    def intro_bg(self, first):
        base = Image.fromarray(first).convert("RGBA").filter(ImageFilter.GaussianBlur(3))
        base.alpha_composite(Image.new("RGBA", (W, H), (8, 8, 12, 170)))
        return base

    def intro_fx(self, fr, k):
        return fr

    def intro_lines(self, day_no, city, ja, date, weather, title):
        F = R().F
        return [(R().day_ja(day_no), F(64, "Regular"), 560), (f"DAY {day_no}", F(190 if day_no < 10 else 150, "Black"), 700),
                ((city or "").upper(), F(84, "Bold"), 860), (ja, F(56, "Regular"), 950),
                (date, F(40, "Regular"), 1060), (weather or "", F(40, "Regular"), 1115),
                (f"“{title}”" if title else "", F(46, "Bold"), 1260)]

    def outro(self, im, k, st):
        return im

    def music(self):
        p = os.path.join(HERE, "music", f"style-{self.name}.wav")
        return p if os.path.exists(p) else None


# ------------------------------------------------------------------ teamLab: neon night, flowers of light
class TeamLab(Style):
    name = "teamlab"
    look = {"theme": "neon_cyberpunk", "fog_color": "#120a2e", "fog_opacity": "90", "track_color": "#ff4fd8",
            "track_width": "170"}

    def grade(self, im, summary=False):
        return im if summary else R().glow(im)

    def fx(self):
        return R().Petals()

    def intro_bg(self, first):
        base = Image.fromarray(first).convert("RGBA").filter(ImageFilter.GaussianBlur(3))
        base.alpha_composite(grad((14, 8, 40), (70, 10, 70), 200))
        self._p = R().Petals(seed=self.day_no)
        self._r = np.random.default_rng(self.day_no)
        return base

    def intro_fx(self, fr, k):
        if k % 2 == 0:
            self._p.emit(float(self._r.uniform(80, W - 80)), float(self._r.uniform(H * .55, H * .95)), n=2)
        return self._p.draw(fr)


# ------------------------------------------------------------------ physics: a bubble-chamber experiment
C = 299_792_458.0


class Bubbles:
    """Charged particles curling in a magnetic field, leaving trails of bubbles (like bubble-chamber photographs).
    Slow particles spiral in tighter as they lose energy; each stop is a collision event."""

    def __init__(self, seed=3):
        self.r = np.random.default_rng(seed)
        self.parts, self.flashes, self.last, self.k = [], [], None, 0
        self.dot = {c: soft_dot(3.2, c) for c in ((235, 245, 255), (255, 226, 120), (140, 220, 255), (255, 255, 255))}

    def _spawn(self, x, y, energy):
        r = self.r
        ang = r.uniform(0, 2 * math.pi)
        self.parts.append({"x": x, "y": y, "a": ang, "v": energy, "w": r.choice([-1, 1]) * r.uniform(.02, .07),
                           "pts": [], "age": 0, "life": int(r.uniform(40, 80)),
                           "c": [(235, 245, 255), (255, 226, 120), (140, 220, 255)][int(r.integers(3))]})

    def follow(self, xy):
        self.k += 1
        if xy and self.last and math.hypot(xy[0] - self.last[0], xy[1] - self.last[1]) > 1.5 and self.k % 3 == 0:
            self._spawn(*xy, self.r.uniform(3, 6))
        self.last = xy or self.last

    def emit(self, x, y, n=2, burst=False):
        for _ in range(12 if burst else n):
            self._spawn(x, y, self.r.uniform(8, 16) if burst else self.r.uniform(3, 6))
        if burst:
            self.flashes.append({"x": x, "y": y, "age": 0})
            # one straight, high-momentum track: a muon that leaves the frame
            self.parts.append({"x": x, "y": y, "a": self.r.uniform(0, 6.28), "v": 22, "w": 0.002, "pts": [],
                               "age": 0, "life": 70, "c": (255, 255, 255)})

    def draw(self, im):
        d = ImageDraw.Draw(im)
        keep = []
        for p in self.parts:
            p["age"] += 1
            if p["age"] <= p["life"]:
                p["a"] += p["w"]
                p["w"] *= 1.035  # losing energy -> the spiral tightens
                p["v"] *= 0.975
                p["x"] += math.cos(p["a"]) * p["v"]
                p["y"] += math.sin(p["a"]) * p["v"]
                p["pts"].append((p["x"], p["y"]))
            fade = 1 - max(0, p["age"] - p["life"]) / 45
            if fade <= 0:
                continue
            for i, (x, y) in enumerate(p["pts"][::2]):
                if 0 <= x < W and 0 <= y < H:
                    paste_clip(im, self.dot[p["c"]], x, y, fade * (0.55 + 0.45 * (i % 3 == 0)))
            keep.append(p)
        self.parts = keep
        fl = []
        for f in self.flashes:
            f["age"] += 1
            t = f["age"] / 14
            if t < 1:
                r = 10 + 90 * t
                d.ellipse([f["x"] - r, f["y"] - r, f["x"] + r, f["y"] + r], outline=(255, 245, 200, int(255 * (1 - t))),
                          width=3)
                fl.append(f)
        self.flashes = fl
        return im


class Physics(Style):
    name = "physics"
    needs_ref = True  # white roads cross the clock: read clock/marker from the standard export instead
    look = {"theme": "noir", "mode": "route", "track_color": "#ffd23f", "track_width": "120"}
    intro_cols = ["#9fd3ff", "white", "#ffd23f", "#cfe8ff", "#9fc0dd", "#9fc0dd", "#ffd23f"]
    pin_icons = True

    def __init__(self, *a):
        super().__init__(*a)
        # blueprint paper: deep blue with a fine grid
        g = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(g)
        for x in range(0, W, 36):
            d.line([(x, 0), (x, H)], fill=(170, 210, 255, 34 if x % 180 else 70), width=1)
        for y in range(0, H, 36):
            d.line([(0, y), (W, y)], fill=(170, 210, 255, 34 if y % 180 else 70), width=1)
        self.grid = g
        self._physics()

    def _physics(self):
        """Speed, kinetic energy and relativistic time dilation along the day's real trail."""
        pts = R().comic.trail(self.day)
        ts, v, tau = [], [], []
        acc = 0.0
        for (t0, a), (t1, b) in zip(pts, pts[1:]):
            dtt = t1 - t0
            if dtt <= 0:
                continue
            sp = R().comic.km(a, b) * 1000 / dtt
            if sp > 90 or dtt > 1800:  # GPS jumps / gaps
                sp = 0.0
            acc += sp * sp / (2 * C * C) * dtt  # Δτ ≈ v²/2c² · Δt (moving clocks run slow)
            ts.append(t1), v.append(sp), tau.append(acc)
        self.ts, self.v, self.tau = np.array(ts), np.array(v), np.array(tau)

    def at(self, t):
        if not len(self.ts):
            return 0.0, 0.0
        i = int(np.clip(np.searchsorted(self.ts, t), 0, len(self.ts) - 1))
        lo, hi = max(0, i - 3), min(len(self.v), i + 3)
        return float(np.median(self.v[lo:hi])), float(self.tau[i])

    def grade(self, im, summary=False):
        a = np.asarray(im.convert("RGB")).astype(np.float32)
        sat = a.max(-1) - a.min(-1)
        lum = a.mean(-1, keepdims=True) / 255
        bp = np.array([14, 48, 104]) * (1 - lum) + np.array([215, 235, 255]) * lum  # black->blueprint, white->chalk
        out = np.where((sat < 40)[..., None], bp, a)
        img = Image.fromarray(out.astype(np.uint8)).convert("RGBA")
        img.alpha_composite(self.grid)
        return img

    def fx(self):
        return Bubbles(self.day_no)

    def hud(self, im, st):
        v, tau = self.at(st["now"])
        d = ImageDraw.Draw(im)
        f = font(MONO, 30)
        fb = font(MONO_B, 30)
        lines = [(f"EXPERIMENT {self.day_no:03d} · {(self.ctx.get('city') or '').upper()}", fb, (255, 210, 63)),
                 (f"v   = {v * 3.6:6.1f} km/h", f, (225, 240, 255)),
                 (f"Eₖ  = ½mv² = {0.5 * 70 * v * v / 1000:6.2f} kJ", f, (225, 240, 255)),
                 (f"Δτ  = −{tau * 1e12:7.2f} ps", f, (225, 240, 255)),
                 (f"events = {st['events']}", f, (160, 200, 235))]
        d.rounded_rectangle([24, 30, 640, 30 + 46 * len(lines) + 20], radius=14, fill=(8, 24, 60, 170),
                            outline=(140, 200, 255, 120), width=2)
        for i, (t, ff, c) in enumerate(lines):
            d.text((44, 50 + 46 * i), t, font=ff, fill=c)
        return im

    def intro_bg(self, first):
        base = self.grade(Image.fromarray(first).convert("RGBA")).filter(ImageFilter.GaussianBlur(2))
        base.alpha_composite(Image.new("RGBA", (W, H), (6, 18, 48, 190)))
        base.alpha_composite(self.grid)
        self._eq = [("E = mc²", 140, 300), ("Δτ = Δt·√(1 − v²/c²)", 560, 380), ("F = qv × B", 200, 1420),
                    ("p = mv", 820, 1520), ("Eₖ = ½mv²", 600, 1640), ("c = 299 792 458 m/s", 300, 1760)]
        self._b = Bubbles(self.day_no + 11)
        return base

    def intro_lines(self, day_no, city, ja, date, weather, title):
        f = lambda s: font(MONO_B, s)  # noqa: E731
        return [("EXPERIMENT LOG", f(48), 560), (f"DAY {day_no}", f(170), 700), ((city or "").upper(), f(78), 860),
                (ja, R().F(52, "Regular"), 950), (date, font(MONO, 34), 1060), (weather or "", font(MONO, 34), 1115),
                (f"“{title}”" if title else "", R().F(44, "Bold"), 1260)]

    def intro_fx(self, fr, k):
        d = ImageDraw.Draw(fr)
        for i, (t, x, y) in enumerate(self._eq):
            a = R().smooth((k - 6 - i * 4) / 12)
            d.text((x, y), t, font=font(MONO, 34), fill=(160, 210, 255, int(150 * a)), anchor="mm")
        if k in (10, 30, 50):
            self._b.emit(W / 2, 700, burst=True)
        return self._b.draw(fr)

    def outro(self, im, k, st):
        v, tau = self.at(1e12)
        a = R().smooth((k - 10) / 15)
        if a <= 0:
            return im
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        d.text((60, 330), "RESULT", font=font(MONO_B, 34), fill=(255, 210, 63))
        d.text((60, 380), f"You aged {tau * 1e12:.1f} picoseconds less", font=font(MONO, 34), fill=(225, 240, 255))
        d.text((60, 425), "than if you had stayed at the hotel.", font=font(MONO, 34), fill=(225, 240, 255))
        d.text((60, 470), "(special relativity, measured by your phone)", font=font(MONO, 26), fill=(150, 190, 230))
        lay.putalpha(lay.split()[3].point(lambda v_: int(v_ * a)))
        im.alpha_composite(lay)
        return im


# ------------------------------------------------------------------ ink: ukiyo-e paper, vermilion brush, momiji
def maple(color, size):
    S = 128
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        r = 56 if i % 2 == 0 else 24
        pts.append((S / 2 + r * math.cos(ang), S / 2 + r * math.sin(ang)))
    d.polygon(pts, fill=color + (235,))
    for i in range(0, 10, 2):
        d.line([(S / 2, S / 2), pts[i]], fill=tuple(max(0, c - 60) for c in color) + (200,), width=2)
    d.line([(S / 2, S / 2), (S / 2, S - 8)], fill=tuple(max(0, c - 70) for c in color) + (230,), width=4)
    return im.resize((size, size), Image.LANCZOS)


class Leaves:
    """Red maple leaves drifting down (it's koyo season); an ink splash where each stop lands."""

    def __init__(self, seed=5, ambient=14):
        self.r = np.random.default_rng(seed)
        self.leaves, self.splash, self.ambient = [], [], ambient
        cols = [(196, 30, 20), (222, 84, 22), (233, 152, 32), (168, 22, 40)]
        self.spr = [maple(c, s) for c in cols for s in (34, 48, 62)]
        for _ in range(ambient):
            self._leaf(y=self.r.uniform(-100, H))

    def _leaf(self, x=None, y=None, burst=False):
        r = self.r
        self.leaves.append({"x": r.uniform(0, W) if x is None else x + r.normal(0, 20), "y": -60 if y is None else y,
                            "vx": r.normal(0, 3) if burst else r.uniform(-0.6, 0.6),
                            "vy": r.uniform(-4, 1) if burst else r.uniform(1.4, 2.6), "rot": r.uniform(0, 360),
                            "spin": r.uniform(-4, 4), "ph": r.uniform(0, 6.3), "s": int(r.integers(len(self.spr))),
                            "life": 70 if burst else 10 ** 6, "age": 0})

    def follow(self, xy):
        pass

    def emit(self, x, y, n=2, burst=False):
        if burst:
            self.splash.append({"x": x, "y": y, "age": 0, "seed": int(self.r.integers(1 << 30))})
            for _ in range(7):
                self._leaf(x, y, burst=True)

    def _blot(self, seed, s):
        r = np.random.default_rng(seed)
        S = 220
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for _ in range(22):
            ang, dist = r.uniform(0, 6.28), abs(r.normal(0, 38))
            rr = max(3.0, r.uniform(6, 30) * (1 - min(dist, 120) / 140))  # never negative, whatever the dice say
            x, y = S / 2 + dist * math.cos(ang), S / 2 + dist * math.sin(ang)
            d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=(20, 16, 14, 220))
        im = im.filter(ImageFilter.GaussianBlur(1.5))
        return im.resize((max(4, int(S * s)), max(4, int(S * s))))

    def draw(self, im):
        keep = []
        for sp in self.splash:
            sp["age"] += 1
            t = sp["age"]
            if t > 50:
                continue
            s = 0.35 + 0.4 * R().out_cubic(t / 6)
            paste_clip(im, self._blot(sp["seed"], s), sp["x"], sp["y"], 0.85 * (1 - max(0, t - 25) / 25))
            keep.append(sp)
        self.splash = keep
        keep = []
        for l in self.leaves:
            l["age"] += 1
            l["vy"] = min(2.8, l["vy"] + 0.08)
            l["x"] += l["vx"] + 1.2 * math.sin(l["ph"] + l["age"] / 14)
            l["y"] += l["vy"]
            l["rot"] += l["spin"]
            if l["y"] > H + 60 or l["age"] > l["life"]:
                if l["life"] > 10 ** 5:
                    self._leaf()
                continue
            sp = self.spr[l["s"]].rotate(int(l["rot"]) // 15 * 15, resample=Image.BICUBIC, expand=True)
            paste_clip(im, sp, l["x"], l["y"])
            keep.append(l)
        self.leaves = keep
        return im


class Ink(Style):
    name = "ink"
    needs_ref = True
    # exported dark (noir) and inverted to paper: the trail colour is the inverse of vermilion
    look = {"theme": "noir", "mode": "route", "track_color": "#37efd1", "track_width": "230"}
    text = (30, 24, 20)
    brand = (205, 205, 205)
    intro_cols = ["#f6efe4", "#f6efe4", "#f6efe4", "#f6efe4", "#3a3029", "#3a3029", "#b3261e"]  # cream inside the sun
    intro_glow = False

    def __init__(self, *a):
        super().__init__(*a)
        r = np.random.default_rng(1)
        n = r.normal(0, 1, (H // 4, W // 4)).astype(np.float32)
        n = np.asarray(Image.fromarray(((n * 7) + 128).clip(0, 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)
                       .filter(ImageFilter.GaussianBlur(1.2))).astype(np.float32) / 128
        self.paper_tex = n[..., None]
        self.paper = np.array([238, 228, 206], np.float32)
        self.seal = self._seal()

    def _seal(self):
        im = Image.new("RGBA", (150, 190), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([4, 4, 146, 186], radius=10, fill=(190, 32, 26, 235))
        txt = R().day_ja(self.day_no)
        f = font(SERIF_JP, 44 if len(txt) <= 3 else 34)
        for i, ch in enumerate(txt):
            d.text((75, 40 + i * (150 // max(3, len(txt)))), ch, font=f, fill=(250, 238, 228, 255), anchor="mm")
        rough = np.asarray(im).copy()
        noise = np.random.default_rng(2).random(rough.shape[:2]) < 0.06  # stamp texture
        rough[noise, 3] = (rough[noise, 3] * 0.3).astype(np.uint8)
        return Image.fromarray(rough).rotate(-4, expand=True, resample=Image.BICUBIC)

    def grade(self, im, summary=False):
        a = np.asarray(im.convert("RGB")).astype(np.float32)
        inv = 255 - a  # dark export -> light paper, white roads -> ink
        sat = a.max(-1) - a.min(-1)
        lum = inv.mean(-1, keepdims=True) / 255
        ink = self.paper * (0.35 + 0.65 * lum)  # roads become soft sumi ink on washi
        out = np.where((sat < 50)[..., None], ink, inv)
        out = out * self.paper_tex
        return Image.fromarray(out.clip(0, 255).astype(np.uint8)).convert("RGBA")

    def fx(self):
        return Leaves(self.day_no)

    def hud(self, im, st):
        im.alpha_composite(self.seal, (W - self.seal.width - 40, 50))
        return im

    def intro_bg(self, first):
        base = self.grade(Image.fromarray(first).convert("RGBA")).filter(ImageFilter.GaussianBlur(2))
        base.alpha_composite(Image.new("RGBA", (W, H), (240, 230, 208, 150)))
        d = ImageDraw.Draw(base)
        d.ellipse([W / 2 - 300, 400, W / 2 + 300, 1000], fill=(190, 32, 26, 235))  # the red sun
        self._l = Leaves(self.day_no + 3, ambient=18)
        return base

    def intro_lines(self, day_no, city, ja, date, weather, title):
        F = R().F
        return [(R().day_ja(day_no), font(SERIF_JP, 70), 560), (f"DAY {day_no}", F(190 if day_no < 10 else 150, "Black"), 700),
                ((city or "").upper(), F(84, "Bold"), 860), (ja, font(SERIF_JP, 64), 960),
                (date, F(40, "Regular"), 1090), (weather or "", F(40, "Regular"), 1145),
                (f"「{title}」" if title else "", font(SERIF_JP, 46), 1280)]

    def intro_fx(self, fr, k):
        return self._l.draw(fr)

    def outro(self, im, k, st):
        """'Today's route looks like ... a fox' - brushed in vermilion on the paper."""
        shape = st.get("shape") or ""
        a = R().smooth((k - 6) / 15)
        if not shape or a <= 0:
            return im
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        back = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(back).rounded_rectangle([90, 240, W - 90, 480], radius=60, fill=(238, 228, 206, 225))
        lay.alpha_composite(back.filter(ImageFilter.GaussianBlur(22)))
        d = ImageDraw.Draw(lay)
        d.text((W / 2, 300), st.get("label") or "today's route looks like", font=R().F(40, "Regular"), fill=(90, 76, 66), anchor="mm")
        f = font(SERIF_JP, 92)
        while d.textlength(shape, font=f) > W - 120 and f.size > 40:
            f = f.font_variant(size=f.size - 6)
        d.text((W / 2, 410), shape, font=f, fill=(178, 34, 28), anchor="mm")
        lay.putalpha(lay.split()[3].point(lambda v: int(v * a)))
        im.alpha_composite(lay)
        return im


# ------------------------------------------------------------------ arcade: 8-bit, CRT, coins
def pixel_text(text, size, color, scale=4, f=None):
    """Text rendered tiny and blown up with nearest-neighbour: crisp pixel lettering (Japanese too)."""
    f = f or font(MONO_B, size)
    d0 = ImageDraw.Draw(Image.new("L", (1, 1)))
    l, t, r, b = d0.textbbox((0, 0), text, font=f)
    im = Image.new("L", (r - l + 2, b - t + 2), 0)
    ImageDraw.Draw(im).text((1 - l, 1 - t), text, font=f, fill=255)
    im = im.point(lambda v: 255 if v > 110 else 0)
    big = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
    out = Image.new("RGBA", big.size, color + (0,))
    out.putalpha(big)
    sh = Image.new("RGBA", (big.width + scale, big.height + scale), (0, 0, 0, 0))
    shadow = Image.new("RGBA", big.size, (0, 0, 0, 255))
    shadow.putalpha(big)
    sh.alpha_composite(shadow, (scale, scale))
    sh.alpha_composite(out, (0, 0))
    return sh


class Coins:
    def __init__(self, seed=9):
        self.r = np.random.default_rng(seed)
        self.bits, self.pops, self.last, self.k, self.dir = [], [], None, 0, 0.0
        self.score = 0

    def follow(self, xy):
        self.k += 1
        if xy and self.last:
            dx, dy = xy[0] - self.last[0], xy[1] - self.last[1]
            if math.hypot(dx, dy) > 1.5:
                self.dir = math.atan2(dy, dx)
                self.score += 10
                if self.k % 2 == 0:
                    self.bits.append({"x": xy[0], "y": xy[1], "vx": 0, "vy": 0, "age": 0, "life": 30,
                                      "c": (255, 230, 0)})
        self.last = xy or self.last

    def emit(self, x, y, n=2, burst=False, points=100):
        if not burst:
            return
        self.score += points
        self.pops.append({"x": x, "y": y, "age": 0, "txt": f"+{points}"})
        for _ in range(14):
            a = self.r.uniform(0, 6.28)
            s = self.r.uniform(3, 9)
            self.bits.append({"x": x, "y": y, "vx": math.cos(a) * s, "vy": math.sin(a) * s - 3, "age": 0, "life": 26,
                              "c": [(255, 230, 0), (255, 120, 40), (80, 220, 255), (255, 80, 200)][int(self.r.integers(4))]})

    def draw(self, im):
        d = ImageDraw.Draw(im)
        keep = []
        for b in self.bits:
            b["age"] += 1
            if b["age"] > b["life"]:
                continue
            b["x"] += b["vx"]
            b["y"] += b["vy"]
            b["vy"] += 0.35 if b["vx"] or b["vy"] else 0
            s = 8 if b["age"] < b["life"] * .7 else 4
            x, y = int(b["x"]) // 4 * 4, int(b["y"]) // 4 * 4
            d.rectangle([x, y, x + s, y + s], fill=b["c"] + (255,))
            keep.append(b)
        self.bits = keep
        keep = []
        for p in self.pops:
            p["age"] += 1
            if p["age"] > 34:
                continue
            t = pixel_text(p["txt"], 14, (255, 255, 255), 4)
            paste_clip(im, t, p["x"], p["y"] - 40 - p["age"] * 2.2, 1 - max(0, p["age"] - 24) / 10)
            keep.append(p)
        self.pops = keep
        if self.last:  # the player: a chomping yellow pixel hero
            S = 16
            sp = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            mouth = 40 if (self.k // 4) % 2 == 0 else 6
            ImageDraw.Draw(sp).pieslice([0, 0, S - 1, S - 1], mouth, 360 - mouth, fill=(255, 230, 0, 255))
            sp = sp.rotate(-math.degrees(self.dir), resample=Image.NEAREST).resize((64, 64), Image.NEAREST)
            paste_clip(im, sp, *self.last)
        return im


class Arcade(Style):
    name = "arcade"
    look = {"theme": "neon_cyberpunk", "fog_color": "#05030f", "fog_opacity": "55", "track_color": "#ffe600",
            "track_width": "160"}
    pin_icons = True
    intro_glow = False

    def __init__(self, *a):
        super().__init__(*a)
        scan = np.ones((H, 1, 1), np.float32)
        scan[::4] = 0.62
        scan[1::4] = 0.86
        self.scan = scan
        self.coins = None

    def grade(self, im, summary=False):
        small = im.convert("RGB").resize((W // 5, H // 5), Image.BILINEAR)
        a = np.asarray(small).astype(np.int32)
        a = (a // 48) * 48 + 24  # few colours, like an old palette
        sat = a.max(-1) - a.min(-1)
        a = np.where((sat > 60)[..., None], np.clip(a * 1.25, 0, 255), a)
        big = np.asarray(Image.fromarray(a.clip(0, 255).astype(np.uint8)).resize((W, H), Image.NEAREST)).astype(np.float32)
        out = big * self.scan
        return Image.fromarray(out.clip(0, 255).astype(np.uint8)).convert("RGBA")

    def fx(self):
        self.coins = Coins(self.day_no)
        return self.coins

    def hud(self, im, st):
        blink = (self.f // 15) % 2 == 0
        self.f += 1
        s = self.coins.score if self.coins else 0
        if blink:
            paste_clip(im, pixel_text("1UP", 12, (255, 60, 60), 4), 110, 70)
        paste_clip(im, pixel_text(f"SCORE {s:06d}", 12, (255, 255, 255), 4), 470, 70)
        paste_clip(im, pixel_text(f"LV{self.day_no}", 12, (80, 220, 255), 4), 930, 70)
        return im

    def intro_bg(self, first):
        base = Image.new("RGBA", (W, H), (4, 2, 14, 255))
        r = np.random.default_rng(self.day_no)
        d = ImageDraw.Draw(base)
        for _ in range(140):
            x, y = int(r.uniform(0, W)) // 4 * 4, int(r.uniform(0, H)) // 4 * 4
            d.rectangle([x, y, x + 4, y + 4], fill=(200, 200, 255, int(r.uniform(80, 255))))
        return base

    def intro_lines(self, *a):
        return []

    def intro_fx(self, fr, k):
        city = (self.ctx.get("city") or "").upper()
        ja = R().JA.get(self.ctx.get("city") or "", "")
        items = [("PLAYER 1", 14, (255, 60, 60), 520), (f"LEVEL {self.day_no}", 30, (255, 230, 0), 700),
                 (city, 20, (255, 255, 255), 880), (ja, 16, (255, 255, 255), 990),
                 ((self.ctx.get("title") or "").upper(), 9, (80, 220, 255), 1150)]
        for i, (t, s, c, y) in enumerate(items):
            if t and k >= i * 5:
                f = R().F(s, "Bold") if any(ord(ch) > 0x2FFF for ch in t) else None
                sp = pixel_text(t, s, c, 4, f)
                if sp.width > W - 40:
                    sp = sp.resize((W - 40, int(sp.height * (W - 40) / sp.width)), Image.NEAREST)
                paste_clip(fr, sp, W / 2, y)
        if (k // 8) % 2 == 0:
            paste_clip(fr, pixel_text("PRESS START", 12, (255, 255, 255), 4), W / 2, 1420)
        a = np.asarray(fr.convert("RGB")).astype(np.float32) * self.scan
        return Image.fromarray(a.clip(0, 255).astype(np.uint8)).convert("RGBA")

    def outro(self, im, k, st):
        if k < 8 or (k // 10) % 3 == 2:
            return im
        paste_clip(im, pixel_text("STAGE CLEAR!", 16, (255, 230, 0), 5), W / 2, 1150)
        paste_clip(im, pixel_text(f"SCORE {self.coins.score if self.coins else 0:06d}", 12, (255, 255, 255), 4),
                   W / 2, 1260)
        return im


# ------------------------------------------------------------------ constellation: comet, stars, a new constellation
def sparkle(size, color=(220, 235, 255)):
    S = 120
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = S / 2
    d.polygon([(c, 4), (c + 7, c - 7), (S - 4, c), (c + 7, c + 7), (c, S - 4), (c - 7, c + 7), (4, c), (c - 7, c - 7)],
              fill=color + (255,))
    g = im.filter(ImageFilter.GaussianBlur(6))
    g.alpha_composite(im)
    return g.resize((size, size), Image.LANCZOS)


class Comet:
    def __init__(self, seed=4):
        self.r = np.random.default_rng(seed)
        self.dust, self.stars, self.shoot, self.last, self.k = [], [], [], None, 0
        self.dots = [soft_dot(r_, c) for r_ in (2, 3, 4) for c in ((200, 225, 255), (255, 255, 255), (150, 190, 255))]

    def follow(self, xy):
        self.k += 1
        if xy and self.last and math.hypot(xy[0] - self.last[0], xy[1] - self.last[1]) > 1:
            for _ in range(4):
                self.dust.append({"x": xy[0] + self.r.normal(0, 4), "y": xy[1] + self.r.normal(0, 4),
                                  "vx": self.r.normal(0, .4), "vy": self.r.normal(0, .4), "age": 0,
                                  "life": int(self.r.uniform(30, 70)), "d": int(self.r.integers(len(self.dots)))})
        self.last = xy or self.last
        if self.k % 75 == 0:
            self.shoot.append({"x": self.r.uniform(100, W), "y": self.r.uniform(150, 700), "age": 0})

    def emit(self, x, y, n=2, burst=False):
        if burst:
            self.stars.append({"x": x, "y": y, "age": 0})

    def draw(self, im):
        d = ImageDraw.Draw(im)
        for a_, b_ in zip(self.stars, self.stars[1:]):  # the constellation's lines
            t = min(1.0, b_["age"] / 12)
            ex, ey = a_["x"] + (b_["x"] - a_["x"]) * t, a_["y"] + (b_["y"] - a_["y"]) * t
            d.line([(a_["x"], a_["y"]), (ex, ey)], fill=(190, 215, 255, 150), width=2)
        for s in self.stars:
            s["age"] += 1
            tw = 0.75 + 0.25 * math.sin(s["age"] / 6 + s["x"])
            size = int((30 + 26 * R().ease(min(1, s["age"] / 10))) * tw)
            paste_clip(im, sparkle(max(8, size // 2 * 2)), s["x"], s["y"])
        keep = []
        for p in self.dust:
            p["age"] += 1
            if p["age"] > p["life"]:
                continue
            p["x"] += p["vx"]
            p["y"] += p["vy"]
            paste_clip(im, self.dots[p["d"]], p["x"], p["y"], (1 - p["age"] / p["life"]) ** 1.5)
            keep.append(p)
        self.dust = keep
        if self.last:
            paste_clip(im, sparkle(46, (255, 255, 255)), *self.last)
        keep = []
        for s in self.shoot:
            s["age"] += 1
            if s["age"] > 18:
                continue
            x, y = s["x"] - s["age"] * 26, s["y"] + s["age"] * 12
            d.line([(x, y), (x + 140, y - 65)], fill=(255, 255, 255, int(220 * (1 - s["age"] / 18))), width=3)
            keep.append(s)
        self.shoot = keep
        return im


class Constellation(Style):
    name = "constellation"
    needs_ref = True  # golden roads cross the clock digits
    look = {"theme": "midnight_blue", "fog_color": "#02040f", "fog_opacity": "92", "track_color": "#9ad7ff",
            "track_width": "80"}
    intro_cols = ["#9ad7ff", "white", "white", "#cfe3ff", "#9fb4d6", "#9fb4d6", "#ffe6a8"]
    pin_icons = False

    def __init__(self, *a):
        super().__init__(*a)
        r = np.random.default_rng(self.day_no)
        self.layers = []
        for _ in range(3):
            lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(lay)
            for _ in range(110):
                x, y, s = r.uniform(0, W), r.uniform(0, H), r.choice([1, 1, 1.5, 2, 2.5])
                d.ellipse([x - s, y - s, x + s, y + s], fill=(230, 240, 255, int(r.uniform(120, 255))))
            self.layers.append(lay.filter(ImageFilter.GaussianBlur(0.6)))

    def _sky(self, im):
        for i, lay in enumerate(self.layers):
            a = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(self.f / (9 + i * 4) + i * 2))
            l2 = lay.copy()
            l2.putalpha(lay.split()[3].point(lambda v: int(v * a)))
            im.alpha_composite(l2)
        self.f += 1
        return im

    def grade(self, im, summary=False):
        return self._sky(R().glow(im, 0.5))

    def fx(self):
        self.comet = Comet(self.day_no)
        return self.comet

    def intro_bg(self, first):
        base = Image.fromarray(first).convert("RGBA").filter(ImageFilter.GaussianBlur(3))
        base.alpha_composite(grad((2, 4, 18), (14, 22, 60), 215))
        self._c = Comet(self.day_no + 7)
        return base

    def intro_fx(self, fr, k):
        self._sky(fr)
        if k % 12 == 0:
            self._c.emit(float(np.random.default_rng(k).uniform(150, W - 150)),
                         float(np.random.default_rng(k + 1).uniform(1350, 1750)), burst=True)
        return self._c.draw(fr)

    def name_it(self, ms):
        words = [m["title"].split()[-1] for m in ms if m.get("kind") == "food" and m.get("title")]
        noun = max(set(words), key=words.count) if words else "Traveller"
        shape = ["Dipper", "Crane", "Fox", "Lantern", "Koi"][self.day_no % 5]
        return f"The {noun.title()} {shape}"

    def outro(self, im, k, st):
        a = R().smooth((k - 8) / 15)
        if a <= 0:
            return im
        lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(lay)
        d.text((W / 2, 1180), "today's new constellation", font=R().F(34, "Regular"), fill=(170, 200, 240), anchor="mm")
        d.text((W / 2, 1250), f"★ {self.name_it(st['ms'])} ★", font=R().F(58, "Bold"), fill=(255, 236, 190), anchor="mm")
        lay.putalpha(lay.split()[3].point(lambda v: int(v * a)))
        im.alpha_composite(lay.filter(ImageFilter.GaussianBlur(8)))
        im.alpha_composite(lay)
        return im


# ------------------------------------------------------------------ material: light, rounded, calm
M_SURFACE = (247, 242, 250)
M_PRIMARY = (103, 80, 164)
M_ON = (29, 27, 32)
M_VAR = (73, 69, 79)
M_CHIP = (232, 222, 248)


def rounded(im, r):
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, im.width - 1, im.height - 1], radius=r, fill=255)
    out = im.convert("RGBA")
    out.putalpha(Image.fromarray(np.minimum(np.asarray(out.split()[3]), np.asarray(m))))
    return out


def elevate(base, card, x, y, level=2, alpha=1.0):
    """Material elevation: a soft, slightly offset shadow under a rounded card."""
    sh = Image.new("RGBA", (card.width + 80, card.height + 80), (0, 0, 0, 0))
    m = Image.new("RGBA", card.size, (0, 0, 0, int((40 + 18 * level) * alpha)))
    m.putalpha(Image.fromarray((np.asarray(card.split()[3]).astype(np.float32) * (40 + 18 * level) / 255 * alpha)
                               .astype(np.uint8)))
    sh.alpha_composite(m, (40, 40 + 4 * level))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6 + 5 * level)), (int(x) - 40, int(y) - 40))
    if alpha < 0.99:
        card = card.copy()
        card.putalpha(card.split()[3].point(lambda v: int(v * alpha)))
    base.alpha_composite(card, (int(x), int(y)))


def chip(text, f, bg=M_CHIP, fg=(29, 25, 43), pad=22, h=56):
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    w = int(d.textlength(text, font=f)) + 2 * pad
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dd = ImageDraw.Draw(im)
    dd.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=bg + (255,))
    dd.text((pad, h / 2), text, font=f, fill=fg, anchor="lm")
    return im


class Ripple:
    """Material ripple where each stop lands; nothing else moves on the map."""

    def __init__(self):
        self.r = []

    def follow(self, xy):
        pass

    def emit(self, x, y, n=2, burst=False):
        if burst:
            self.r.append({"x": x, "y": y, "age": 0})

    def draw(self, im):
        keep = []
        for q in self.r:
            q["age"] += 1
            t = q["age"] / 22
            if t >= 1:
                continue
            rad = 20 + 130 * R().out_cubic(t)
            lay = Image.new("RGBA", (int(2 * rad) + 4, int(2 * rad) + 4), (0, 0, 0, 0))
            ImageDraw.Draw(lay).ellipse([2, 2, 2 * rad, 2 * rad], fill=M_PRIMARY + (int(60 * (1 - t)),),
                                        outline=M_PRIMARY + (int(110 * (1 - t)),), width=3)
            paste_clip(im, lay, q["x"], q["y"])  # blended, not painted over
            keep.append(q)
        self.r = keep
        return im


class Material(Style):
    name = "material"
    needs_ref = True
    look = {"theme": "noir", "mode": "route", "track_color": "#6750a4", "track_width": "150"}
    text = M_ON
    intro_cols = ["#6750A4", "#1D1B20", "#6750A4", "#49454F", "#49454F", "#49454F", "#1D1B20"]
    intro_glow = False
    card = "material"

    def grade(self, im, summary=False):
        a = np.asarray(im.convert("RGB")).astype(np.float32)
        sat = a.max(-1) - a.min(-1)
        lum = (a.mean(-1, keepdims=True) / 255) ** 1.2
        light = np.array(M_SURFACE) * (1 - lum) + np.array([154, 147, 166]) * lum  # soft grey roads/text on surface
        out = np.where((sat < 40)[..., None], light, a)
        return Image.fromarray(out.clip(0, 255).astype(np.uint8)).convert("RGBA")

    def fx(self):
        return Ripple()

    def hud(self, im, st):
        import datetime as dt
        bar = Image.new("RGBA", (W - 64, 112), (255, 255, 255, 0))
        d = ImageDraw.Draw(bar)
        d.rounded_rectangle([0, 0, bar.width - 1, bar.height - 1], radius=32, fill=(255, 255, 255, 240))
        F = R().F
        d.text((36, 56), f"Day {self.day_no}", font=F(40, "Bold"), fill=M_ON, anchor="lm")
        city = self.ctx.get("city") or ""
        if city:
            d.text((36 + d.textlength(f"Day {self.day_no}", font=F(40, "Bold")) + 18, 58), f"·  {city}",
                   font=F(36, "Regular"), fill=M_VAR, anchor="lm")
        t = dt.datetime.fromtimestamp(st["now"], R().JST).strftime("%H:%M") if st.get("now") else ""
        if t:
            c = chip(t, F(32, "Bold"), bg=M_CHIP, fg=M_PRIMARY, h=60)
            bar.alpha_composite(c, (bar.width - c.width - 26, 26))
        elevate(im, bar, 32, 36, level=1)
        return im

    def intro_bg(self, first):
        base = self.grade(Image.fromarray(first).convert("RGBA")).filter(ImageFilter.GaussianBlur(4))
        base.alpha_composite(Image.new("RGBA", (W, H), M_SURFACE + (200,)))
        card = rounded(Image.new("RGBA", (W - 120, 860), (255, 255, 255, 255)), 48)
        elevate(base, card, 60, 470, level=3)
        return base

    def intro_lines(self, day_no, city, ja, date, weather, title):
        F = R().F
        return [(f"Day {day_no}".upper(), F(40, "Bold"), 560), (f"Day {day_no}", F(170, "Bold"), 690),
                (f"{city}  {ja}".strip(), F(64, "Regular"), 850), ("", F(10), 0),
                (date, F(38, "Regular"), 960), (weather or "", F(38, "Regular"), 1020),
                (title or "", F(46, "Bold"), 1160)]

    def intro_fx(self, fr, k):
        return fr

    def music(self):
        p = os.path.join(HERE, "music", "style-material.wav")
        return p if os.path.exists(p) else None


STYLES = {s.name: s for s in (TeamLab, Physics, Ink, Arcade, Constellation, Material)}


def get(name, day, day_no, ctx):
    return STYLES.get(name, TeamLab)(day, day_no, ctx)
