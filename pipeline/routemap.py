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
#chip{position:absolute;left:50%;top:150px;transform:translateX(-50%);font:600 46px 'Noto Serif','Georgia',serif;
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
      {id: "build", type: "fill", source: "omt", "source-layer": "building", minzoom: 14,
        paint: {"fill-color": "#d9ccb2", "fill-outline-color": "#b8a88c"}},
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
      {id: "pois", type: "symbol", source: "omt", "source-layer": "poi", minzoom: 14.5,
        filter: ["in", ["get", "class"], ["literal", ["place_of_worship", "attraction", "castle", "museum", "park"]]],
        layout: {"text-field": NAME, "text-font": ["Noto Sans Italic"], "text-size": 24, "text-padding": 30},
        paint: {"text-color": "#7a2a20", "text-halo-color": PAPER, "text-halo-width": 2.5}}]}});
let overlay, TRIP = [], PINS = [];
map.on("load", () => {
  overlay = new deck.MapboxOverlay({interleaved: false, layers: []});
  map.addControl(overlay);
  window.ready = true;
});
window.setTrip = (path, pins) => { TRIP = path; PINS = pins; };
function layers(t) {
  const head = TRIP.length ? (() => { let i = 0; while (i < TRIP[0].timestamps.length - 1 && TRIP[0].timestamps[i + 1] <= t) i++;
    const ts = TRIP[0].timestamps, p = TRIP[0].path, j = Math.min(i + 1, ts.length - 1);
    const w = ts[j] > ts[i] ? Math.min(1, Math.max(0, (t - ts[i]) / (ts[j] - ts[i]))) : 0;
    return [p[i][0] + w * (p[j][0] - p[i][0]), p[i][1] + w * (p[j][1] - p[i][1])]; })() : null;
  window.HEAD = head;
  const base = {data: TRIP, getPath: d => d.path, getTimestamps: d => d.timestamps, currentTime: t,
                trailLength: 1e9, capRounded: true, jointRounded: true, widthUnits: "pixels"};
  return [
    new deck.TripsLayer({...base, id: "glow", getColor: [200, 40, 30, 70], getWidth: 26}),
    new deck.TripsLayer({...base, id: "ink", getColor: [158, 30, 24], getWidth: 7}),
    new deck.TripsLayer({...base, id: "fresh", getColor: [255, 120, 80], getWidth: 7, trailLength: 2400, fadeTrail: true}),
    new deck.ScatterplotLayer({id: "pins", data: PINS.filter(p => p.t <= t), getPosition: p => p.ll,
      getRadius: 13, radiusUnits: "pixels", getFillColor: [244, 236, 218], getLineColor: [158, 30, 24],
      lineWidthUnits: "pixels", getLineWidth: 5, stroked: true}),
    new deck.ScatterplotLayer({id: "head-glow", data: head ? [head] : [], getPosition: d => d, getRadius: 34,
      radiusUnits: "pixels", getFillColor: [255, 90, 60, 80]}),
    new deck.ScatterplotLayer({id: "head", data: head ? [head] : [], getPosition: d => d, getRadius: 11,
      radiusUnits: "pixels", getFillColor: [200, 30, 24], getLineColor: [255, 255, 255], stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 4})];
}

window.overview = (pad) => { let w=180,s=90,e=-180,n=-90; for (const p of TRIP[0].path) { w=Math.min(w,p[0]); e=Math.max(e,p[0]); s=Math.min(s,p[1]); n=Math.max(n,p[1]); }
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


def for_reel(days, ms, seconds, out, tail=3.0, start=None):
    """The map track for a reel: GPS of `days` (one or many), pins at each moment, a chip when a new day starts,
    then a pull-out to the whole route. Writes out.mp4 + out.json with, per frame: [progress or None, clock, head xy]."""
    pts = []
    for d in days:
        pts += clean(comic.trail(d))
    pts = clean(sorted(pts))
    if start:
        pts = [p for p in pts if p[0] >= start]
    if len(pts) < 10:
        raise RuntimeError("not enough GPS points")
    vt, cams, clk = plan(pts, seconds)
    ts = np.array([p[0] for p in pts], float)
    trip = [{"path": [[p[1][1], p[1][0]] for p in pts], "timestamps": [float(v) for v in vt]}]
    pins = [{"ll": [m["ll"][1], m["ll"][0]], "t": float(np.interp(m["ts"], ts, vt))} for m in ms if m.get("ll")]
    chips = []
    if len(days) > 1:
        import reel
        for n, d in enumerate(days, 1):
            dp = [p for p in pts if dt.datetime.fromtimestamp(p[0], JST).date().isoformat() == d]
            if not dp:
                continue
            city = reel.city_of(dp[-1][1]) or ""  # where the day ended up (not the middle of a train ride)
            chips.append({"at": float(np.interp(dp[0][0], ts, vt)), "dur": 2.2,
                          "html": f"Day {n}{' · ' + city if city else ''}<small>{reel.day_ja(n)}</small>"})
    from playwright.sync_api import sync_playwright
    import imageio_ffmpeg
    enc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(FPS),
                            "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", out], stdin=subprocess.PIPE)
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
        n_tail = int(tail * FPS)
        last = cams[-1]
        allc = list(cams)
        for k in range(n_tail):  # pull out to the whole route (the summary)
            a = 0.5 - 0.5 * math.cos(math.pi * min(1, k / (n_tail * 0.55)))
            allc.append({"center": [last["center"][0] + a * (ov["center"][0] - last["center"][0]),
                                    last["center"][1] + a * (ov["center"][1] - last["center"][1])],
                         "zoom": last["zoom"] + a * (ov["zoom"] - last["zoom"]), "pitch": last["pitch"] * (1 - a),
                         "bearing": last["bearing"] * (1 - a)})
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
                         head if k < len(cams) else None])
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
