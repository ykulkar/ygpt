#!/usr/bin/env python3
"""yGPT research digest: new AI-evals / model-behavior papers and lab posts,
ranked and summarized by a local Ollama model, pushed to the phone each morning."""
import html, json, re, subprocess, sys, time, urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
import yaml

HOME = Path(__file__).resolve().parent
CFG = yaml.safe_load((HOME / "config.yaml").read_text())
SEEN_FILE = HOME / "seen.json"
OLLAMA = "http://localhost:11434"
UA = {"User-Agent": "ygpt-research-digest/0.1 (personal use)"}
NOW = datetime.now(timezone.utc)
CUTOFF = NOW - timedelta(days=CFG["lookback_days"])
LOG = HOME / "logs" / f"{datetime.now():%Y-%m-%d}.log"
PROBLEMS = []


def log(msg):
    line = f"{datetime.now():%H:%M:%S} {msg}"
    print(line)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a") as f:
        f.write(line + "\n")


def text(s):
    s = html.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", s or ""))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def topic():
    conf = Path.home() / ".config/health-monitor.conf"
    m = re.search(r"(?m)^NTFY_TOPIC=(\S+)", conf.read_text()) if conf.exists() else None
    return m and m.group(1)


def push(title, msg, url="", priority=3, tags="brain"):
    t = topic()
    if not t:
        return log("no NTFY_TOPIC; skipping push")
    headers = {"Title": title.encode("utf-8"), "Priority": str(priority), "Tags": tags}
    if url:
        headers["Click"] = url
    try:
        requests.post(f"https://ntfy.sh/{t}", data=msg.encode("utf-8"), headers=headers, timeout=15)
    except Exception as e:
        log(f"push failed: {e}")


# ---------- sources ----------

def arxiv():
    cats = " OR ".join(f"cat:{c}" for c in CFG["arxiv_categories"])
    kws = " OR ".join(f'abs:"{k}"' if " " in k else f"abs:{k}" for k in CFG["arxiv_keywords"])
    q = urllib.parse.quote(f"({cats}) AND ({kws})")
    url = (f"http://export.arxiv.org/api/query?search_query={q}&sortBy=submittedDate"
           f"&sortOrder=descending&max_results={CFG['arxiv_max']}")
    x = requests.get(url, headers=UA, timeout=60).text
    out = []
    for e in re.findall(r"<entry>(.*?)</entry>", x, re.S):
        g = lambda tag: text((re.search(f"<{tag}[^>]*>(.*?)</{tag}>", e, re.S) or [None, ""])[1])
        when = datetime.fromisoformat(g("published").replace("Z", "+00:00"))
        if when < CUTOFF:
            continue
        link = g("id").replace("http://", "https://")
        out.append(dict(id="arxiv:" + re.sub(r"v\d+$", "", link.rsplit("/", 1)[-1]), kind="paper",
                        source="arXiv", title=g("title"), summary=g("summary")[:1500], url=link))
    return out


def feed(name, url):
    x = requests.get(url, headers=UA, timeout=60).text
    out = []
    for it in re.findall(r"<(?:item|entry)\b.*?>(.*?)</(?:item|entry)>", x, re.S):
        g = lambda tag: text((re.search(f"<{tag}[^>]*>(.*?)</{tag}>", it, re.S) or [None, ""])[1])
        link = g("link") or (re.search(r'<link[^>]*href="([^"]+)"', it) or [None, ""])[1]
        raw = g("pubDate") or g("published") or g("updated") or g("dc:date")
        try:
            when = parsedate_to_datetime(raw) if "," in raw else datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if when < CUTOFF or not link:
            continue
        out.append(dict(id=f"post:{link}", kind="post", source=name, title=g("title"),
                        summary=(g("description") or g("summary") or g("content"))[:1500], url=link))
    return out


def page(name, url, seen):
    """Pages without feeds: report article links not seen on earlier runs."""
    x = requests.get(url, headers=UA, timeout=60).text
    base = "{0.scheme}://{0.netloc}".format(urllib.parse.urlparse(url))
    out, first_run = [], not any(s.startswith(f"page:{name}:") for s in seen)
    for path, inner in re.findall(r'<a[^>]+href="(/(?:news|research)/[a-z0-9-]{6,})"[^>]*>(.*?)</a>', x, re.S):
        title = text(inner)
        if len(title) < 12:
            continue
        pid = f"page:{name}:{path}"
        if first_run:                      # first run: just remember what's there
            seen.add(pid)
            continue
        out.append(dict(id=pid, kind="post", source=name, title=title[:200], summary=title, url=base + path))
    return list({o["id"]: o for o in out}.values())


# ---------- local AI ----------

def ask(prompt):
    r = requests.post(f"{OLLAMA}/api/generate", timeout=900, json={
        "model": CFG["model"], "prompt": prompt, "format": "json", "stream": False,
        "options": {"temperature": 0, "num_ctx": 16384},
        **({"think": CFG["think"]} if "think" in CFG else {})})
    r.raise_for_status()
    return json.loads(r.json()["response"])


def rank(items):
    """Score relevance 0-10 in batches."""
    for i in range(0, len(items), 20):
        batch = items[i:i + 20]
        listing = "\n".join(f"[{n}] {it['title']} :: {it['summary'][:350]}" for n, it in enumerate(batch))
        res = ask(f"""Rate how relevant each item is for this reader, 0-10 (10 = must read).
Be strict: generic or incremental work is 3-5; only items a practitioner in this exact field should know get 7+.

READER: {CFG['profile']}

ITEMS:
{listing}

Return ONLY JSON: {{"scores": [{{"n": 0, "score": 0}}]}}""")
        for s in res.get("scores", []):
            if isinstance(s.get("n"), int) and 0 <= s["n"] < len(batch):
                batch[s["n"]]["score"] = s.get("score", 0)
    return sorted(items, key=lambda it: it.get("score", 0), reverse=True)


def explain(it):
    return ask(f"""Summarize this for the reader in plain English.

READER: {CFG['profile']}

{it['source']}: {it['title']}
{it['summary']}

Return ONLY JSON:
{{"what": "<what they did/found, max 35 words>",
  "why": "<why it matters for the reader's work or interviews, max 30 words>",
  "talking_point": "<one sentence the reader could say in an interview, max 25 words>"}}""")


# ---------- main ----------

def main():
    t0 = time.time()
    seen = set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()
    items = []
    for name, fn in [("arXiv", arxiv)] + [(n, lambda u=u, n=n: feed(n, u)) for n, u in CFG["feeds"].items()] \
            + [(n, lambda u=u, n=n: page(n, u, seen)) for n, u in CFG.get("pages", {}).items()]:
        try:
            got = fn()
            items += got
            log(f"{name}: {len(got)} recent")
        except Exception as e:
            log(f"{name} failed: {e}")
            PROBLEMS.append(name)
    new = [it for it in {it["id"]: it for it in items}.values() if it["id"] not in seen]
    log(f"{len(new)} new items to rank")

    papers = rank([i for i in new if i["kind"] == "paper"])
    posts = rank([i for i in new if i["kind"] == "post"])
    picks = [p for p in papers if p.get("score", 0) >= CFG["min_score"]][:CFG["top_papers"]] + \
            [p for p in posts if p.get("score", 0) >= CFG["min_score"]][:CFG["top_posts"]]

    lines = [f"# AI evals digest, {datetime.now():%a %b %d %Y}", ""]
    for it in picks:
        try:
            it.update(explain(it))
        except Exception as e:
            log(f"explain failed for {it['title']}: {e}")
            it.update(what=it["summary"][:200], why="", talking_point="")
        lines += [f"## [{it['score']}/10] {it['title']}", f"{it['source']} · {it['url']}", "",
                  f"- What: {it.get('what', '')}", f"- Why it matters: {it.get('why', '')}",
                  f"- Talking point: {it.get('talking_point', '')}", ""]
        log(f"  {it['score']:>2}  {it['source']}: {it['title'][:90]}")
    archive = HOME / "digests" / f"{datetime.now():%Y-%m-%d}.md"
    archive.parent.mkdir(exist_ok=True)
    archive.write_text("\n".join(lines))

    if picks:
        n_pap = sum(1 for p in picks if p["kind"] == "paper")
        push(f"🧠 AI evals digest: {n_pap} paper(s), {len(picks) - n_pap} post(s)",
             f"Checked {len(new)} new items. Top picks follow; tap each to open.\nArchive on yGPT: {archive}",
             priority=3, tags="brain")
        for it in picks:
            push(f"{'📄' if it['kind'] == 'paper' else '📰'} {it['title'][:110]}",
                 f"{it['source']} · relevance {it['score']}/10\n\n{it.get('what', '')}\n\n"
                 f"Why it matters: {it.get('why', '')}\n💬 {it.get('talking_point', '')}",
                 it["url"], priority=2, tags="")
    else:
        log("nothing scored high enough today; no push")

    seen |= {it["id"] for it in new}
    SEEN_FILE.write_text(json.dumps(sorted(seen)))
    if PROBLEMS:
        push("⚠️ Research digest: some sources failed", ", ".join(PROBLEMS), priority=2, tags="warning")
    log(f"done in {time.time() - t0:.0f}s; {len(picks)} picks")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"CRASH: {e!r}")
        push("⚠️ Research digest crashed", f"{type(e).__name__}: {str(e)[:200]}\nLog: {LOG}", priority=4, tags="warning")
        raise
