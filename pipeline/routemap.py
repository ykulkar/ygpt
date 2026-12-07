"""Our own route animation (replaces the Dawarich video export): MapLibre GL draws an ink-and-paper map with
hillshaded relief, deck.gl's TripsLayer draws the glowing trail, and a camera follows the story — close and tilted
while we walk, pulled out while the bullet train streaks across the country.

Timing comes straight from the GPS points, so every frame knows its exact clock time (no reading the clock off a
video). Pacing is by what moves on screen, not by wall-clock: a 2-hour train ride takes seconds, a temple visit lingers.

  routemap.py DAY [SECONDS] [START_HH:MM] [END_HH:MM]   -> cache/routemap-DAY.mp4 (preview)
"""
import datetime as dt, io, json, math, os, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402

W, H, FPS = 1080, 1920, 30
JST = comic.JST

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<link href="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.css" rel="stylesheet">
<script src="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.js"></script>
<script src="https://unpkg.com/deck.gl@9/dist.min.js"></script>
<style>html,body,#map{margin:0;width:1080px;height:1920px;background:#efe6d2}
#chip{position:absolute;left:44%;top:70px;transform:translateX(-50%);font:600 46px 'Noto Serif','Georgia',serif;
 color:#2a221c;background:rgba(244,236,218,.92);border:3px solid #9a2a20;border-radius:14px;padding:14px 34px;
 white-space:nowrap;opacity:0;box-shadow:0 6px 24px rgba(60,40,20,.25)}
#chip small{display:block;font:400 30px 'Noto Sans',sans-serif;color:#8a2a20;text-align:center;margin-top:4px}
#vig{position:absolute;inset:0;pointer-events:none;
 background:radial-gradient(ellipse at center,rgba(0,0,0,0) 55%,rgba(70,50,30,.28) 100%)}</style>
</head><body><div id="map"></div><div id="vig"></div><div id="chip"></div><script>
const INK = "#3a2f27", PAPER = "#efe6d2";
const NAME = ["coalesce", ["get", "name:en"], ["get", "name_en"], ["get", "name"]];
const map = new maplibregl.Map({container: "map", attributionControl: false, interactive: false, fadeDuration: 0,
  preserveDrawingBuffer: true, maxTileCacheSize: 4000, center: [137, 35.5], zoom: 6,
  style: {version: 8, glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
    sources: {
      omt: {type: "vector", url: "https://tiles.openfreemap.org/planet"},
      dem: {type: "raster-dem", encoding: "terrarium", tileSize: 256, maxzoom: 12, tiles: [
        "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"]}},
    layers: [
      {id: "bg", type: "background", paint: {"background-color": PAPER}},
      {id: "shade", type: "hillshade", source: "dem", paint: {"hillshade-shadow-color": "#6b5642",
        "hillshade-highlight-color": "#fbf5e6", "hillshade-accent-color": "#8a735c", "hillshade-exaggeration": 0.55}},
      {id: "park", type: "fill", source: "omt", "source-layer": "park", paint: {"fill-color": "#c9cfae", "fill-opacity": 0.45}},
      {id: "water", type: "fill", source: "omt", "source-layer": "water", paint: {"fill-color": "#b9c9c6"}},
      {id: "water-edge", type: "line", source: "omt", "source-layer": "water", paint: {"line-color": "#7f9693", "line-width": 1.2}},
      {id: "build", type: "fill-extrusion", source: "omt", "source-layer": "building", minzoom: 14.5,
        paint: {"fill-extrusion-color": "#dccfb4", "fill-extrusion-opacity": 0.85,
                "fill-extrusion-height": ["coalesce", ["get", "render_height"], 8],
                "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0]}},
      {id: "roads-minor", type: "line", source: "omt", "source-layer": "transportation", minzoom: 12,
        filter: ["in", ["get", "class"], ["literal", ["minor", "service", "tertiary", "path"]]],
        paint: {"line-color": INK, "line-opacity": 0.22, "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.4, 16, 2]}},
      {id: "roads-major", type: "line", source: "omt", "source-layer": "transportation",
        filter: ["in", ["get", "class"], ["literal", ["motorway", "trunk", "primary", "secondary"]]],
        paint: {"line-color": INK, "line-opacity": 0.45, "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.4, 16, 4]}},
      {id: "rail", type: "line", source: "omt", "source-layer": "transportation", filter: ["==", ["get", "class"], "rail"],
        paint: {"line-color": INK, "line-opacity": 0.5, "line-dasharray": [3, 2],
                "line-width": ["interpolate", ["linear"], ["zoom"], 6, 0.6, 14, 2]}},
      {id: "places", type: "symbol", source: "omt", "source-layer": "place",
        filter: ["all", ["in", ["get", "class"], ["literal", ["city", "town"]]], ["<=", ["coalesce", ["get", "rank"], 99], 8]],
        layout: {"text-field": NAME, "text-font": ["Noto Sans Bold"], "text-size": 30, "text-letter-spacing": 0.08,
                 "text-transform": "uppercase", "text-padding": 40},
        paint: {"text-color": "#4a3c31", "text-halo-color": PAPER, "text-halo-width": 3}},
      {id: "pois", type: "symbol", source: "omt", "source-layer": "poi", minzoom: 14.8,
        filter: ["all", ["in", ["get", "class"], ["literal", ["place_of_worship", "attraction", "castle", "museum"]]],
                 ["<=", ["coalesce", ["get", "rank"], 99], 12]],  // landmarks only: no small parks
        layout: {"text-field": NAME, "text-font": ["Noto Sans Bold"], "text-size": 30, "text-padding": 24},
        paint: {"text-color": "#7a2a20", "text-halo-color": PAPER, "text-halo-width": 2.5}}]}});
let overlay, TRIP = [], PINS = [];
map.on("load", () => {
  overlay = new deck.MapboxOverlay({interleaved: false, layers: []});
  map.addControl(overlay);
  window.ready = true;
});
window.setTrip = (path, pins) => { TRIP = path; PINS = pins; };
function layers(t) {
  let cur = 0; TRIP.forEach((d, i) => { if (d.timestamps.length && d.timestamps[0] <= t) cur = i; });
  const tr = TRIP[cur];
  const head = tr ? (() => { const ts = tr.timestamps, p = tr.path; let i = 0;
    while (i < ts.length - 1 && ts[i + 1] <= t) i++; const j = Math.min(i + 1, ts.length - 1);
    const w = ts[j] > ts[i] ? Math.min(1, Math.max(0, (t - ts[i]) / (ts[j] - ts[i]))) : 0;
    return [p[i][0] + w * (p[j][0] - p[i][0]), p[i][1] + w * (p[j][1] - p[i][1])]; })() : null;
  window.HEAD = head;
  const ALL = t > 1e5;  // the closing overview: every day in full colour
  const base = {data: TRIP, getPath: d => d.path, getTimestamps: d => d.timestamps, currentTime: t,
                trailLength: 1e9, capRounded: true, jointRounded: true, widthUnits: "pixels",
                updateTriggers: {getColor: [cur, ALL], getWidth: [cur, ALL]}};
  const old = (d, i) => !ALL && TRIP.indexOf(d) < cur;
  const KIND = {food: [232, 120, 30], photo: [190, 32, 26], clip: [110, 60, 160]};
  return [
    new deck.TripsLayer({...base, id: "glow", getColor: d => old(d) ? [200, 40, 30, 0] : [200, 40, 30, 70],
      getWidth: d => old(d) ? 0 : 30}),
    new deck.TripsLayer({...base, id: "ink", getColor: d => old(d) ? [158, 30, 24, 75] : [158, 30, 24],
      getWidth: d => old(d) ? 4 : 8}),
    new deck.TripsLayer({...base, id: "fresh", data: tr ? [tr] : [], getColor: [255, 120, 80], getWidth: 8,
      trailLength: 1.5, fadeTrail: true}),
    new deck.ScatterplotLayer({id: "pins", data: PINS.filter(p => p.t <= t), getPosition: p => p.ll,
      getRadius: 19, radiusUnits: "pixels", getFillColor: p => KIND[p.kind] || KIND.photo, getLineColor: [255, 250, 240],
      lineWidthUnits: "pixels", getLineWidth: 5, stroked: true}),
    new deck.ScatterplotLayer({id: "head-glow", data: head ? [head] : [], getPosition: d => d, getRadius: 38,
      radiusUnits: "pixels", getFillColor: [255, 90, 60, 80]}),
    new deck.ScatterplotLayer({id: "head", data: head ? [head] : [], getPosition: d => d, getRadius: 12,
      radiusUnits: "pixels", getFillColor: [200, 30, 24], getLineColor: [255, 255, 255], stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 4})];
}
window.overview = (pad) => { let w=180,s=90,e=-180,n=-90; for (const d of TRIP) for (const p of d.path) { w=Math.min(w,p[0]); e=Math.max(e,p[0]); s=Math.min(s,p[1]); n=Math.max(n,p[1]); }
  const c = map.cameraForBounds([[w, s], [e, n]], {padding: pad}); return {center: [c.center.lng, c.center.lat], zoom: c.zoom}; };
window.chip = (html, a) => { const c = document.getElementById("chip"); c.innerHTML = html; c.style.opacity = a; };
window.shot = (cam, t) => new Promise(res => {
  overlay.setProps({layers: layers(t)});
  map.jumpTo(cam);
  let done = false; const fin = () => { if (!done) { done = true; requestAnimationFrame(() => requestAnimationFrame(() => res(true))); } };
  map.once("idle", fin); setTimeout(fin, 8000);
}).then(() => { const h = window.HEAD; if (!h) return null; const q = map.project(h); return [q.x, q.y]; });
</script></body></html>"""


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    return 6371 * 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2 +
                                          math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))


def clean(pts):
    """Drop GPS jumps (> 50 km between points) and near-duplicates."""
    out = []
    for ts, ll in pts:
        if out and ts <= out[-1][0]:
            continue
        if out and hav(out[-1][1], ll) > 50 and hav(out[-1][1], ll) / max(1e-3, (ts - out[-1][0]) / 3600) > 700:
            continue  # a GPS glitch (faster than a plane over the ground); real jumps (after a flight) are kept
        if out and hav(out[-1][1], ll) < 0.005 and ts - out[-1][0] < 120:
            continue
        out.append((ts, ll))
    return out


def smooth(x, k):
    """Forward-backward exponential smoothing (no lag either way)."""
    y = np.array(x, float)
    for i in range(1, len(y)):
        y[i] = y[i - 1] + k * (y[i] - y[i - 1])
    for i in range(len(y) - 2, -1, -1):
        y[i] = y[i + 1] + k * (y[i] - y[i + 1])
    return y


def plan(pts, seconds):
    """Video-time for every GPS point, and a camera for every frame.

    Zoom follows speed (walking ~14.5, bullet train ~8). Each GPS step costs video time in proportion to how far it
    moves on screen at that zoom (so the picture moves at a steady pace), plus a little for time stood still."""
    ts = np.array([p[0] for p in pts], float)
    ll = np.array([p[1] for p in pts], float)
    d = np.r_[0, [hav(ll[i - 1], ll[i]) for i in range(1, len(ll))]]
    dtm = np.r_[60, np.diff(ts)].clip(1, None)
    kmh = smooth(np.clip(d / (dtm / 3600), 0, 320), 0.06)
    zoom = smooth(np.interp(np.log1p(kmh), [math.log1p(3), math.log1p(40), math.log1p(250)], [14.6, 12.0, 8.2]), 0.05)
    screen = d * 2 ** (zoom - 12)                      # km at zoom 12 == "screen units"
    dwell = np.minimum(dtm / 60, 20) * 0.02             # stood still: a little time, capped
    cost = screen * np.where(kmh > 120, 0.12, 1.0) + dwell   # long rides sweep past quickly
    vt = np.cumsum(cost)
    vt = vt / vt[-1] * seconds                          # video seconds at each GPS point
    n = int(seconds * FPS)
    ft = np.arange(n) / FPS
    lat = np.interp(ft, vt, ll[:, 0]); lon = np.interp(ft, vt, ll[:, 1])
    clk0 = np.interp(ft, vt, ts)
    # zoom: frame the area covered in the 20 minutes either side (a park walk fills the screen, a train goes wide)
    z = np.empty(n)
    for i in range(n):
        lo_, hi_ = np.searchsorted(ts, clk0[i] - 1200), np.searchsorted(ts, clk0[i] + 1200)
        w_ = ll[max(0, lo_ - 1):min(len(ll), hi_ + 1)]
        span = max(0.5, hav((w_[:, 0].min(), w_[:, 1].min()), (w_[:, 0].max(), w_[:, 1].max()))) if len(w_) else 0.5
        z[i] = math.log2(1080 * 40075 * math.cos(math.radians(lat[i])) / (256 * span * 1.8))
    z = np.clip(z, 7.8, 15.2)
    clk = np.interp(ft, vt, ts)                          # the real clock time at each frame
    # camera: lead the trail a little, smooth hard so it glides
    k = 0.04
    clat, clon, cz = smooth(lat, k), smooth(lon, k), smooth(z, 0.03)
    hd = np.degrees(np.arctan2(np.gradient(clon) * np.cos(np.radians(clat)), np.gradient(clat)))
    bearing = np.degrees(np.unwrap(np.radians(smooth(np.degrees(np.unwrap(np.radians(hd))), 0.01))))
    bearing = 0.35 * (bearing - np.median(bearing))     # a gentle turn with the route, not a full rotation
    pitch = np.interp(cz, [8, 11, 14.5], [25, 42, 55])
    cams = [{"center": [float(clon[i]), float(clat[i])], "zoom": float(cz[i]), "pitch": float(pitch[i]),
             "bearing": float(bearing[i])} for i in range(n)]
    return vt, cams, clk


def smoothstep(u):
    u = min(1.0, max(0.0, u))
    return u * u * (3 - 2 * u)


def fit_zoom(span_km, lat, frac=1.9):
    return math.log2(1080 * 40075 * math.cos(math.radians(lat)) / (256 * max(0.3, span_km) * frac))


ZL, PL = 15.6, 58  # landed: street level, tilted
HOLD, SPEED, RHO = 1.1, 0.62, 1.42   # seconds at each stop; flight speed (lower = calmer); how high flights arc
FLY_MIN, FLY_MAX = 2.4, 11.0         # seconds per flight
DETOURS = True                       # rise far enough to show where we wandered between two stops
ZOOM_RATE = 1.5                      # closing pull-out: zoom levels per second


class Flight:
    """Smooth zoom-and-pan from a to b (van Wijk & Nuij 2003, what map apps' "fly to" uses): the picture seems to move
    at one steady speed, however far apart the places are. Starts and ends gently at street level."""

    def __init__(self, a, b, span, mid):
        self.a, self.b, self.mid = a, b, mid
        mpp = 40075016 * math.cos(math.radians(a[0])) / (512 * 2 ** ZL)      # metres per screen pixel when landed
        self.u1 = hav(a, b) * 1000 / mpp
        self.w0 = float(H)
        if self.u1 > 1:
            r = lambda sign: math.log(math.sqrt(sign ** 2 + 1) - sign)
            k = RHO ** 2 * self.u1 / (2 * self.w0)
            self.r0, self.S = r(k), (r(-k) - r(k)) / RHO
        else:
            self.r0, self.S = 0.0, 0.0
        zpeak = self.at(0.5)[2]
        # a detour (or a loop back to the same place) is wider than a straight line: rise enough to see all of it
        self.extra = 0.0 if not DETOURS else max(0.0, zpeak - min(ZL, fit_zoom(span, a[0], 2.5)))
        zs = [self.at(smoothstep(i / 60), self.extra)[2] for i in range(61)]
        steepest = max(abs(q - p_) for p_, q in zip(zs, zs[1:])) * 60          # zoom levels per flight-length
        self.dur = min(FLY_MAX, max(FLY_MIN, self.S / SPEED, steepest / 2.4))  # never more than ~2.4 levels a second

    def when(self, frac):
        """Share of the flight time after which the view has covered `frac` of the way (so the trail keeps pace)."""
        if not hasattr(self, "_f"):
            self._u = np.linspace(0, 1, 241)
            d = max(1e-9, hav(self.a, self.b))
            f = [hav(self.a, (self.a[0] + g * (self.b[0] - self.a[0]), self.a[1] + g * (self.b[1] - self.a[1]))) / d
                 if self.S else g for g in (self.frac(smoothstep(u)) for u in self._u)]
            self._f = np.maximum.accumulate(np.array(f)) + np.arange(241) * 1e-9
        return np.interp(frac, self._f, self._u)

    def frac(self, x):
        if not self.S:
            return x
        q = self.r0 + RHO * x * self.S
        return min(1.0, max(0.0, self.w0 * (math.cosh(self.r0) * math.tanh(q) - math.sinh(self.r0)) / RHO ** 2 / self.u1))

    def at(self, x, extra=0.0):
        """x 0..1 along the flight -> (lat, lon, zoom)"""
        if self.S:
            q = self.r0 + RHO * x * self.S
            w = math.cosh(self.r0) / math.cosh(q)
            f = self.w0 * (math.cosh(self.r0) * math.tanh(q) - math.sinh(self.r0)) / RHO ** 2 / self.u1
            f, z = min(1.0, max(0.0, f)), ZL - math.log2(w)  # w = how many times wider the view is
        else:
            f, z = x, ZL
        bell = math.sin(math.pi * x) ** 2
        bow = (4 * f * (1 - f)) ** 2 * bell                                    # lean towards where the route went
        la = self.a[0] + f * (self.b[0] - self.a[0]) + bow * (self.mid[0] - (self.a[0] + self.b[0]) / 2)
        lo = self.a[1] + f * (self.b[1] - self.a[1]) + bow * (self.mid[1] - (self.a[1] + self.b[1]) / 2)
        return la, lo, z - extra * bell


def leg_path(pts, a, b, step=0.15, loop=0.35):
    """The film's trail from stop a to stop b: the GPS path with detours that come back to the same spot removed, and
    points every ~150 m (phones log few points on trains, and a tracer leaping between them looks like a sprint)."""
    way = [a] + [tuple(p) for p in pts] + [b]
    dense = [a]
    for p, q in zip(way, way[1:]):
        n = max(1, int(math.ceil(hav(p, q) / step)))
        dense += [(p[0] + (q[0] - p[0]) * k / n, p[1] + (q[1] - p[1]) * k / n) for k in range(1, n + 1)]
    out, kx = [], math.cos(math.radians(a[0]))
    for p in dense:
        if len(out) > 8:
            o = np.array(out[:-8])
            near = np.where(np.hypot((o[:, 0] - p[0]) * 111.2, (o[:, 1] - p[1]) * 111.2 * kx) < loop)[0]
            if len(near):
                out = out[:near[0] + 1]
        out.append(p)
    if hav(out[-1], b) > 0.01:
        out.append(b)
    return out


def steady(d, g, w=0.5):
    """When the tracer reaches each point of a leg (d: km along it; g: its flight segment). Keeping exactly with the camera
    makes it sprint while we're zoomed in, so lean towards an even speed *on screen*."""
    fl, t0, dur = g[3], g[1], g[2] - g[1]
    cam = fl.when(d / max(1e-9, d[-1]))
    u = cam.copy()
    zs = np.array([fl.at(smoothstep(x), fl.extra)[2] for x in np.linspace(0, 1, 121)])
    for _ in range(12):
        z = np.interp((u[1:] + u[:-1]) / 2, np.linspace(0, 1, 121), zs)
        cost = np.diff(d) * 2 ** (z - ZL)
        even = np.r_[0, np.cumsum(cost)] / max(1e-9, cost.sum())
        # ease away gently and settle gently
        even = np.interp(even, [smoothstep(x) for x in np.linspace(0, 1, 121)], np.linspace(0, 1, 121)) * 0.5 + even * 0.5
        u = 0.5 * u + 0.5 * (w * even + (1 - w) * cam)
    return t0 + np.maximum.accumulate(u) * dur


def plan_landings(pts, stops, day_starts=(), groups=None):
    """Chapters: the camera lands at each stop (street level, tilted, the spot in the lower half, clear of the photo
    cards), then lifts and glides to the next, zooming out just enough to keep the stretch between them in view.
    stops: [(ts, (lat, lon))] in time order. Returns (video time per GPS point, camera per frame, clock per frame,
    video time of each stop's landing)."""
    ts = np.array([p[0] for p in pts], float)
    ll = np.array([p[1] for p in pts], float)
    st, ends = [], []
    for t_, l_ in sorted(stops):  # one landing per place (same spot within ~25 min: one stop, held until its last)
        if st and hav(st[-1][1], l_) < 0.4 and t_ - ends[-1] < 1500:
            ends[-1] = t_
            continue
        st.append((t_, l_)); ends.append(t_)
    keep = [i for i, s_ in enumerate(st) if ts[0] < s_[0] < ts[-1]]
    anchors = [(ts[0], tuple(ll[0]))] + [st[i] for i in keep] + [(ts[-1], tuple(ll[-1]))]
    a_end = [ts[0]] + [ends[i] for i in keep] + [ts[-1]]
    if groups:  # the film: land exactly once per chapter, at the place and for the time span it names
        anchors, a_end, day_starts = [(g["t0"], tuple(g["ll"])) for g in groups], [g["t1"] for g in groups], ()
    knots_v, knots_c, segs, land_v = [], [], [], []
    v = 0.4
    for i, (c, l_) in enumerate(anchors):
        knots_v += [v, v + HOLD]; knots_c += [c, max(c + 1e-3, a_end[i] + 1)]
        land_v.append(v)
        segs.append(("hold", v, v + HOLD, l_, None))
        v += HOLD
        if i + 1 < len(anchors):
            c2, l2 = anchors[i + 1]
            m_ = (ts >= a_end[i]) & (ts <= c2)
            seg = ll[m_] if m_.sum() else np.array([l_, l2])
            seg = np.vstack([seg, [l_, l2]])
            span = hav((seg[:, 0].min(), seg[:, 1].min()), (seg[:, 0].max(), seg[:, 1].max()))
            fl = Flight(l_, l2, span, ((seg[:, 0].min() + seg[:, 0].max()) / 2, (seg[:, 1].min() + seg[:, 1].max()) / 2))
            dur = fl.dur * (groups[i].get("slow", 1.0) if groups else 1.0)
            if any(c < d_ <= c2 for d_ in day_starts):
                dur += 1.4  # a new day: time for the chapter chip
            segs.append(("fly", v, v + dur, fl, None))
            v += dur
    total = v + 0.3
    knots_c = np.maximum.accumulate(np.array(knots_c))
    vt = np.interp(ts, knots_c, knots_v)
    # between stops the trail is drawn by distance, in step with the camera (not by clock: an hour sitting in a hotel
    # would freeze it and the train ride would flash past)
    for i, g in enumerate([g for g in segs if g[0] == "fly"]):
        ii = np.where((ts > a_end[i] + 1) & (ts < anchors[i + 1][0]))[0]
        if len(ii) < 2:
            continue
        way = np.vstack([[anchors[i][1]], ll[ii], [anchors[i + 1][1]]])
        d = np.cumsum([hav(way[k], way[k + 1]) for k in range(len(way) - 1)])
        if d[-1] > 0.05:
            vt[ii] = g[1] + g[3].when(d[:-1] / d[-1]) * (g[2] - g[1])
    vt = np.maximum.accumulate(vt)
    n = int(total * FPS)
    kc, kv = np.r_[knots_c, ts], np.r_[knots_v, vt]
    o = np.lexsort((kv, kc))
    kc, kv = kc[o], np.maximum.accumulate(kv[o]) + np.arange(len(o)) * 1e-9
    cams, clk = [], np.interp(np.arange(n) / FPS, kv, kc)
    if groups:  # the film draws its own trail (see for_reel); the clock simply follows the stops
        clk = np.interp(np.arange(n) / FPS, knots_v, knots_c)
    plan_landings.flights = [g for g in segs if g[0] == "fly"]
    pad = {"top": 820, "bottom": 260, "left": 0, "right": 0}
    for k in range(n):
        t = k / FPS
        sg = next((g for g in segs if g[1] <= t < g[2]), segs[-1] if t >= segs[-1][1] else segs[0])
        if sg[0] == "hold":
            la, lo = sg[3]
            cams.append({"center": [lo, la], "zoom": ZL, "pitch": PL, "bearing": -8 + 3 * math.sin(t / 9), "padding": pad})
            continue
        fl = sg[3]
        x = smoothstep((t - sg[1]) / (sg[2] - sg[1]))
        la, lo, z = fl.at(x, fl.extra)
        up = min(1.0, (ZL - z) / 5)                                            # tilt back as the camera climbs
        cams.append({"center": [lo, la], "zoom": z, "pitch": PL - 28 * smoothstep(up), "bearing": -8 + 3 * math.sin(t / 9),
                     "padding": pad})
    return vt, cams, clk, land_v


def render(day, seconds=20.0, start=None, end=None, chips=None, out=None):
    pts = clean(comic.trail(day))
    if start:
        pts = [p for p in pts if p[0] >= start]
    if end:
        pts = [p for p in pts if p[0] <= end]
    if len(pts) < 10:
        raise SystemExit("not enough GPS points")
    vt, cams, clk = plan(pts, seconds)
    path = [[p[1][1], p[1][0]] for p in pts]
    trip = [{"path": path, "timestamps": [float(v) for v in vt]}]
    chips = chips or []
    from playwright.sync_api import sync_playwright
    from PIL import Image
    out = out or os.path.join(HERE, "cache", f"routemap-{day}.mp4")
    import imageio_ffmpeg
    enc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
                            "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", out], stdin=subprocess.PIPE)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=vulkan",
                                    "--enable-features=Vulkan", "--enable-unsafe-webgpu"])
        pg = b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1).new_page()
        pg.set_content(PAGE, wait_until="load")
        pg.wait_for_function("window.ready === true", timeout=120000)
        pg.evaluate("([t, p]) => setTrip(t, p)", [trip, []])
        t0 = time.time()
        for k, cam in enumerate(cams):
            ft = k / FPS
            a, html = 0.0, ""
            for c in chips:  # chapter chips fade in/out around their video time
                if c["at"] - 0.3 <= ft <= c["at"] + c.get("dur", 2.6) + 0.3:
                    html = c["html"]
                    a = min(1, (ft - c["at"] + 0.3) / 0.4, (c["at"] + c.get("dur", 2.6) + 0.3 - ft) / 0.4)
            pg.evaluate("([h, a]) => chip(h, a)", [html, max(0, a)])
            pg.evaluate("([cam, t]) => shot(cam, t)", [cam, ft])
            enc.stdin.write(pg.screenshot(type="jpeg", quality=93))
            if k % 60 == 0:
                print(f"routemap frame {k}/{len(cams)} {dt.datetime.fromtimestamp(clk[k], JST):%H:%M} "
                      f"z{cam['zoom']:.1f} ({time.time() - t0:.0f}s)", flush=True)
        b.close()
    enc.stdin.close(); enc.wait()
    json.dump({"clock": [float(c) for c in clk[::FPS // 10]], "fps_step": FPS // 10},
              open(out.replace(".mp4", ".json"), "w"))
    print("saved", out)
    return out


def for_reel(days, ms, seconds, out, tail=3.0, start=None, end=None, groups=None):
    """The map track for a reel: GPS of `days` (one or many), pins at each moment, a chip when a new day starts,
    then a pull-out to the whole route. Writes out.mp4 + out.json with, per frame: [progress or None, clock, head xy]."""
    pts = []
    for d in days:
        pts += clean(comic.trail(d))
    pts = clean(sorted(pts))
    if start:
        pts = [p for p in pts if p[0] >= start]
    if end:
        pts = [p for p in pts if p[0] <= end]
    if len(pts) < 10:
        raise RuntimeError("not enough GPS points")
    day_of = lambda t_: dt.datetime.fromtimestamp(t_, JST).date().isoformat()
    day_starts = [next(p[0] for p in pts if day_of(p[0]) == d) for d in days if any(day_of(p[0]) == d for p in pts)]
    if groups:
        pts = [p for p in pts if groups[0]["t0"] - 60 <= p[0] <= groups[-1]["t1"] + 60]
        legs = []
        for g, h in zip(groups, groups[1:]):
            legs.append(leg_path([p[1] for p in pts if g["t0"] < p[0] < h["t0"]], tuple(g["ll"]), tuple(h["ll"])))
            length = sum(hav(p, q) for p, q in zip(legs[-1], legs[-1][1:]))
            g["slow"] = min(1.6, max(1.0, length / max(0.1, hav(g["ll"], h["ll"])) / 1.25))  # a winding way takes longer
        groups[0]["slow"] *= 1.25   # ease into the first journey
    vt, cams, clk, land_v = plan_landings(pts, [(m["ts"], tuple(m["ll"])) for m in ms if m.get("ll")], day_starts[1:], groups)
    ts = np.array([p[0] for p in pts], float)
    trip = []
    for d in days:  # one trail per day (earlier days fade as the story moves on)
        idx = [i for i, p in enumerate(pts) if day_of(p[0]) == d]
        if len(idx) > 1:
            trip.append({"path": [[pts[i][1][1], pts[i][1][0]] for i in idx], "timestamps": [float(vt[i]) for i in idx]})
    if groups:
        trip = []
        for leg, g in zip(legs, plan_landings.flights):
            d = np.r_[0, np.cumsum([hav(p, q) for p, q in zip(leg, leg[1:])])]
            at = steady(d, g)
            trip.append({"path": [[p[1], p[0]] for p in leg], "timestamps": [float(x) for x in np.maximum.accumulate(at)]})
        for_reel.film_trip = trip
    pins = [{"ll": [m["ll"][1], m["ll"][0]], "t": float(np.interp(m["ts"], [g["t0"] for g in groups], land_v) if groups else np.interp(m["ts"], ts, vt)), "kind": m.get("kind", "photo")}
            for m in ms if m.get("ll")]
    chips, called = [], []
    if groups:  # a chapter is announced as the camera takes off for it
        for i, g in enumerate(groups):
            at = 0.0 if i == 0 else land_v[i - 1] + HOLD + 0.35   # once the last picture of the previous chapter is done
            called.append((at, g["n"]))
            chips.append({"at": at + 0.5, "dur": 2.8, "html": g["chip"]})
    elif len(days) > 1:
        import reel
        for n, d in enumerate(days, 1):
            dp = [p for p in pts if dt.datetime.fromtimestamp(p[0], JST).date().isoformat() == d]
            if not dp:
                continue
            city = reel.city_of(dp[-1][1]) or ""  # where the day ended up (not the middle of a train ride)
            chips.append({"at": max(0.0, float(np.interp(dp[0][0], ts, vt)) - 0.6), "dur": 2.4,
                          "html": f"Day {n}{' · ' + city if city else ''}<small>{reel.day_ja(n)}</small>"})
    from playwright.sync_api import sync_playwright
    import imageio_ffmpeg
    enc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
                            "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15", "-preset", "fast", out], stdin=subprocess.PIPE)
    meta = []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=vulkan",
                                    "--enable-features=Vulkan", "--enable-unsafe-webgpu"])
        pg = b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1).new_page()
        pg.set_content(PAGE, wait_until="load")
        pg.wait_for_function("window.ready === true", timeout=120000)
        pg.evaluate("([t, p]) => setTrip(t, p)", [trip, pins])
        ov = pg.evaluate("p => overview(p)", {"top": 380, "bottom": 520, "left": 110, "right": 110})
        nopad = {"top": 0, "bottom": 0, "left": 0, "right": 0}
        last = cams[-1]
        dz = max(0.01, last["zoom"] - ov["zoom"])
        t_pull = max(2.5, dz / ZOOM_RATE)
        n_tail = int((t_pull + max(1.6, tail * 0.5)) * FPS)
        allc = list(cams)
        for k in range(n_tail):  # pull out to the whole route (the summary)
            a = smoothstep(k / (t_pull * FPS))
            f = (2 ** (dz * a) - 1) / (2 ** dz - 1)   # slide sideways only as fast as the view widens
            allc.append({"center": [last["center"][0] + f * (ov["center"][0] - last["center"][0]),
                                    last["center"][1] + f * (ov["center"][1] - last["center"][1])],
                         "zoom": last["zoom"] + a * (ov["zoom"] - last["zoom"]), "pitch": last["pitch"] * (1 - a),
                         "bearing": last["bearing"] * (1 - a),
                         "padding": {k_: v_ * (1 - a) for k_, v_ in last.get("padding", nopad).items()}})
        t0 = time.time()
        for k, cam in enumerate(allc):
            ft = min(k, len(cams) - 1) / FPS
            a, html = 0.0, ""
            for c in chips:
                if c["at"] - 0.3 <= ft <= c["at"] + c["dur"] + 0.3:
                    html = c["html"]
                    a = min(1, (ft - c["at"] + 0.3) / 0.4, (c["at"] + c["dur"] + 0.3 - ft) / 0.4)
            pg.evaluate("([h, a]) => chip(h, a)", [html, max(0, a) if k < len(cams) else 0])
            head = pg.evaluate("([cam, t]) => shot(cam, t)", [cam, ft + (1e6 if k >= len(cams) else 0)])
            enc.stdin.write(pg.screenshot(type="jpeg", quality=93))
            meta.append([k / max(1, len(cams) - 1) if k < len(cams) else None, float(clk[min(k, len(cams) - 1)]),
                         head if k < len(cams) else None,
                         max((n for at, n in called if at <= ft), default=None)])
            if k % 150 == 0:
                print(f"routemap {k}/{len(allc)} ({time.time() - t0:.0f}s)", flush=True)
        b.close()
    enc.stdin.close(); enc.wait()
    json.dump(meta, open(out.replace(".mp4", ".json"), "w"))
    print("saved", out)
    return out, meta


if __name__ == "__main__":
    day = sys.argv[1]
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    hm = lambda s: dt.datetime.fromisoformat(f"{day}T{s}").replace(tzinfo=JST).timestamp() if s else None
    render(day, secs, hm(sys.argv[3] if len(sys.argv) > 3 else None), hm(sys.argv[4] if len(sys.argv) > 4 else None))
