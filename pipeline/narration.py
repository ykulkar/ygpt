"""Voice-over for the reels: Claude writes short lines anchored to the day's moments, Kokoro speaks them (locally, CPU).

Each line is tied to an anchor the reel knows the timing of:
  "open"        over the space zoom / title card (the hook)
  "m<i>"        when moment i (photo, dish or clip) appears
  "end"         over the summary and stamp page
The reel schedules each line when its anchor arrives (never overlapping the previous line), shows it as a caption,
and mixes it over the music and clip sound. Two lengths: "full" and "insta" (punchier, fewer lines)."""
import datetime as dt, json, os, re, subprocess, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import comic  # noqa: E402

SR = 24000
VOICE = "am_michael"  # a warm male narrator (user asked for a man's voice)
_TTS = None


def _facts_for(m):
    f = m.get("facts") or {}
    bits = [m.get("title", "")]
    if m.get("where"):
        bits.append(f"at {m['where']}")
    if f.get("founded"):
        bits.append(f"(founded {f['founded']})")
    if f.get("fact"):
        bits.append(f"- {f['fact']}")
    if f.get("india_link"):
        bits.append(f"[India link, sourced: {f['india_link']}]")
    if m.get("kind") == "food" and m.get("desc"):
        bits.append(f"[dish: {m['desc'][:160]}]")
    return " ".join(b for b in bits if b)


def script(day, ms, variant="full", ctx=None):
    """[{"anchor": "open"|"m<i>"|"end", "text": "..."}] from Claude (Qwen fallback). Cached per day+variant."""
    path = os.path.join(HERE, "cache", f"narration-{day}-{variant}.json")
    if os.path.exists(path):
        return json.load(open(path))
    ctx = ctx or {}
    trip = variant == "trip"
    moments = "\n".join(
        (f"m{i}: Day {m.get('day_no', '?')} " if trip else f"m{i}: ")
        + f"{dt.datetime.fromtimestamp(m['ts'], comic.JST):%H:%M} {m['kind']}: {_facts_for(m)}" for i, m in enumerate(ms))
    n_lines, words = {"insta": ("5-6", "45-60"), "trip": ("10-12", "110-140")}.get(variant, ("9-11", "110-140"))
    if variant == "full" and len(ms) < 5:  # a quiet day: fewer lines, so no single photo has to sit through a speech
        k = 2 * len(ms) + 2
        n_lines, words = f"{max(3, k - 1)}-{k}", f"{10 * max(3, k - 1)}-{11 * k}"
    focus = (
        "- focus on three threads, woven in naturally: HERITAGE (what a place is, its age, why it matters), FOOD (name "
        "the dishes and what makes them local, from the dish notes), and a SUBTLE INDIA thread: at most one or two quiet "
        "lines, ONLY where a moment carries a sourced [India link]; never force one, never lecture, phrase it as a "
        "light aside (e.g. 'fun fact: ...')\n")
    if trip:
        head = (f"Write the voice-over for a 90-second reel of a couple's whole trip in Japan SO FAR: day 1 to day "
                f"{ctx.get('day_no', '')}, {ctx.get('km', '?')} km in total, through {ctx.get('cities', 'Japan')}. "
                f"The route is drawn as one continuous journey and the best moments of each day appear along it.\n"
                f"It must feel like ONE story with an arc (arrival, settling in, deepening), not a list of days: link "
                f"moments to each other, let food and the India thread recur as motifs across days.\n"
                f"At the end the reel says the whole route looks like: \"{ctx.get('shape', '')}\".\n\n")
    else:
        head = (f"Write the voice-over for a {'30-45 second Instagram reel' if variant == 'insta' else 'one-minute travel reel'} "
                f"of one day of a couple's trip in Japan. Day {ctx.get('day_no', '')} in {ctx.get('city', 'Japan')}, "
                f"{ctx.get('date', '')}. Comic title of the day: \"{ctx.get('title', '')}\". Distance: {ctx.get('km', '?')} km. "
                f"At the end the reel says the route looked like: \"{ctx.get('shape', '')}\".\n\n")
    prompt = (
        head + f"The moments, in order:\n{moments}\n\n"
        f"Return JSON: {{\"lines\": [{{\"anchor\": \"open\" or a moment id like \"m3\" or \"end\", "
        f"\"text\": what the voice says (numbers and Japanese names written so an English voice reads them well), "
        f"\"caption\": the same line as on-screen text, with digits and normal spelling (e.g. 1345, 29.3 km, Tenryū-ji)}}]}}\n"
        f"- {n_lines} lines, {words} words in total; each line max 12 words (the picture waits for each line)\n"
        f"- at most 2 lines for any one moment, 2 for \"open\" and 2 for \"end\"\n"
        f"- first line anchored to \"open\": a hook (it plays over a zoom from space)\n"
        f"- anchor lines to the moments they describe, in time order; skip moments rather than cram\n"
        f"- last line anchored to \"end\" and lands the route-shape punchline\n"
        + focus +
        f"- warm, witty, first person plural ('we'); a travel-vlog voice, not a tour guide\n"
        f"- facts only from the list above; never invent names, numbers or events\n"
        f"- never say exact distances or decimals; mention distance at most once, rounded and casual\n"
        f"- no emojis, no hashtags"
        + (f"\n- never mention or allude to these foods: {', '.join(w.strip(chr(92)+'b') for w in comic.CFG.get('avoid_food_words', []))}"
           if comic.CFG.get("avoid_food_words") else ""))
    lines = []
    try:
        sandbox = os.path.join(HERE, "cache", "claude-empty")
        os.makedirs(sandbox, exist_ok=True)
        r = subprocess.run([comic.CLAUDE_BIN, "-p", "--tools", "", "--no-session-persistence", "--output-format", "json",
                            "--system-prompt", "You write voice-overs for travel reels. Reply with JSON only."],
                           input=prompt, capture_output=True, text=True, timeout=240, cwd=sandbox)
        txt = json.loads(r.stdout)["result"]
        lines = json.JSONDecoder().raw_decode(txt[txt.find("{"):])[0].get("lines", [])
    except Exception as e:
        print("narration: claude unavailable, using local model", str(e)[:80])
        import requests
        try:
            txt = requests.post("http://127.0.0.1:11434/api/generate", timeout=300, json={
                "model": comic.CFG.get("llm"), "prompt": prompt, "stream": False, "think": False,
                "format": "json"}).json()["response"]
            lines = json.loads(txt).get("lines", [])
        except Exception:
            lines = []
    valid = {"open", "end"} | {f"m{i}" for i in range(len(ms))}
    lines = [{"anchor": l["anchor"], "text": re.sub(r"\s+", " ", l["text"]).strip(),
              "caption": re.sub(r"\s+", " ", l.get("caption") or l["text"]).strip()}
             for l in lines if isinstance(l, dict) and l.get("anchor") in valid and l.get("text")]
    json.dump(lines, open(path, "w"), ensure_ascii=False, indent=1)
    return lines


def speak(text):
    """Mono float32 audio at 24 kHz."""
    global _TTS
    if _TTS is None:
        from kokoro import KPipeline
        _TTS = KPipeline(lang_code="a", device="cpu")
    parts = [a.numpy() if hasattr(a, "numpy") else a for _, _, a in _TTS(text, voice=VOICE, speed=1.08)]
    return np.concatenate(parts).astype(np.float32) if parts else np.zeros(1, np.float32)


def voice(lines):
    """Speak every line: [{"anchor", "text", "audio", "secs"}]."""
    out = []
    for l in lines:
        a = speak(l["text"])
        out.append(dict(l, audio=a, secs=len(a) / SR))
    return out


def track(placed, total_secs, path):
    """Write the narration as one wav at 48 kHz stereo: placed = [(start_secs, audio)]."""
    import wave
    buf = np.zeros(int((total_secs + 1) * SR), np.float32)
    for start, a in placed:
        i = int(start * SR)
        buf[i:i + len(a)] += a[:max(0, len(buf) - i)]
    buf = np.clip(buf / max(1e-6, np.abs(buf).max()) * 0.9, -1, 1)
    up = np.interp(np.arange(0, len(buf), SR / 48000), np.arange(len(buf)), buf)  # 24k -> 48k
    st = np.stack([up, up], 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
        w.writeframes((st * 32767).astype("<i2").tobytes())
    return path
