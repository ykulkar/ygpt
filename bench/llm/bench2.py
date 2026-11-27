"""Full local-model benchmark on yGPT's real jobs. Usage: bench2.py MODEL [MODEL...]
Writes results/<model>.json; score.py turns them into a table."""
import base64, json, os, re, sys, time
import requests

OLL = "http://127.0.0.1:11434"
B = os.path.dirname(os.path.abspath(__file__))
os.makedirs(f"{B}/results", exist_ok=True)

# --- the production prompts, verbatim ---
DESC = ("One sentence: what is happening in this travel photo? Name the food, landmark, transport or activity if visible. "
        "Don't describe people's faces.")
FOOD = ('Is the main subject of this photo food or a drink someone is about to have '
        '(a meal, dish, snack, dessert, street food, coffee, cocktail)? A menu, a shop front '
        'or a food sample display does not count. Reply JSON {"food": true|false}.')
CATS = ["ramen", "sushi", "street food", "sweets", "drinks", "convenience store", "other"]
DISH = ("You are a Japanese food expert. Look at this photo of food or drink from a trip to Japan. "
        "Reply with ONLY a JSON object with keys: name_en (specific dish name in English, e.g. 'Tonkotsu ramen'), "
        "name_ja (the dish name in Japanese script, e.g. '豚骨ラーメン'), category (exactly one of: "
        + ", ".join(CATS) + "), description (one appetising sentence, max 20 words). "
        "If it was bought at a konbini (7-Eleven, Lawson, FamilyMart), use category 'convenience store'.")

images = [dict(x, path=f"{B}/japan/{x['file']}", set="japan") for x in json.load(open(f"{B}/japan/index.json"))]
images += [dict(x, path=f"{B}/mine/{x['file']}", set="mine") for x in json.load(open(f"{B}/mine/index.json"))]
stories = sorted(os.listdir(f"{B}/stories"))


def chat(model, content, img=None, fmt=None, temp=0.2, ctx=8192):
    msg = {"role": "user", "content": content}
    if img:
        msg["images"] = [base64.b64encode(open(img, "rb").read()).decode()]
    body = {"model": model, "stream": False, "think": False, "options": {"num_ctx": ctx, "temperature": temp},
            "messages": [msg], "keep_alive": "10m"}
    if fmt:
        body["format"] = fmt
    t = time.time()
    try:
        r = requests.post(OLL + "/api/chat", json=body, timeout=900).json()
        out = r.get("message", {}).get("content") or r.get("error", "")
    except Exception as e:
        out = f"ERROR {e}"
    return out.strip(), round(time.time() - t, 1)


for model in sys.argv[1:]:
    fn = f"{B}/results/" + re.sub(r"[^A-Za-z0-9.]+", "_", model) + ".json"
    res = {"model": model, "photos": [], "stories": []}
    print(f"\n######## {model}", flush=True)
    _, load = chat(model, "Say OK.")
    res["load_s"] = load
    for x in images:
        d, td = chat(model, DESC, x["path"])
        f, tf = chat(model, FOOD, x["path"], "json")
        row = {"file": x["file"], "set": x["set"], "truth": x.get("truth"), "desc": d, "desc_s": td, "food": f, "food_s": tf}
        if x["set"] == "japan" and x.get("kind") == "food":
            row["dish"], row["dish_s"] = chat(model, DISH, x["path"], "json")
        res["photos"].append(row)
        print(f"  {x['file'][:24]:24s} {td:5.1f}s | {d[:110]}", flush=True)
    for s in stories:
        p = open(f"{B}/stories/{s}").read()
        out, t = chat(model, p, fmt="json", temp=0.8)
        res["stories"].append({"day": s[:-4], "raw": out, "s": t})
        print(f"  story {s[:-4]} {t:.0f}s", flush=True)
    requests.post(OLL + "/api/generate", json={"model": model, "keep_alive": 0})
    json.dump(res, open(fn, "w"), ensure_ascii=False, indent=1)
    print("saved", fn, flush=True)
