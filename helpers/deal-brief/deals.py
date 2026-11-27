#!/usr/bin/env python3
"""Daily electronics deal brief: read public deal feeds, let a small local model
extract price/discount, keep substantial drops, push ONE notification."""
import html, json, re, sqlite3, subprocess, sys, time
from datetime import datetime
from pathlib import Path

import requests
import yaml

HOME = Path(__file__).resolve().parent
CFG = yaml.safe_load((HOME / "config.yaml").read_text())
UA = {"User-Agent": "ygpt-deal-brief/0.1 (personal daily digest)", "Accept-Encoding": "gzip, deflate"}
LOG = HOME / "logs" / f"{datetime.now():%Y-%m-%d}.log"


def log(msg):
    line = f"{datetime.now():%H:%M:%S} {msg}"
    print(line)
    with LOG.open("a") as f:
        f.write(line + "\n")


def notify(msg, title, url="", priority=3, tags=""):
    subprocess.run([str(Path.home() / ".local/bin/notify"), msg, title, url, str(priority), tags], check=False)


def feed(url):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for blk in re.findall(r"<(?:item|entry)\b(.*?)</(?:item|entry)>", r.text, re.S):
        t = re.search(r"<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", blk, re.S)
        l = re.search(r"<link[^>]*href=\"([^\"]+)\"|<link>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</link>", blk, re.S)
        d = re.search(r"<(?:description|content)[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</(?:description|content)>", blk, re.S)
        if t and l:
            clean = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(s or "")))).strip()
            out.append({"title": clean(t.group(1)), "link": html.unescape((l.group(1) or l.group(2) or "").strip()),
                        "desc": clean(d.group(1))[:600] if d else ""})
    return out


def collect():
    sources = [("r/buildapcsales", "https://www.reddit.com/r/buildapcsales/new/.rss?limit=100"),
               ("Slickdeals", "https://slickdeals.net/newsearch.php?mode=frontpage&searcharea=deals&searchin=first&rss=1"),
               ("Slickdeals", "https://slickdeals.net/newsearch.php?mode=popdeals&searcharea=deals&searchin=first&rss=1"),
               ("DealNews", "https://www.dealnews.com/c142/Electronics/?rss=1")]
    sources += [("Slickdeals", f"https://slickdeals.net/newsearch.php?q={requests.utils.quote(q)}"
                               "&searcharea=deals&searchin=first&rss=1") for q in CFG.get("slickdeals_search", [])]
    items, failed = {}, []
    for name, url in sources:
        try:
            for it in feed(url):
                it["source"] = name
                items.setdefault(it["link"], it)
            time.sleep(1.5)
        except Exception as e:
            failed.append(name)
            log(f"source failed: {name}: {e}")
    log(f"collected {len(items)} unique deals from {len(sources)} feeds")
    return list(items.values()), failed


def category(title):
    t = f" {title.lower()} "
    for cat, words in CFG["categories"].items():
        if any(w.lower() in t for w in words):
            return cat
    return None


def extract(it):
    cats = ", ".join(CFG["categories"])
    prompt = f"""Extract facts from this deal post. Return ONLY JSON:
{{"category": "<exactly one of: {cats}, none>",
  "product": "<short product name, max 8 words>", "store": "<store or empty>",
  "price": <sale price in USD as number or null>, "was": <regular/list price as number or null>,
  "discount_pct": <percent off as number or null>, "all_time_low": <true only if the text says lowest/all-time/historic low>}}
If was-price is missing but the text states a percent off, fill discount_pct. Do not guess numbers that aren't in the text.
category rules: the deal must BE that kind of product. A laptop or prebuilt PC is not "RAM" or "GPU" or "SSD";
a TV or game console is not "Monitor"; motherboards, bundles, cases, cables, docks, backpacks, stands,
screen protectors and other accessories are "none". Desktops, mini PCs and Mac mini/Studio are not "Laptop" (use "none").
Store-wide or multi-product sales ("up to X% off", "deals on TVs") are "none": the post must be ONE specific product.

TITLE: {it['title']}
TEXT: {it['desc']}"""
    r = requests.post("http://localhost:11434/api/generate", timeout=120, json={
        "model": CFG["model"], "prompt": prompt, "format": "json", "stream": False, "think": False,
        "options": {"temperature": 0, "num_ctx": 2048}})
    r.raise_for_status()
    d = json.loads(r.json()["response"])
    price, was = d.get("price"), d.get("was")
    if isinstance(price, (int, float)) and isinstance(was, (int, float)) and was > 2.5 * price:
        was = d["was"] = None; d["discount_pct"] = 0                 # implausible "regular price"
    if isinstance(price, (int, float)) and isinstance(was, (int, float)) and was > price > 0:
        d["discount_pct"] = round(100 * (1 - price / was))     # trust the arithmetic, not the model's %
    pct = d.get("discount_pct")
    if not isinstance(pct, (int, float)) or not 0 < pct <= 80:  # "130% off" etc. are misreads
        d["discount_pct"] = 0
    return d


def main():
    con = sqlite3.connect(HOME / "seen.db")
    con.execute("create table if not exists seen (link text primary key, day text)")
    seen = {r[0] for r in con.execute("select link from seen")}
    items, failed = collect()
    cand = [dict(it, cat=category(it["title"])) for it in items if it["link"] not in seen]
    cand = [c for c in cand if c["cat"] and not re.search(r"(?i)\bup to \d+ ?% off|\bdeals on\b|\bsale event\b", c["title"])]
    log(f"{len(cand)} new deals in watched categories")

    good = []
    for c in cand:
        try:
            d = extract(c)
        except Exception as e:
            log(f"extract failed: {c['title'][:60]}: {e}")
            continue
        pct, price = d.get("discount_pct") or 0, d.get("price")
        cat = d.get("category") if d.get("category") in CFG["categories"] else None
        c["cat"] = cat or "none"
        ok = (cat is not None and (pct >= CFG["min_discount_pct"] or d.get("all_time_low"))
              and isinstance(price, (int, float)) and CFG.get("min_price", 0) <= price <= CFG["max_price"])
        log(f"  {'✓' if ok else '·'} {pct:>3}% ${price} [{c['cat']}] {c['title'][:70]}")
        if ok:
            good.append(dict(c, **d, pct=pct))
        con.execute("insert or ignore into seen values (?, ?)", (c["link"], datetime.now().strftime("%F")))
    con.commit()

    good.sort(key=lambda g: (bool(g.get("all_time_low")), g["pct"]), reverse=True)
    top = good[: CFG["top_n"]]
    if top:
        lines = []
        for g in top:
            price = f"${g['price']:,.0f}" if isinstance(g.get("price"), (int, float)) else "?"
            off = f"−{g['pct']:.0f}%" if g["pct"] else "low"
            atl = " ⭐ATL" if g.get("all_time_low") else ""
            store = f" ({g['store']})" if g.get("store") else ""
            lines.append(f"{off} · {price} · {g['product'] or g['title'][:50]}{store}{atl}")
        more = f"\n+{len(good) - len(top)} more" if len(good) > len(top) else ""
        notify("\n".join(lines) + more + "\nTap = best deal · ⭐ATL = all-time low",
               f"🛒 Electronics deals ({len(good)})", top[0]["link"], 3, "shopping_cart")
    else:
        notify(f"Checked {len(items)} deals; nothing ≥{CFG['min_discount_pct']}% off in your categories today.",
               "🛒 Electronics deals: quiet day", "", 2, "shopping_cart")
    if failed:
        log(f"failed sources: {failed}")
    log(f"done: {len(good)} substantial, {len(top)} sent")


if __name__ == "__main__":
    sys.exit(main())
