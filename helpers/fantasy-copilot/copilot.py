#!/usr/bin/env python3
"""Fantasy Copilot: watches a Sleeper league, cross-checks injuries against ESPN, pushes
recommendations over ntfy, and grades its own advice (and my overrides) against actual results.

Human-in-the-loop by design: it only reads; I make every roster move. Disagreements between
sources become "verify" alerts instead of being silently resolved.
"""
import collections, datetime as dt, json, re, sys, time, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
# Private settings live in config.json next to this file (never committed):
#   {"user_id": "...", "league_id": "...", "ntfy_url": "http://127.0.0.1:2586/<topic>"}
_c = json.loads((HERE/"config.json").read_text())
CFG = {"user": _c["user_id"], "league": _c["league_id"], "ntfy": _c["ntfy_url"]}
STATE = HERE/"state.json"; LOG = HERE/"events.jsonl"
LEDGER = HERE/"ledger"; LEDGER.mkdir(exist_ok=True)
XCHECK = LEDGER/"xcheck.jsonl"          # every Sleeper-vs-ESPN comparison that changed
SUGG = LEDGER/"suggestions"; SUGG.mkdir(exist_ok=True)   # advice actually sent, per week
RES = LEDGER/"results"; RES.mkdir(exist_ok=True)         # graded weeks
API = "https://api.sleeper.app"
ESPN_INJ = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"
BAD = {"Out", "IR", "Doubtful", "Suspension", "PUP", "NA"}
ESPN_NORM = {"Active": None, "Injured Reserve": "IR", "Day-To-Day": "Questionable"}
FLEX = {"RB", "WR", "TE"}
SWAP_MIN = 3.0   # projected-point gain needed before suggesting a bench swap

# ---------------------------------------------------------------- io
def fetch(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r: return json.load(r)

def get(path, ttl=0, cache=None):
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < ttl:
        return json.loads(cache.read_text())
    d = fetch(API + path)
    if cache: cache.write_text(json.dumps(d))
    return d

def jl(path, rec):
    with path.open("a") as f: f.write(json.dumps(rec) + "\n")

def push(title, msg, prio=3, tags="football", dedup=None, st=None, dry=False):
    if dedup and st is not None:
        if dedup in st["sent"]: return False
        st["sent"][dedup] = time.time()
    print(f"[{title}] {msg}\n")
    if dry: return True
    req = urllib.request.Request(CFG["ntfy"] + "?" + urllib.parse.urlencode(
        {"title": title, "priority": prio, "tags": tags,
         "click": f"https://sleeper.com/leagues/{CFG['league']}/team"}), data=msg.encode(), method="POST")
    urllib.request.urlopen(req, timeout=20)
    jl(LOG, {"t": time.time(), "title": title, "msg": msg})
    return True

# ---------------------------------------------------------------- data
def players(): return get("/v1/players/nfl", 20*3600, HERE/"players.json")

def projections(season, wk):
    q = "&".join(f"position[]={p}" for p in ["QB", "RB", "WR", "TE", "K", "DEF"])
    out = {}
    for x in get(f"/projections/nfl/{season}/{wk}?season_type=regular&{q}"):
        out[x["player_id"]] = {"pts": x["stats"].get("pts_ppr", 0) or 0, "date": x.get("date")}
    return out

def nm(s):
    s = re.sub(r"[.'’\-]", "", (s or "").lower())
    return re.sub(r"\s+(jr|sr|ii|iii|iv|v)$", "", s).strip()

def espn_injuries():
    """ESPN injury report → (by_espn_id, by_name) of (status, team, comment, date). None if unavailable."""
    try: d = fetch(ESPN_INJ, 30)
    except Exception as e:
        jl(LOG, {"t": time.time(), "warn": f"espn unavailable: {e}"}); return None
    by_id, by_name = {}, collections.defaultdict(list)
    for t in d.get("injuries", []):
        for i in t.get("injuries", []):
            rec = (ESPN_NORM.get(i["status"], i["status"]), t.get("displayName"), i.get("shortComment", ""), i.get("date", "")[:10])
            m = re.search(r"/id/(\d+)/", json.dumps(i["athlete"].get("links", [])))
            if m: by_id[m.group(1)] = rec
            by_name[nm(i["athlete"].get("displayName"))].append(rec)
    return by_id, by_name

def espn_status(P, p, esp, teammap):
    """Join a Sleeper player to ESPN: exact ESPN id first, then unique name (+ team check).
    Returns (how, record) where how ∈ id|name|unlisted|ambiguous|unavailable."""
    if esp is None: return "unavailable", None
    by_id, by_name = esp; x = P.get(p, {})
    e = str(x.get("espn_id") or "")
    if e and e in by_id: return "id", by_id[e]
    c = by_name.get(nm(x.get("full_name")), [])
    want = teammap.get(x.get("team"))
    if want: c = [r for r in c if r[1] == want]
    if len(c) == 1: return "name", c[0]
    return ("ambiguous" if c else "unlisted"), None

def team_map(P, esp):
    """Learn Sleeper team abbreviation → ESPN team name from players matched by id."""
    m = {}
    if esp:
        for x in P.values():
            r = esp[0].get(str(x.get("espn_id") or ""))
            if r and x.get("team"): m[x["team"]] = r[1]
    return m

def name(P, p): x = P.get(p, {}); return x.get("full_name") or (f"{p} DEF" if str(p).isalpha() else str(p))
def pos(P, p): return P.get(p, {}).get("position") or ("DEF" if str(p).isalpha() else "?")
def ok_for(slot): return FLEX if slot == "FLEX" else {slot}

# ---------------------------------------------------------------- decisions
def best_lineup(P, slots, roster, score, eligible=lambda p: True):
    """Greedy fill: dedicated slots first, FLEX last. Optimal for this slot structure."""
    left = [p for p in roster if eligible(p)]; out = {}
    order = sorted(range(len(slots)), key=lambda i: slots[i] == "FLEX")
    for i in order:
        c = [p for p in left if pos(P, p) in ok_for(slots[i])]
        if c:
            b = max(c, key=score); out[i] = b; left.remove(b)
    return [out.get(i) for i in range(len(slots))]

def health(P, p, esp, tm):
    s = P.get(p, {}).get("injury_status")
    how, r = espn_status(P, p, esp, tm)
    e = r[0] if r else None
    sb, eb = s in BAD, e in BAD
    if how in ("unlisted", "unavailable", "ambiguous"):
        verdict = "bad" if sb else "ok"
    elif sb and eb: verdict = "bad"
    elif sb != eb: verdict = "conflict"
    else: verdict = "ok"
    return {"sleeper": s, "espn": e, "espn_how": how, "espn_note": r[2] if r else "", "verdict": verdict}

def lineup_issues(P, lg, me, proj, esp, tm):
    slots = [s for s in lg["roster_positions"] if s != "BN"]
    starters = me["starters"]; bench = [p for p in me["players"] if p not in starters]
    usable = lambda b: health(P, b, esp, tm)["verdict"] == "ok" and (not proj or (proj.get(b) or {}).get("date"))
    issues, swaps = [], []
    for slot, p in zip(slots, starters):
        if p in (None, "0", ""): h, why = None, "EMPTY slot"
        else:
            h = health(P, p, esp, tm)
            if h["verdict"] == "bad": why = h["sleeper"] or h["espn"]
            elif h["verdict"] == "conflict": why = "CONFLICT"
            elif proj and not (proj.get(p) or {}).get("date"): why = "on BYE / no game"
            else: continue
        c = sorted([b for b in bench if pos(P, b) in ok_for(slot) and usable(b)], key=lambda b: -proj.get(b, {}).get("pts", 0))
        sub = f"{name(P, c[0])} ({proj.get(c[0], {}).get('pts', 0):.1f} proj)" if c else None
        issues.append({"slot": slot, "p": p, "why": why, "h": h, "sub": c[0] if c else None, "subtxt": sub})
    for slot, p in zip(slots, starters):
        if p in (None, "0") or not proj: continue
        for b in bench:
            if pos(P, b) in ok_for(slot) and usable(b):
                g = proj.get(b, {}).get("pts", 0) - proj.get(p, {}).get("pts", 0)
                if g >= SWAP_MIN: swaps.append({"slot": slot, "bench": b, "starter": p, "gain": round(g, 1),
                                                "proj_b": proj[b]["pts"], "proj_s": proj.get(p, {}).get("pts", 0)})
    swaps.sort(key=lambda s: -s["gain"])
    return issues, swaps[:2]

def issue_text(P, i):
    who = name(P, i["p"]) if i["p"] not in (None, "0", "") else "—"
    sub = f" → start {i['subtxt']}" if i["subtxt"] else " → no healthy bench option, check waivers"
    if i["why"] == "CONFLICT":
        h = i["h"]
        return (f"{i['slot']}: {who} — sources disagree. Sleeper: {h['sleeper'] or 'healthy'}, ESPN: {h['espn'] or 'Active'}."
                f"{(' ESPN: ' + h['espn_note'][:140]) if h['espn_note'] else ''}\nYour call. If benching:{sub[2:]}")
    return f"{i['slot']}: {who} is {i['why']}{sub}"

def record_suggestion(wk, rec):
    f = SUGG/f"wk{wk}.json"; d = json.loads(f.read_text()) if f.exists() else []
    if not any(x["id"] == rec["id"] for x in d): d.append(rec); f.write_text(json.dumps(d, indent=1))

def log_xcheck(P, R, esp, tm, st):
    """Log every change in Sleeper/ESPN agreement for rostered players (data-quality ledger)."""
    seen = st.setdefault("xc", {})
    for r in R:
        for p in r.get("players") or []:
            if pos(P, p) == "DEF": continue
            h = health(P, p, esp, tm)
            key = f"{h['sleeper']}|{h['espn']}|{h['espn_how']}"
            if seen.get(p) != key:
                seen[p] = key
                jl(XCHECK, {"t": time.time(), "p": p, "name": name(P, p), **{k: h[k] for k in ("sleeper", "espn", "espn_how", "verdict")}})

# ---------------------------------------------------------------- grading
def grade_week(P, lg, season, wk, roster_id):
    """Grade one finished week: my lineup vs the copilot's rule lineup vs hindsight-optimal,
    sent suggestions vs outcomes, projection error, and which source was right on conflicts."""
    slots = [s for s in lg["roster_positions"] if s != "BN"]
    M = get(f"/v1/league/{CFG['league']}/matchups/{wk}")
    mm = next(m for m in M if m["roster_id"] == roster_id)
    opp = next((m for m in M if m["matchup_id"] == mm["matchup_id"] and m is not mm), None)
    act = {p: v for m in M for p, v in (m.get("players_points") or {}).items()}
    proj = projections(season, wk)
    roster = mm["players"]; mine = [p for p in mm["starters"] if p not in (None, "0")]
    pts = lambda L: round(sum(act.get(p, 0) for p in L if p), 2)
    rule = best_lineup(P, slots, roster, lambda p: proj.get(p, {}).get("pts", 0),
                       lambda p: proj.get(p, {}).get("pts", 0) > 0 and proj.get(p, {}).get("date"))
    opt = best_lineup(P, slots, roster, lambda p: act.get(p, 0))
    err = collections.defaultdict(list)
    for p in mine:
        if p in proj: err[pos(P, p)].append(act.get(p, 0) - proj[p]["pts"])
    f = SUGG/f"wk{wk}.json"; sugg = json.loads(f.read_text()) if f.exists() else []
    graded = []
    for s in sugg:
        if s["kind"] == "swap":
            followed = s["bench"] in mm["starters"] and s["starter"] not in mm["starters"]
            graded.append({**s, "followed": followed, "act_b": act.get(s["bench"], 0), "act_s": act.get(s["starter"], 0),
                           "right": act.get(s["bench"], 0) > act.get(s["starter"], 0)})
    # conflicts: a source that said Out/Doubtful/IR was wrong if the player scored points
    conflicts = []
    if XCHECK.exists():
        lo, hi = week_window(season, wk)
        last = {}
        for line in XCHECK.read_text().splitlines():
            x = json.loads(line)
            if lo <= x["t"] < hi and x["verdict"] == "conflict": last[x["p"]] = x
        for p, x in last.items():
            played = act.get(p, 0) != 0
            bad_src = "sleeper" if x["sleeper"] in BAD else "espn"
            conflicts.append({"p": p, "name": x["name"], "sleeper": x["sleeper"], "espn": x["espn"],
                              "played": played, "right": ("espn" if bad_src == "sleeper" else "sleeper") if played else bad_src})
    res = {"week": wk, "mine": pts(mine), "rule": pts(rule), "optimal": pts(opt),
           "opp": opp["points"] if opp else None,
           "empty_slots": [slots[i] for i, p in enumerate(mm["starters"]) if p in (None, "0", "")], "won": bool(opp and mm["points"] > opp["points"]),
           "overrides": sorted(set(mine) - set(rule)), "rule_only": sorted(set(p for p in rule if p) - set(mine)),
           "proj_err": {k: {"n": len(v), "mae": round(sum(map(abs, v))/len(v), 2), "bias": round(sum(v)/len(v), 2)} for k, v in err.items()},
           "suggestions": graded, "conflicts": conflicts, "graded_at": time.time()}
    (RES/f"wk{wk}.json").write_text(json.dumps(res, indent=1))
    return res

def week_window(season, wk):
    """Unix-time window for an NFL week: Wed 00:00 PT before games → following Tue 00:00 PT (approx)."""
    st = dt.datetime(int(season), 9, 9) - dt.timedelta(days=1)  # Tue before week-1 Wed, local
    lo = st + dt.timedelta(days=1 + 7*(wk-1)); return lo.timestamp(), (lo + dt.timedelta(days=7)).timestamp()

def recap_text(P, res, s_record, rank, n, lg):
    lines = [f"⚠️ You started nobody at {', '.join(res['empty_slots'])}." ] if res.get("empty_slots") else []
    lines += [f"{res['mine']:.1f} – {res['opp'] or 0:.1f}. Record {s_record}, #{rank} of {n}.",
             f"Your lineup {res['mine']:.1f} · copilot rule {res['rule']:.1f} · best possible {res['optimal']:.1f}"]
    if res["overrides"]:
        d = res["mine"] - res["rule"]
        lines.append(f"Your calls vs the rule: {'+' if d >= 0 else ''}{d:.1f} pts "
                     f"(you started {', '.join(name(P, p) for p in res['overrides'])}; rule had {', '.join(name(P, p) for p in res['rule_only'])})")
    for s in res["suggestions"]:
        lines.append(f"Suggestion {name(P, s['bench'])} over {name(P, s['starter'])}: "
                     f"{'followed' if s['followed'] else 'not followed'}, {s['act_b']:.1f} vs {s['act_s']:.1f} → {'right' if s['right'] else 'wrong'}")
    for c in res["conflicts"]:
        lines.append(f"Conflict {c['name']} (Sleeper {c['sleeper']}, ESPN {c['espn']}): {'played' if c['played'] else 'did not play'} → {c['right']} was right")
    lines.append(f"Playoffs start week {lg['settings'].get('playoff_week_start')}.")
    return "\n".join(lines)

# ---------------------------------------------------------------- main loop
def run(dry=False, force=None):
    st = json.loads(STATE.read_text()) if STATE.exists() else {"sent": {}}
    st["sent"] = {k: v for k, v in st["sent"].items() if time.time() - v < 14*86400}
    nfl = get("/v1/state/nfl"); P = players()
    lg = get(f"/v1/league/{CFG['league']}"); R = get(f"/v1/league/{CFG['league']}/rosters")
    if lg["status"] != "in_season" and not force: return
    wk = nfl["week"] if nfl["season_type"] == "regular" else None
    proj = projections(nfl["season"], wk) if wk else {}
    esp = espn_injuries(); tm = team_map(P, esp)
    me = next(r for r in R if r["owner_id"] == CFG["user"])
    now = dt.datetime.now(); dow, hr = now.weekday(), now.hour   # machine is US Pacific
    if not dry: log_xcheck(P, R, esp, tm, st)
    issues, swaps = lineup_issues(P, lg, me, proj, esp, tm)
    for i in issues:
        conflict = i["why"] == "CONFLICT"
        if push("⚠️ Verify before kickoff" if conflict else "🚨 Lineup problem", issue_text(P, i), 4,
                "warning" if conflict else "rotating_light", f"iss-{wk}-{i['p']}-{i['why']}-{(i['h'] or {}).get('espn')}", st, dry) and not dry:
            record_suggestion(wk, {"id": f"iss-{i['p']}-{i['why']}", "kind": "issue", "t": time.time(), "slot": i["slot"],
                                   "starter": i["p"], "why": i["why"], "sub": i["sub"], "health": i["h"]})
    for d, h, tag in [(3, 14, "thu"), (6, 8, "sun"), (0, 14, "mon")]:
        if (force == "lock" and tag == "sun") or (not force and dow == d and hr == h):
            body = "\n".join([issue_text(P, i) for i in issues] or ["✅ No injured, bye, empty or disputed starters."])
            q = [name(P, p) for p in me["starters"] if p not in (None, "0") and "Questionable" in
                 (P.get(p, {}).get("injury_status"), health(P, p, esp, tm)["espn"])]
            if q: body += "\nQuestionable (check news before lock): " + ", ".join(q)
            if swaps:
                body += "\n\nConsider:\n" + "\n".join(f"• {name(P, s['bench'])} ({s['proj_b']:.1f}) over {name(P, s['starter'])} ({s['proj_s']:.1f}) at {s['slot']}" for s in swaps)
            if esp is None: body += "\n(ESPN unavailable — Sleeper only)"
            if push(f"🏈 Week {wk} lineup check ({tag})", body, 4 if issues else 2, "football",
                    None if force else f"lock-{wk}-{tag}", st, dry) and not dry:
                for s in swaps: record_suggestion(wk, {"id": f"swap-{s['bench']}-{s['starter']}", "kind": "swap", "t": time.time(), **s})
    if force == "waivers" or (not force and dow == 1 and hr == 18):
        owned = {p for r in R for p in (r["players"] or [])}; ideas = []
        for t in get("/v1/players/nfl/trending/add?lookback_hours=48&limit=60"):
            p = t["player_id"]
            if p in owned or pos(P, p) not in FLEX | {"QB"} or health(P, p, esp, tm)["verdict"] != "ok": continue
            ideas.append(f"{name(P, p)} {pos(P, p)} {P.get(p, {}).get('team', '')} — {t['count']:,} adds/48h, proj {proj.get(p, {}).get('pts', 0):.1f}")
            if len(ideas) == 5: break
        if ideas:
            push(f"📝 Waiver ideas (Wk {wk})", "Trending free agents in your league:\n" + "\n".join("• " + i for i in ideas)
                 + "\n\nClaims process Wed.", 3, "memo", None if force else f"wv-{wk}", st, dry)
    if force == "recap" or (not force and dow == 1 and hr == 8):
        w = wk - 1 if wk else None
        if w:
            res = grade_week(P, lg, nfl["season"], w, me["roster_id"])
            s = me["settings"]
            rank = sorted(R, key=lambda r: (-r["settings"]["wins"], -r["settings"].get("fpts", 0))).index(me) + 1
            push(f"📊 Week {w}: {'WON' if res['won'] else 'LOST'}", recap_text(P, res, f"{s['wins']}-{s['losses']}", rank, len(R), lg),
                 3, "bar_chart", None if force else f"rc-{w}", st, dry)
    STATE.write_text(json.dumps(st))

def backtest(upto):
    """Grade weeks 1..upto from history (no live suggestions/conflicts existed then)."""
    P = players(); nfl = get("/v1/state/nfl"); lg = get(f"/v1/league/{CFG['league']}")
    me = next(r for r in get(f"/v1/league/{CFG['league']}/rosters") if r["owner_id"] == CFG["user"])
    for w in range(1, upto + 1):
        r = grade_week(P, lg, nfl["season"], w, me["roster_id"])
        print(f"wk{w:>2} mine {r['mine']:6.1f} rule {r['rule']:6.1f} best {r['optimal']:6.1f} {'W' if r['won'] else 'L'}")

def report():
    """Season summary from the ledger, as Markdown."""
    P = players(); W = sorted((json.loads(f.read_text()) for f in RES.glob("wk*.json")), key=lambda r: r["week"])
    if not W: print("no graded weeks"); return
    n = len(W); S = lambda k: sum(r[k] for r in W)
    out = [f"Graded weeks: {n}", "",
           "| | Total pts | Avg/week | Share of best possible |", "|---|---|---|---|"]
    for k, lbl in [("mine", "My lineups"), ("rule", "Copilot rule (projections)"), ("optimal", "Best possible (hindsight)")]:
        out.append(f"| {lbl} | {S(k):.1f} | {S(k)/n:.1f} | {S(k)/S('optimal'):.1%} |")
    ov = [r for r in W if r["overrides"]]
    beat = sum(1 for r in ov if r["mine"] > r["rule"]); tie = sum(1 for r in ov if r["mine"] == r["rule"])
    out += ["", f"Weeks I overrode the rule: {len(ov)} — mine scored more in {beat}, less in {len(ov)-beat-tie}"
            f"{f', tied {tie}' if tie else ''}; net {sum(r['mine']-r['rule'] for r in ov):+.1f} pts."]
    e = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for r in W:
        for k, v in r["proj_err"].items(): e[k][0] += v["n"]; e[k][1] += v["mae"]*v["n"]; e[k][2] += v["bias"]*v["n"]
    out += ["", "| Position | Starts | Mean abs. error | Bias (actual − proj) |", "|---|---|---|---|"]
    for k in ["QB", "RB", "WR", "TE", "K", "DEF"]:
        if e[k][0]: out.append(f"| {k} | {e[k][0]} | {e[k][1]/e[k][0]:.1f} | {e[k][2]/e[k][0]:+.1f} |")
    em = [(r["week"], sl) for r in W for sl in r.get("empty_slots", [])]
    if em: out += ["", "Empty starting slots: " + ", ".join(f"week {w} {sl}" for w, sl in em)]
    sg = [s for r in W for s in r["suggestions"]]; cf = [c for r in W for c in r["conflicts"]]
    if sg: out += ["", f"Swap suggestions sent: {len(sg)}, right {sum(s['right'] for s in sg)}, followed {sum(s['followed'] for s in sg)}."]
    if cf: out += [f"Source conflicts on game day: {len(cf)} — Sleeper right {sum(c['right']=='sleeper' for c in cf)}, ESPN right {sum(c['right']=='espn' for c in cf)}."]
    if XCHECK.exists():
        xs = [json.loads(l) for l in XCHECK.read_text().splitlines()]
        how = collections.Counter(x["espn_how"] for x in xs)
        out += ["", "ESPN join (all logged checks): " + ", ".join(f"{k} {v}" for k, v in how.most_common())]
    print("\n".join(out))

if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["backtest"]: backtest(int(a[1]))
    elif a[:1] == ["report"]: report()
    else: run(dry="--dry" in a, force=next((x for x in a if not x.startswith("--")), None))
