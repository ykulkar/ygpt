"""Export a day's route animation from Dawarich's Video Studio with a headless Chrome (the studio renders in the
browser via WebCodecs; the server cannot make one). Usage: dawarich_video.py DAY [OUT.mp4]"""
import base64, datetime as dt, os, re, sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = "http://localhost:3010"
JST = ZoneInfo("Asia/Tokyo")


def creds():
    for line in open(os.path.expanduser("~/dawarich/credentials.txt")):
        m = re.match(r"(\S+@\S+)\s+password:\s*(\S+)", line)
        if m:
            return m.group(1), m.group(2)
    raise SystemExit("no Dawarich login in ~/dawarich/credentials.txt")


LOOK = {"theme": "neon_cyberpunk", "fog_color": "#120a2e", "fog_opacity": "90", "track_color": "#ff4fd8",
        "track_width": "170"}  # teamLab-ish: deep indigo night, a glowing magenta trail


def export(day, out, theme=None, mode="fog", start=None, look=None, timeout_s=900, tries=2):
    """Export with one retry: the headless browser occasionally stalls."""
    for i in range(tries):
        try:
            return _export(day, out, theme, mode, start, look, timeout_s)
        except Exception as e:
            if i == tries - 1:
                raise
            print(f"dawarich export attempt {i + 1} failed ({type(e).__name__}); retrying")


def _export(day, out, theme=None, mode="fog", start=None, look=None, timeout_s=900):
    look = dict(look) if look else dict(LOOK)
    theme = theme or look.pop("theme", None)
    mode = look.pop("mode", mode)
    from playwright.sync_api import sync_playwright
    d0 = dt.datetime.fromisoformat(day).replace(tzinfo=JST)
    end = d0 + dt.timedelta(days=1) - dt.timedelta(seconds=1)
    start = start or d0  # may be earlier than the day: the trip-so-far export spans from the first day
    email, pw = creds()
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True,
                              args=["--enable-gpu", "--ignore-gpu-blocklist", "--use-angle=vulkan",
                                    "--enable-features=Vulkan", "--enable-unsafe-webgpu"])
        pg = b.new_context(viewport={"width": 1400, "height": 1000}, timezone_id="Asia/Tokyo", color_scheme="dark",
                           locale="en-GB").new_page()
        pg.goto(f"{BASE}/users/sign_in")
        pg.fill("input[name='user[email]']", email)
        pg.fill("input[name='user[password]']", pw)
        pg.click("input[type=submit], button[type=submit]")
        pg.wait_for_load_state("networkidle")
        pg.goto(f"{BASE}/map/v2?start_at={start.isoformat()}&end_at={end.isoformat()}".replace("+", "%2B"))
        pg.wait_for_load_state("networkidle")
        pg.wait_for_timeout(4000)
        pg.evaluate("document.dispatchEvent(new CustomEvent('video-studio:open'))")
        btn = pg.locator("[data-video-studio-target='renderButton']")
        btn.wait_for(state="visible", timeout=60000)
        pg.wait_for_function("el => !el.disabled", arg=btn.element_handle(), timeout=120000)
        sw = pg.locator("[data-video-studio-target='themeSwatch']")
        names = [sw.nth(i).get_attribute("data-theme-key") for i in range(sw.count())]
        if theme and theme in names:
            sw.nth(names.index(theme)).evaluate("el => el.click()")  # it sits in a collapsed panel
            pg.wait_for_timeout(1500)
            pg.wait_for_function("el => !el.disabled", arg=btn.element_handle(), timeout=120000)
        if mode:  # "fog": unvisited streets stay dark, the day's trail glows (the look of the hand-made export)
            pg.locator(f"[data-video-studio-target='visualizationMode'][data-visualization-mode='{mode}']").click()
            pg.wait_for_timeout(1500)
            pg.wait_for_function("el => !el.disabled", arg=btn.element_handle(), timeout=120000)
        for k, v in look.items():  # colours and widths, set the way the studio's own inputs do
            pg.evaluate("""([k, v]) => { const el = document.querySelector(`[data-setting='${k}']`);
                if (!el) return; el.value = v; el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true})); }""", [k, v])
            pg.wait_for_timeout(300)
        pg.wait_for_function("el => !el.disabled", arg=btn.element_handle(), timeout=120000)
        # no "https://dawarich.app" watermark (the toggle sits in a collapsed panel, so flip it in the page)
        pg.evaluate("""() => { const t = document.querySelector("input[data-setting='watermark']");
            if (t && t.checked) { t.checked = false; t.dispatchEvent(new Event('change', {bubbles: true})); } }""")
        pg.wait_for_timeout(3000)
        pg.wait_for_function("el => !el.disabled", arg=btn.element_handle(), timeout=120000)
        btn.evaluate("el => el.click()")  # a JS click: the studio panel can make Playwright think it's covered
        dl = pg.locator("[data-video-studio-target='downloadButton']")
        pg.wait_for_function("el => el.getAttribute('href')", arg=dl.element_handle(), timeout=timeout_s * 1000)
        href = dl.get_attribute("href")
        data = pg.evaluate("""async (u) => { const b = await (await fetch(u)).blob();
            return await new Promise(r => { const f = new FileReader(); f.onload = () => r(f.result.split(',')[1]); f.readAsDataURL(b); }); }""", href)
        open(out, "wb").write(base64.b64decode(data))
        status = pg.locator("[data-video-studio-target='status']").text_content()
        b.close()
    print("saved", out, os.path.getsize(out), "bytes", (status or "").strip()[:80])
    return out


if __name__ == "__main__":
    day = sys.argv[1]
    export(day, sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "cache", f"route-{day}.mp4"))
