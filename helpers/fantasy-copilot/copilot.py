#!/usr/bin/env python3
"""Fantasy Copilot: watches a Sleeper league and pushes actionable alerts via ntfy."""
import json, sys, time, urllib.request, urllib.parse, datetime as dt
from pathlib import Path
HERE = Path(__file__).parent
# Private settings live in config.json next to this file (never committed):
#   {"user_id": "...", "league_id": "...", "ntfy_url": "http://127.0.0.1:2586/<topic>"}
_c = json.loads((HERE/"config.json").read_text())
CFG = {"user": _c["user_id"], "league": _c["league_id"], "ntfy": _c["ntfy_url"]}
STATE = HERE/"state.json"; LOG = HERE/"events.jsonl"
API = "https://api.sleeper.app"
BAD = {"Out", "IR", "Doubtful", "Suspension", "PUP", "NA"}
SLOT_OK = {"FLEX": {"RB", "WR", "TE"}}

def get(path, ttl=0, cache=None):
    if cache and cache.exists() and time.time() - cache.stat().st_mtime < ttl:
        return json.loads(cache.read_text())
    with urllib.request.urlopen(API + path, timeout=60) as r: d = json.load(r)
    if cache: cache.write_text(json.dumps(d))
    return d

def push(title, msg, prio=3, tags="football", dedup=None, st=None, dry=False):
    if dedup and st is not None:
        if dedup in st["sent"]: return
        st["sent"][dedup] = time.time()
    print(f"[{title}] {msg}\n")
    if dry: return
    req = urllib.request.Request(CFG["ntfy"] + "?" + urllib.parse.urlencode(
        {"title": title, "priority": prio, "tags": tags,
         "click": f"https://sleeper.com/leagues/{CFG['league']}/team"}),
        data=msg.encode(), method="POST")
    urllib.request.urlopen(req, timeout=20)
    with LOG.open("a") as f: f.write(json.dumps({"t": time.time(), "title": title, "msg": msg}) + "\n")

def load():
    nfl = get("/v1/state/nfl")
    P = get("/v1/players/nfl", 20*3600, HERE/"players.json")
    lg = get(f"/v1/league/{CFG['league']}")
    R = get(f"/v1/league/{CFG['league']}/rosters")
    wk = nfl["week"] if nfl["season_type"] == "regular" else None
    proj = {}
    if wk:
        q = "&".join(f"position[]={p}" for p in ["QB","RB","WR","TE","K","DEF"])
        for x in get(f"/projections/nfl/{nfl['season']}/{wk}?season_type=regular&{q}"):
            proj[x["player_id"]] = {"pts": x["stats"].get("pts_ppr", 0) or 0, "date": x.get("date")}
    return nfl, P, lg, R, wk, proj

def name(P, p): x = P.get(p, {}); return x.get("full_name") or (f"{p} DEF" if p.isalpha() else p)
def pos(P, p): return P.get(p, {}).get("position") or ("DEF" if p.isalpha() else "?")

def lineup_issues(P, lg, me, proj):
    slots = [s for s in lg["roster_positions"] if s != "BN"]
    starters = me["starters"]; bench = [p for p in me["players"] if p not in starters]
    issues = []
    for slot, p in zip(slots, starters):
        why = None
        if p in (None, "0", ""): why = "EMPTY slot"
        else:
            inj = P.get(p, {}).get("injury_status")
            if inj in BAD: why = f"{inj}"
            elif proj and (p not in proj or not proj[p]["date"]): why = "on BYE / no game"
        if not why: continue
        ok = SLOT_OK.get(slot, {slot})
        cands = [b for b in bench if pos(P, b) in ok and P.get(b, {}).get("injury_status") not in BAD
                 and (not proj or (b in proj and proj[b]["date"]))]
        cands.sort(key=lambda b: -proj.get(b, {}).get("pts", 0))
        sub = f" → start {name(P,cands[0])} ({proj.get(cands[0],{}).get('pts',0):.1f} proj)" if cands else " → no bench option, check waivers"
        issues.append((slot, p, why, f"{slot}: {name(P,p) if p not in (None,'0','') else '—'} is {why}{sub}"))
    # bench player projecting much higher than a starter at an eligible slot
    swaps = []
    for slot, p in zip(slots, starters):
        if p in (None, "0") or not proj: continue
        for b in bench:
            if pos(P, b) in SLOT_OK.get(slot, {slot}) and P.get(b, {}).get("injury_status") not in BAD:
                gain = proj.get(b, {}).get("pts", 0) - proj.get(p, {}).get("pts", 0)
                if gain >= 3 and proj.get(b, {}).get("date"):
                    swaps.append((gain, f"{name(P,b)} ({proj[b]['pts']:.1f}) over {name(P,p)} ({proj.get(p,{}).get('pts',0):.1f}) at {slot}"))
    swaps.sort(reverse=True)
    return issues, [s for _, s in swaps[:2]]

def waiver_ideas(P, R, me, proj):
    owned = {p for r in R for p in (r["players"] or [])}
    trend = get("/v1/players/nfl/trending/add?lookback_hours=48&limit=60")
    mine = [pos(P, p) for p in me["players"]]
    out = []
    for t in trend:
        p = t["player_id"]
        if p in owned or pos(P, p) not in {"RB","WR","TE","QB"}: continue
        if P.get(p, {}).get("injury_status") in BAD: continue
        out.append(f"{name(P,p)} {pos(P,p)} {P.get(p,{}).get('team','')} — {t['count']:,} adds/48h, proj {proj.get(p,{}).get('pts',0):.1f}")
        if len(out) == 5: break
    return out

def run(dry=False, force=None):
    st = json.loads(STATE.read_text()) if STATE.exists() else {"sent": {}}
    st["sent"] = {k: v for k, v in st["sent"].items() if time.time() - v < 14*86400}
    nfl, P, lg, R, wk, proj = load()
    if lg["status"] not in ("in_season", "drafting", "pre_draft") and not force: return
    me = next(r for r in R if r["owner_id"] == CFG["user"])
    now = dt.datetime.now()  # machine is US Pacific
    dow, hr = now.weekday(), now.hour
    issues, swaps = lineup_issues(P, lg, me, proj)
    # 1) urgent lineup problems: alert as soon as seen, once per player/status/week
    for slot, p, why, line in issues:
        push("🚨 Lineup problem", line, 4, "rotating_light", f"iss-{wk}-{p}-{why}", st, dry)
    # 2) pre-lock checks: Thu 2pm, Sun 8am, Mon 2pm PT
    for d, h, tag in [(3, 14, "thu"), (6, 8, "sun"), (0, 14, "mon")]:
        if (force == "lock" and tag == "sun") or (not force and dow == d and hr == h):
            body = "\n".join([i[3] for i in issues] or ["✅ No injured/bye/empty starters."])
            if swaps: body += "\n\nConsider:\n" + "\n".join("• " + s for s in swaps)
            push(f"🏈 Week {wk} lineup check ({tag})", body, 4 if issues else 2, "football",
                 None if force else f"lock-{wk}-{tag}", st, dry)
    # 3) waiver ideas: Tue 6pm PT (claims process Wed)
    if force == "waivers" or (dow == 1 and hr == 18):
        ideas = waiver_ideas(P, R, me, proj)
        if ideas:
            push(f"📝 Waiver ideas (Wk {wk})", "Trending free agents in your league:\n" + "\n".join("• " + i for i in ideas)
                 + "\n\nClaims process Wed.", 3, "memo", None if force else f"wv-{wk}", st, dry)
    # 4) result recap: Tue 8am PT for last week
    if force == "recap" or (dow == 1 and hr == 8):
        w = wk - 1 if wk else None
        if w:
            M = get(f"/v1/league/{CFG['league']}/matchups/{w}")
            mm = next(m for m in M if m["roster_id"] == me["roster_id"])
            opp = next((m for m in M if m["matchup_id"] == mm["matchup_id"] and m is not mm), None)
            s = me["settings"]
            res = "WON" if opp and mm["points"] > opp["points"] else "LOST"
            rank = sorted(R, key=lambda r: (-r["settings"]["wins"], -r["settings"].get("fpts", 0))).index(me) + 1
            push(f"📊 Week {w}: {res}", f"{mm['points']:.1f} – {opp['points'] if opp else 0:.1f}\nRecord {s['wins']}-{s['losses']}, #{rank} of {len(R)}. Playoffs start week {lg['settings'].get('playoff_week_start')}.",
                 3, "bar_chart", None if force else f"rc-{w}", st, dry)
    STATE.write_text(json.dumps(st))

if __name__ == "__main__":
    a = sys.argv[1:]
    run(dry="--dry" in a, force=next((x for x in a if not x.startswith("--")), None))
