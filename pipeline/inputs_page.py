"""Render out/<day>.inputs.json as a readable HTML page."""
import html, json, sys
d = json.load(open(sys.argv[1])); e = lambda x: html.escape(str(x if x is not None else "—"))
src = d["sources"]
def table(rows, cols):
    if not rows: return "<p class=m>none</p>"
    return "<table><tr>" + "".join(f"<th>{e(c)}</th>" for c in cols) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{e(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows) + "</table>"
reply = json.loads(d["llm_reply"])
w = d["weather_and_outfits_per_panel"]
for x in w:
    o = x.get("open_meteo") or {}
    x.update({"weather": f"{o.get('cond','—')}, {o.get('temp','—')}°C, rain {o.get('rain','—')} mm, wind {o.get('wind','—')} km/h"})
page = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Comic inputs {e(d['day'])}</title><style>body{{font:15px/1.45 system-ui;max-width:900px;margin:auto;padding:16px;background:#fdf6e3;color:#1b1b1b}}
h2{{margin-top:28px;border-bottom:2px solid #1b1b1b}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{border:1px solid #ccc;padding:4px 6px;text-align:left;vertical-align:top}}
th{{background:#ffe08a}}pre{{white-space:pre-wrap;background:#fff;border:1px solid #ccc;padding:10px;font-size:12px}}.m{{color:#777}}.src{{font-size:13px;color:#7a6f5a}}</style>
<h1>What went into the Day comic for {e(d['day'])}</h1><p class=m>Generated {e(d['made_at'])}{' · DEMO: no real trip data, sheet items treated as done' if d['demo'] else ''}</p>
<h2>1. Your itinerary sheet</h2><p class=src>Source: Google Sheet “Copilot” tab, read by Trip Copilot</p>{table(src['trip_copilot_sheet_rows'],['time','type','title','place','note'])}
<p>Tonight's hotel: <b>{e(src['tonight_hotel'])}</b></p>
<h2>2. Trip Copilot log</h2><p class=src>Source: Trip Copilot activity log (places reached, alerts sent, your button taps)</p>{table(src['trip_copilot_log_events'],['ts','event','title','row','action'])}
<h2>3. Location trail</h2><p class=src>Source: Dawarich (your phone's OwnTracks points) · place names: OpenStreetMap</p>
<p>{e(src['dawarich_points']['count'])} points · {e(src['dawarich_points']['km_travelled'])} km travelled</p>{table(src['dawarich_stops'],['from','minutes','place_name_osm','ll'])}
<h2>3b. Your photos</h2><p class=src>Source: Immich (your phone's backed-up photos) · described by Gemma 4 on yGPT</p>{table(src.get('immich_photos_described', d.get('immich_photos_described', [])),['time','what','place','ll'])}
<h2>4. Moments offered to the story writer</h2>{table(d['moments_offered_to_writer'],['id','time','what','place','happened'])}
<h2>5. Story writer: {e({"claude": "Claude (cloud, via your Claude Code plan)", "qwen": "Qwen 3.6 (on yGPT)"}.get(d.get("story_writer"), d.get("story_writer") or "Qwen"))}</h2><p class=src>Attempts: {e(", ".join(d.get("story_attempts", [])))}</p><p class=src>Prompt sent:</p><pre>{e(d['llm_prompt'])}</pre><p class=src>Reply:</p><pre>{e(json.dumps(reply, ensure_ascii=False, indent=1))}</pre>
<h2>6. Weather and outfits per panel</h2><p class=src>Source: Open-Meteo hourly weather at each panel's place and time · outfits picked from the weather</p>{table(w,['panel','time','place_ll','weather','outfits','cast'])}
<h2>7. Picture prompts (Z-Image Turbo, on yGPT)</h2>{''.join(f"<p><b>Panel {e(x['panel'])}</b> (seed {e(x['seed'])})</p><pre>{e(x['prompt'])}</pre>" for x in d.get('image_prompts', [])) or '<p class=m>Built from section 5 + 6 plus the fixed looks; shown here once a comic is drawn.</p>'}
"""
out = sys.argv[1].replace(".inputs.json", ".inputs.html"); open(out, "w").write(page); print(out)
