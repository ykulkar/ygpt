"""pop-os homepage: app tiles with live up/down status. Stdlib only."""
import csv, glob, json, os, socket, time
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TS = "ygpt.example.ts.net"
APPS = [  # name, emoji, description, link, internal health check (host, port)
  ("Japan Food Map", "🍜", "Trip food log", f"https://{TS}:8443", ("127.0.0.1", 3020)),
  ("Dawarich", "🗺️", "Location history & timeline", f"https://{TS}", ("127.0.0.1", 3010)),
  ("Home Assistant", "🏠", "Smart home", f"http://{TS}:8123", ("127.0.0.1", 8123)),
  ("Jellyfin", "🎬", "Movies, shows & music", f"http://{TS}:8096", ("127.0.0.1", 8096)),
  ("AdGuard Home", "🛡️", "Ad & tracker blocker", "http://100.68.34.0:3001", ("100.68.34.0", 3001)),
  ("Immich", "📷", "Photo backup from your phone", f"https://{TS}:2283", ("127.0.0.1", 2283)),
  ("Comics", "📖", "Every trip comic (and demos)", f"https://{TS}:8446/comics", ("127.0.0.1", 3030)),
  ("Trip map", "🗺️", "Japan highlights, pinned where they were taken", f"https://{TS}:8446/trip-map", ("127.0.0.1", 3030)),
  ("Trip Copilot", "🧭", "Japan trip alerts · pause, plan & log", f"https://{TS}:8445/copilot/?t=YOUR-TOKEN", ("127.0.0.1", 8790)),
  ("Trip alerts feed", "🔔", "ntfy · every alert sent to the phones", f"https://{TS}:8445/trip-YOUR-TOPIC", ("127.0.0.1", 2586)),
  ("Guide me here", "🎧", "Spoken guide for where you are now · arrives in ntfy in ~1 min", f"https://{TS}:8445/guide/now?t=YOUR-TOKEN", ("127.0.0.1", 8791)),
]

def up(hp):
    try:
        socket.create_connection(hp, timeout=1.5).close(); return True
    except OSError:
        return False

# thresholds mirror ~/.local/bin/health-monitor.sh
LIM = {"cpu": (75, 85), "gpu": (75, 85), "ssd": (60, 70), "disk": (80, 90), "mem": (20, 10)}
HIST = "/hoststate/health-temps.csv"

def hwmon(name):
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            if open(f"{d}/name").read().strip() == name:
                return round(int(open(f"{d}/temp1_input").read()) / 1000)
        except OSError:
            pass

def level(v, warn, bad, low=False):
    if v is None: return "unknown"
    if low: return "critical" if v < bad else "warning" if v < warn else "good"
    return "critical" if v >= bad else "warning" if v >= warn else "good"

def health():
    mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
    mem_av = round(mi["MemAvailable"] * 100 / mi["MemTotal"])
    st = os.statvfs("/hostroot"); disk = round((1 - st.f_bavail / st.f_blocks) * 100)
    load = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
    up = float(open("/proc/uptime").read().split()[0])
    rows = []
    try:
        with open(HIST) as f:
            rows = list(csv.DictReader(f))
    except OSError:
        pass
    last = rows[-1] if rows else {}
    num = lambda v: float(v) if v not in (None, "") else None
    gpu, gutil = num(last.get("gpu_c")), num(last.get("gpu_util_pct"))
    cut = (datetime.now() - timedelta(hours=24)).isoformat()
    h = [r for r in rows if r["time"] >= cut][::3]  # ~6 min resolution
    cpu, ssd = hwmon("k10temp"), hwmon("nvme")
    m = lambda k, v, unit, low=False: {"value": v, "unit": unit, "status": level(v, *LIM[k], low=low)}
    out = {"cpu": m("cpu", cpu, "°C"), "gpu": m("gpu", gpu, "°C"), "ssd": m("ssd", ssd, "°C"),
           "mem": m("mem", mem_av, "% free", True), "disk": m("disk", disk, "% used"),
           "gpu_util": gutil, "load": load, "cores": os.cpu_count(), "uptime_h": round(up / 3600, 1),
           "gpu_age_min": round((datetime.now() - datetime.fromisoformat(last["time"])).seconds / 60) if last else None,
           "top": last.get("top_process"),
           "history": [{"t": r["time"], "cpu": num(r["cpu_c"]), "gpu": num(r["gpu_c"])} for r in h]}
    out["overall"] = max((v["status"] for v in out.values() if isinstance(v, dict) and "status" in v),
                         key=["unknown", "good", "warning", "critical"].index)
    return out

PAGE = open("/app/index.html", encoding="utf-8").read()

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, body, ctype, code=200):
        b = body.encode(); self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", len(b))
        self.send_header("Cache-Control", "no-cache"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/api/status":
            with ThreadPoolExecutor(8) as ex:
                st = list(ex.map(up, [a[4] for a in APPS]))
            self.send(json.dumps([{"name": a[0], "icon": a[1], "desc": a[2], "url": a[3], "up": s}
                                  for a, s in zip(APPS, st)], ensure_ascii=False), "application/json")
        elif self.path == "/api/health":
            self.send(json.dumps(health()), "application/json")
        elif self.path == "/manifest.json":
            self.send(json.dumps({"name": "pop-os", "short_name": "pop-os", "start_url": "/", "display": "standalone",
                                  "background_color": "#101418", "theme_color": "#101418"}), "application/manifest+json")
        elif self.path in ("/comics", "/comics/"):
            import html as _h
            fs = sorted([f for f in os.listdir("/comics") if f.endswith(".png")], reverse=True)
            items = "".join(f'<a href="/comics/{_h.escape(f)}"><img src="/comics/{_h.escape(f)}" loading=lazy><div>{_h.escape(f[:-4])}</div></a>' for f in fs)
            self.send("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Comics</title>"
                      "<style>body{font:15px system-ui;background:#fdf6e3;margin:12px}a{display:block;margin:0 0 18px;color:#333;text-decoration:none}"
                      "img{width:100%;max-width:540px;border:2px solid #222;border-radius:6px}</style><h2>📖 Comics</h2>" + (items or "No comics yet."),
                      "text/html; charset=utf-8")
        elif self.path.startswith("/comics/"):
            fn = os.path.basename(self.path[len("/comics/"):].split("?")[0])
            fp = os.path.join("/comics", fn)
            if fn and os.path.isfile(fp) and fn.endswith((".png", ".jpg", ".pdf", ".html")):
                b = open(fp, "rb").read()
                ct = {"png": "image/png", "jpg": "image/jpeg", "pdf": "application/pdf", "html": "text/html; charset=utf-8"}[fn.rsplit(".", 1)[1]]
                self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Content-Length", len(b))
                self.send_header("Cache-Control", "no-cache"); self.end_headers(); self.wfile.write(b)
            else:
                self.send("not found", "text/plain", 404)
        elif self.path in ("/trip-map", "/trip-map/"):
            try:
                self.send(open("/comics/trip-map.html", encoding="utf-8").read(), "text/html; charset=utf-8")
            except OSError:
                self.send("No trip highlights yet - the map fills in during the trip.", "text/plain", 404)
        elif self.path in ("/", "/index.html"):
            self.send(PAGE, "text/html; charset=utf-8")
        else:
            self.send("not found", "text/plain", 404)

ThreadingHTTPServer(("127.0.0.1", 3030), H).serve_forever()
