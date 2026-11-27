#!/usr/bin/env python3
"""yGPT price watcher: M4 MacBook Air 24GB/1TB.

Scans deal feeds (9to5Toys, AppleInsider, Slickdeals) for M4 MacBook Air deals
with >=24GB RAM and 1TB at or below what you paid, and pushes new ones to the phone.
Optional: set BESTBUY_API_KEY in ~/.config/price-watch.conf for exact Best Buy prices
(free key from https://developer.bestbuy.com).
"""
import html, json, re, subprocess, urllib.parse, urllib.request
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

PAID = 1599                 # pre-tax price paid at Best Buy (Oct 25, 2026)
DEADLINE = date(2026, 11, 9)  # Best Buy price-match/return window (standard members)
UA = {"User-Agent": "ygpt-price-watch/0.1 (personal use)"}
FEEDS = {
    "9to5Toys": "https://9to5toys.com/feed/",
    "AppleInsider": "https://appleinsider.com/rss/news/",
    "Slickdeals": "https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals&searchin=first&rss=1&q=macbook+air+m4",
}
STATE = Path.home() / ".local/state/price-watch.json"
CONF = {}
for f in (Path.home() / ".config/health-monitor.conf", Path.home() / ".config/price-watch.conf"):
    if f.exists():
        CONF.update(re.findall(r"(?m)^(\w+)=(.*)$", f.read_text()))


def fetch(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode("utf-8", "ignore")


def push(title, msg, url="", priority="high"):
    topic = CONF.get("NTFY_TOPIC")
    print(f"{title}: {msg} {url}")
    if topic:
        h = ["-H", f"Title: {title}", "-H", f"Priority: {priority}", "-H", "Tags: chart_with_downwards_trend"]
        if url:
            h += ["-H", f"Click: {url}"]
        subprocess.run(["curl", "-s", "-m", "15", *h, "-d", msg, f"https://ntfy.sh/{topic}"],
                       stdout=subprocess.DEVNULL, check=False)


def matches(text):
    t = text.lower()
    return ("macbook air" in t and "m4" in t and re.search(r"\b1\s?tb\b", t)
            and re.search(r"\b(24|32)\s?gb\b", t))


def prices(text):
    return [float(p.replace(",", "")) for p in re.findall(r"\$\s?(\d,?\d{3}|\d{3})(?:\.\d{2})?", text)
            if 700 <= float(p.replace(",", "")) <= 2500]


def feed_deals():
    out = []
    for name, url in FEEDS.items():
        try:
            x = fetch(url)
        except Exception as e:
            print(f"{name} failed: {e}")
            continue
        for it in re.findall(r"<item>(.*?)</item>", x, re.S):
            g = lambda tag: html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", " ",
                            (re.search(f"<{tag}>(.*?)</{tag}>", it, re.S) or [None, ""])[1])).strip()
            title, desc, link = g("title"), g("description"), g("link")
            try:                                   # ignore stale posts (feeds keep old deals)
                if (datetime.now(timezone.utc) - parsedate_to_datetime(g("pubDate"))).days > 3:
                    continue
            except Exception:
                continue
            if matches(title + " " + desc[:600]):
                p = prices(title) or prices(desc[:600])
                if p and min(p) <= PAID - 25:
                    out.append((link, f"{name}: {title[:140]}", min(p)))
    return out


def bestbuy_deals():
    key = CONF.get("BESTBUY_API_KEY")
    if not key:
        return []
    q = "(search=macbook&search=air&search=m4&search=24GB&search=1TB)"
    url = (f"https://api.bestbuy.com/v1/products{urllib.parse.quote(q, safe='()=&')}"
           f"?show=sku,name,salePrice,regularPrice,url&pageSize=20&format=json&apiKey={key}")
    try:
        items = json.loads(fetch(url)).get("products", [])
    except Exception as e:
        print(f"Best Buy API failed: {e}")
        return []
    return [(f"bb:{p['sku']}:{p['salePrice']}", f"Best Buy: {p['name'][:120]}", p["salePrice"])
            for p in items if p.get("salePrice") and p["salePrice"] <= PAID - 25 and matches(p["name"])]


def main():
    seen = set(json.loads(STATE.read_text())) if STATE.exists() else set()
    today = date.today()
    days_left = (DEADLINE - today).days
    for key, what, price in feed_deals() + bestbuy_deals():
        if key in seen:
            continue
        seen.add(key)
        save = PAID - price
        when = (f"Claim from Best Buy within {days_left} day(s) (by {DEADLINE:%b %d})" if days_left >= 0
                else "Your standard Best Buy window has passed; check if you're a Plus/Total member")
        link = key if key.startswith("http") else ""
        push(f"📉 MacBook Air deal: ${price:,.0f} (save ${save:,.0f})", f"{what}\n{when}", link)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(sorted(seen)))
    if days_left in (3, 1):  # reminders as the window closes
        push("⏰ Best Buy MacBook window closing",
             f"{days_left} day(s) left to price-match or return your MacBook Air (paid ${PAID:,} + tax).", priority="default")


if __name__ == "__main__":
    main()
