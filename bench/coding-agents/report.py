#!/usr/bin/env python3
"""Re-grade every run with the final hidden + generic tests, add lint and diff-size signals, summarise."""
import json, re, shutil, subprocess, collections, statistics as stats
from pathlib import Path
B = Path(__file__).parent; PY = str(B/".venv/bin/python")
def flakes(d):
    files = [str(p) for p in d.glob("*.py") if not p.name.startswith("test_")]
    out = subprocess.run([PY, "-m", "pyflakes", *files], capture_output=True, text=True).stdout
    return len([l for l in out.splitlines() if l.strip()])
base_flakes = {f: flakes(B/"fixtures"/f) for f in ("fantasy", "trip")}
rows = []
for rj in sorted(B.glob("runs/*/*/r*/result.json")):
    d = rj.parent; r = json.loads(rj.read_text()); t = r["task"]
    shutil.copy(B/"tasks"/t/"test_hidden.py", d); shutil.copy(B/"test_generic.py", d)
    out = subprocess.run([PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_hidden.py", "test_generic.py"], cwd=d, capture_output=True, text=True).stdout
    last = out.strip().splitlines()[-1] if out.strip() else ""
    g = lambda k: int((re.search(rf"(\d+) {k}", last) or [0, 0])[1])
    p, f, e = g("passed"), g("failed"), g("error")
    num = subprocess.run(["git", "diff", "--numstat"], cwd=d, capture_output=True, text=True).stdout.split()
    new = subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=d, capture_output=True, text=True).stdout.split()
    lines = sum(int(x) for x in num[0::3] if x.isdigit()) + sum(int(x) for x in num[1::3] if x.isdigit()) \
            + sum(len((d/n).read_text().splitlines()) for n in new if n.endswith(".py") and not n.startswith("test_"))
    fx = (B/"tasks"/t/"fixture").read_text().strip()
    claude = [l for l in r["log"] if l["stage"] in ("plan", "review", "solve")]
    aid = [l for l in r["log"] if l["stage"] == "aider"]
    rows.append({"cond": r["cond"], "task": t, "tier": r["tier"], "rep": r["rep"], "pass": f == 0 and e == 0 and p > 0,
                 "tests": f"{p}/{p+f+e}", "wall": r["wall"], "lines": lines, "new_flakes": flakes(d) - base_flakes[fx],
                 "claude_calls": len(claude), "claude_out_tok": sum(l.get("out", 0) for l in claude),
                 "claude_usd_equiv": round(sum(l.get("cost_usd") or 0 for l in claude), 3),
                 "aider_rounds": len(aid), "edit_fail": sum(l["edit_fail"] for l in aid),
                 "review_lgtm": any(l["stage"] == "review" and l["result"].strip().upper().rstrip(".") == "LGTM" for l in r["log"])})
(B/"results.json").write_text(json.dumps(rows, indent=1))
C = ["qwen36", "qwen38", "hybrid-qwen36", "cascade-qwen36", "cascadeh-qwen36", "claude"]; T = sorted({x["task"] for x in rows})
by = collections.defaultdict(list)
for x in rows: by[(x["cond"], x["task"])].append(x)
print("| Task | tier | " + " | ".join(C) + " |\n|---|---|" + "---|"*len(C))
for t in T:
    tier = next(x["tier"] for x in rows if x["task"] == t)
    cells = []
    for c in C:
        xs = by.get((c, t), [])
        cells.append(f"{sum(x['pass'] for x in xs)}/{len(xs)}" if xs else "–")
    print(f"| {t} | {tier} | " + " | ".join(cells) + " |")
print("\n| Setup | Runs | Pass rate | easy | medium | hard | Median time | New lint warnings / run | Claude calls / task | Claude output tokens / task |\n|---|---|---|---|---|---|---|---|---|---|")
for c in C:
    xs = [x for x in rows if x["cond"] == c]
    if not xs: continue
    tr = lambda k: (lambda ys: f"{sum(y['pass'] for y in ys)/len(ys):.0%}" if ys else "–")([x for x in xs if x["tier"] == k])
    print(f"| {c} | {len(xs)} | **{sum(x['pass'] for x in xs)/len(xs):.0%}** | {tr('easy')} | {tr('medium')} | {tr('hard')} | {stats.median(x['wall'] for x in xs):.0f} s | "
          f"{sum(x['new_flakes'] for x in xs)/len(xs):.1f} | {sum(x['claude_calls'] for x in xs)/len(xs):.1f} | {sum(x['claude_out_tok'] for x in xs)/len(xs):,.0f} |")
