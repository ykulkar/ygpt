"""Caption prompt test for Qwen 3.6: which prompt style makes the comic less flat?"""
import json, os, re, time
import requests

OLL = "http://127.0.0.1:11434"
M = "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-IQ4_NL"
B = os.path.dirname(os.path.abspath(__file__))

TONE = """
Voice: a witty friend's travel zine, not a tourism brochure.
- Be specific: name the place, food or thing in the moment.
- Each caption needs a small twist: wordplay, a funny number, gentle self-deprecation, or a callback to an earlier panel.
- Bubbles are real banter between a married couple who tease each other affectionately.
- The last panel lands a punchline or calls back to the first.
- Never use these words: magic, magical, glow, glowing, stunning, breathtaking, beautiful, journey, adventure, unforgettable.
Examples of the tone (from a different trip - do not reuse them):
  caption "Eiffel Tower: 1,665 steps. We took the elevator." / bubble "Cardio is a state of mind."
  caption "Croissant count: three. Regret count: zero." / bubble "Those were for sharing?!"
"""
BANNED = ["magic", "glow", "stunning", "breathtaking", "beautiful", "journey", "adventure", "unforgettable", "dream", "wonder"]
EXAMPLES = ["eiffel", "croissant", "1,665", "cardio"]


def chat(prompt, temp=0.8, think=False):
    t = time.time()
    r = requests.post(OLL + "/api/chat", timeout=900, json={
        "model": M, "stream": False, "format": "json", "think": think, "keep_alive": "15m",
        "options": {"temperature": temp, "num_ctx": 8192}, "messages": [{"role": "user", "content": prompt}]}).json()
    return r["message"]["content"], time.time() - t


def with_tone(p):
    return p.replace("Return JSON only:", TONE + "\nReturn JSON only:")


def punch_up(p, draft):
    return (f"Here is a draft comic script (JSON):\n{draft}\n\nThe facts it must stay true to:\n"
            f"{p.split('Facts (JSON):')[1].split('Choose exactly')[0].strip()}\n\n"
            "Rewrite ONLY the title, captions, bubbles and tagline to be funnier and more specific, in the voice below. "
            "Keep every moment_id and scene exactly as they are, keep the same number of panels, keep all word limits "
            "(title max 6 words, caption max 14, bubble max 8, tagline max 12). Don't invent events that didn't happen.\n"
            + TONE + "\nReturn the full JSON in the same structure.")


VARIANTS = {
    "A current": lambda p: chat(p),
    "B tone": lambda p: chat(with_tone(p)),
    "C tone+playful": lambda p: chat(with_tone(p), temp=1.05),
    "D tone+think": lambda p: chat(with_tone(p), think=True),
    "E punch-up": lambda p: (lambda d: (lambda r: (r[0], d[1] + r[1]))(chat(punch_up(p, d[0]), temp=0.9)))(chat(p)),
}

out = {}
for day in sorted(os.listdir(f"{B}/stories")):
    prompt = open(f"{B}/stories/{day}").read()
    want = int(re.search(r"Choose exactly (\d+)", prompt).group(1))
    for name, fn in VARIANTS.items():
        try:
            raw, t = fn(prompt)
            j = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except Exception as e:
            out.setdefault(name, []).append({"day": day[:-4], "error": str(e)})
            continue
        text = " ".join([j.get("title", ""), j.get("tagline", "")] +
                        [f"{p.get('caption', '')} {p.get('bubble', '')}" for p in j.get("panels", [])]).lower()
        limits = all(len((p.get("caption") or "").split()) <= 14 and len((p.get("bubble") or "").split()) <= 8
                     for p in j.get("panels", [])) and len((j.get("title") or "").split()) <= 6
        out.setdefault(name, []).append({
            "day": day[:-4], "s": round(t, 1), "panels_ok": len(j.get("panels", [])) == want, "limits_ok": limits,
            "cliches": [w for w in BANNED if w in text], "copied_examples": [w for w in EXAMPLES if w in text],
            "title": j.get("title"), "tagline": j.get("tagline"),
            "panels": [(p.get("caption"), p.get("bubble")) for p in j.get("panels", [])]})
        print(f"{day[:-4]} {name:16s} {t:5.1f}s", flush=True)
json.dump(out, open(f"{B}/results/captions.json", "w"), ensure_ascii=False, indent=1)
requests.post(OLL + "/api/generate", json={"model": M, "keep_alive": 0})

for name, rows in out.items():
    ok = [r for r in rows if "error" not in r]
    print(f"\n=== {name}: valid {len(ok)}/{len(rows)} · panels ok {sum(r['panels_ok'] for r in ok)} · limits ok "
          f"{sum(r['limits_ok'] for r in ok)} · cliches {sum(len(r['cliches']) for r in ok)} · copied {sum(len(r['copied_examples']) for r in ok)}"
          f" · avg {sum(r['s'] for r in ok) / max(1, len(ok)):.1f}s")
