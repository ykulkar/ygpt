"""'From space' opening for the reel: start on the whole Earth, fly in over Japan, tilt into 3D terrain over the
day's area, with English place names along the way. Rendered in a headless Chrome with MapLibre GL (globe projection).

  imagery  EOX Sentinel-2 cloudless (s2maps.eu, CC BY-NC-SA 4.0: personal use, attribution shown)
  terrain  AWS Terrain Tiles (Terrarium encoding, public)
  labels   OpenFreeMap vector tiles (OpenStreetMap data), English names
Usage: earthzoom.py DAY [seconds]  -> cache/earth-<DAY>.npz (frames) and a preview mp4"""
import datetime as dt, math, os, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402

W, H, FPS = 1080, 1920, 30

PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<link href="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.css" rel="stylesheet">
<script src="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.js"></script>
<style>html,body,#m{margin:0;width:100%;height:100%;background:#02030a}</style></head><body><div id="m"></div><script>
const NAME = ["coalesce", ["get","name:en"], ["get","name_en"], ["get","name"]];
const style = {
  version: 8, projection: {type: "globe"},
  glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sky: {"sky-color": "#02030a", "horizon-color": "#1b3a6b", "fog-color": "#0b1d3a",
        "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 8, 0]},
  sources: {
    sat: {type: "raster", tileSize: 256, maxzoom: 14, tiles: [
      "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2023_3857/default/g/{z}/{y}/{x}.jpg"]},
    dem: {type: "raster-dem", encoding: "terrarium", tileSize: 256, maxzoom: 13, tiles: [
      "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"]},
    omt: {type: "vector", url: "https://tiles.openfreemap.org/planet"}
  },
  layers: [
    {id: "bg", type: "background", paint: {"background-color": "#02030a"}},
    {id: "sat", type: "raster", source: "sat", paint: {"raster-saturation": 0.15, "raster-contrast": 0.1}},
    {id: "hill", type: "hillshade", source: "dem", paint: {"hillshade-exaggeration": 0.35}},
    {id: "boundaries", type: "line", source: "omt", "source-layer": "boundary",
     filter: ["==", ["get", "admin_level"], 2], paint: {"line-color": "rgba(255,255,255,0.45)", "line-width": 1.2}},
    {id: "countries", type: "symbol", source: "omt", "source-layer": "place", maxzoom: 3.6,
     filter: ["all", ["==", ["get", "class"], "country"], ["<=", ["coalesce", ["get", "rank"], 9], 2]],
     layout: {"text-field": NAME, "text-font": ["Noto Sans Bold"], "text-size": 30, "text-transform": "uppercase",
              "text-letter-spacing": 0.2, "text-padding": 40},
     paint: {"text-color": "#ffffff", "text-halo-color": "rgba(0,0,0,0.75)", "text-halo-width": 2.2}},
    {id: "big-cities", type: "symbol", source: "omt", "source-layer": "place", minzoom: 3.6, maxzoom: 8,
     filter: ["all", ["==", ["get", "class"], "city"], ["<=", ["coalesce", ["get", "rank"], 99], 3]],
     layout: {"text-field": NAME, "text-font": ["Noto Sans Bold"], "text-size": 28, "text-padding": 60},
     paint: {"text-color": "#ffffff", "text-halo-color": "rgba(0,0,0,0.8)", "text-halo-width": 2.4}},
    {id: "near-towns", type: "symbol", source: "omt", "source-layer": "place", minzoom: 8,
     filter: ["all", ["in", ["get", "class"], ["literal", ["city", "town"]]], ["<=", ["coalesce", ["get", "rank"], 99], 10]],
     layout: {"text-field": NAME, "text-font": ["Noto Sans Bold"], "text-size": 26, "text-padding": 80},
     paint: {"text-color": "#ffffff", "text-halo-color": "rgba(0,0,0,0.8)", "text-halo-width": 2.4}}
  ]
};
window.map = new maplibregl.Map({container: "m", style, center: [120, 20], zoom: 1.55, attributionControl: false,
  interactive: false, fadeDuration: 0, preserveDrawingBuffer: true, maxTileCacheSize: 4000});
map.on("load", () => { map.setTerrain({source: "dem", exaggeration: 1.6}); window.ready = true; });
window.here = (lon, lat, label, city) => {
  if (city) map.setFilter("near-towns", ["all", ["in", ["get", "class"], ["literal", ["city", "town"]]],
    ["<=", ["coalesce", ["get", "rank"], 99], 10], ["!=", NAME, city]]);  // the marker already names it
  map.addSource("here", {type: "geojson", data: {type: "Feature", properties: {label},
                 geometry: {type: "Point", coordinates: [lon, lat]}}});
  map.addLayer({id: "here-glow", type: "circle", source: "here",
    paint: {"circle-radius": 26, "circle-color": "#ff4d4d", "circle-opacity": 0, "circle-blur": 0.9}});
  map.addLayer({id: "here-dot", type: "circle", source: "here",
    paint: {"circle-radius": 9, "circle-color": "#ff3b3b", "circle-stroke-color": "#fff", "circle-stroke-width": 3,
            "circle-opacity": 0, "circle-stroke-opacity": 0}});
  map.addLayer({id: "here-label", type: "symbol", source: "here",
    layout: {"text-field": ["get", "label"], "text-font": ["Noto Sans Bold"], "text-size": 34, "text-offset": [0, -1.6],
             "text-anchor": "bottom", "text-allow-overlap": true},
    paint: {"text-color": "#fff", "text-halo-color": "rgba(0,0,0,0.85)", "text-halo-width": 3, "text-opacity": 0}});
};
window.reveal = (a) => {
  map.setPaintProperty("here-glow", "circle-opacity", 0.55 * a);
  map.setPaintProperty("here-dot", "circle-opacity", a); map.setPaintProperty("here-dot", "circle-stroke-opacity", a);
  map.setPaintProperty("here-label", "text-opacity", a);
};
window.shot = (cam) => new Promise(res => {
  map.jumpTo(cam);
  let done = false; const fin = () => { if (!done) { done = true; res(true); } };
  map.once("idle", fin); setTimeout(fin, 6000);
});
</script></body></html>"""


def day_center(day):
    """Centre and extent of the day's movement (median point, spread in km)."""
    pts = comic.trail(day)
    if not pts:
        return None
    lats = sorted(p[1][0] for p in pts)
    lons = sorted(p[1][1] for p in pts)
    c = (lats[len(lats) // 2], lons[len(lons) // 2])
    lo, hi = int(len(pts) * 0.05), max(0, int(len(pts) * 0.95) - 1)
    span = max(comic.km((lats[lo], lons[lo]), (lats[hi], lons[hi])), 2.0)
    return c, span


def ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def camera(t, c, z_end):
    """Camera at time t in [0,1]. Keyframes: globe -> the country fills the screen, where it slows to a gentle drift so
    you can see where on Earth you are -> dive into the day's area -> tilt into 3D."""
    lat, lon = c
    keys = [(0.00, 1.55), (0.28, 4.3), (0.55, 5.0), (0.85, z_end), (1.00, z_end + 0.25)]  # (time, zoom)
    for (t0, z0), (t1, z1) in zip(keys, keys[1:]):
        if t <= t1:
            zoom = z0 + (z1 - z0) * ease((t - t0) / (t1 - t0))
            break
    turn = ease(min(1, t / 0.28))  # the Earth turns to bring the country round while we approach
    lon_t = (lon - 75) + 75 * turn
    lat_t = 10 + (lat - 10) * turn
    pitch = 62 * ease((t - 0.62) / 0.38)
    bearing = -28 * ease((t - 0.62) / 0.38)
    return {"center": [lon_t, lat_t], "zoom": zoom, "pitch": pitch, "bearing": bearing}


def render(day, seconds=6.0):
    from playwright.sync_api import sync_playwright
    cz = day_center(day)
    if not cz:
        return None
    c, span = cz
    z_end = max(10.0, min(13.2, 14.6 - math.log2(span)))  # fit the day's area
    n = int(seconds * FPS)
    frames = []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=vulkan",
                                    "--enable-features=Vulkan", "--enable-unsafe-webgpu"])
        pg = b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1).new_page()
        pg.set_content(PAGE, wait_until="load")
        pg.wait_for_function("window.ready === true", timeout=120000)
        try:
            import reel
            city = reel.city_of(c) or ""
        except Exception:
            city = ""
        pg.evaluate("([lon, lat, l, cty]) => here(lon, lat, l, cty)", [c[1], c[0], f"📍 {city}" if city else "📍 we are here", city])
        t0 = time.time()
        for k in range(n):
            t = k / (n - 1)
            pg.evaluate("a => reveal(a)", ease((t - 0.78) / 0.15))  # the marker appears as we land
            pg.evaluate("cam => shot(cam)", camera(t, c, z_end))
            frames.append(np.frombuffer(pg.screenshot(type="jpeg", quality=92), np.uint8))
            if k % 30 == 0:
                print(f"earth frame {k}/{n} ({time.time() - t0:.0f}s)", flush=True)
        b.close()
    from PIL import Image
    import io
    imgs = [np.asarray(Image.open(io.BytesIO(f.tobytes())).convert("RGB")) for f in frames]
    return imgs


COUNTRY_JA = {"Japan": "日本", "South Korea": "대한민국", "China": "中国", "Taiwan": "臺灣", "Thailand": "ประเทศไทย",
              "India": "भारत", "United States": "", "France": "", "Italy": "", "Spain": ""}


def country_of(c):
    import requests
    try:
        r = requests.get("https://nominatim.openstreetmap.org/reverse", timeout=20, headers={"User-Agent": comic.UA},
                         params={"lat": c[0], "lon": c[1], "format": "json", "zoom": 3, "accept-language": "en"}).json()
        return r.get("address", {}).get("country", "")
    except Exception:
        return ""


def country_title(img_arr, name, a):
    """Big country name over the slow country-level part of the zoom."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    if not name or a <= 0.01:
        return img_arr
    im = Image.fromarray(img_arr).convert("RGBA")
    lay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.text((W / 2, 300), name.upper(), font=ImageFont.truetype("/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc", 120,
           index=0), fill=(255, 255, 255, 255), anchor="mm")
    ja = COUNTRY_JA.get(name, "")
    if ja:
        d.text((W / 2, 430), ja, font=ImageFont.truetype("/usr/share/fonts/opentype/noto/NotoSerifCJK-Black.ttc", 80,
               index=0), fill=(255, 225, 200, 255), anchor="mm")
    glow = lay.filter(ImageFilter.GaussianBlur(10))
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 170), (0, 0), glow.split()[3])
    for l2 in (shadow, lay):
        l2.putalpha(l2.split()[3].point(lambda v: int(v * a)))
        im.alpha_composite(l2)
    return np.asarray(im.convert("RGB"))


def caption(img_arr):
    """Credit line for the imagery and data, bottom corner."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.fromarray(img_arr)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 18)
    d.text((W - 16, H - 16), "Sentinel-2 cloudless by EOX (Copernicus data) · © OpenStreetMap · AWS Terrain Tiles",
           font=f, fill=(220, 220, 220), anchor="rd")
    return np.asarray(im)


if __name__ == "__main__":
    day = sys.argv[1]
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
    imgs = render(day, secs)
    out = os.path.join(HERE, "cache", f"earth-{day}.npz")
    cz = day_center(day)
    country = country_of(cz[0]) if cz else ""
    n = len(imgs)

    def finish(k, i):  # country title fades in as the country fills the screen, out before the dive
        t = k / max(1, n - 1)
        a = ease((t - 0.22) / 0.08) * (1 - ease((t - 0.56) / 0.08))
        return caption(country_title(i, country, a))
    imgs = [finish(k, i) for k, i in enumerate(imgs)]
    np.savez_compressed(out, frames=np.stack(imgs))
    import imageio_ffmpeg, subprocess
    prev = os.path.join(HERE, "cache", f"earth-{day}.mp4")
    enc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt",
                            "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt",
                            "yuv420p", "-crf", "20", prev], stdin=subprocess.PIPE)
    for i in imgs:
        enc.stdin.write(i.tobytes())
    enc.stdin.close(); enc.wait()
    print("saved", out, prev, len(imgs), "frames")
