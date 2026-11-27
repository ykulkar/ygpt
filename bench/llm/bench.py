"""Compare local models on the jobs yGPT actually does: photo descriptions, Japanese text, food check, comic story."""
import base64, json, sys, time
import requests
from PIL import Image

C = json.load(open("/home/ygpt/day-comic/config.json"))
H = {"x-api-key": C["immich_key"]}
MODELS = sys.argv[1:] or ["qwen3.5:27b"]
OLL = "http://127.0.0.1:11434"

Image.open("/home/ygpt/day-comic/out/2026-04-04-demo.png").convert("RGB").crop((60, 1940, 770, 2620)).save("ramen.jpg")
imgs = []
for a in requests.post(C["immich_url"] + "/api/search/metadata", headers=H, json={"type": "IMAGE", "size": 3}).json()["assets"]["items"]:
    imgs.append((a["originalFileName"], requests.get(f"{C['immich_url']}/api/assets/{a['id']}/thumbnail",
                                                     params={"size": "preview"}, headers=H).content))
imgs.append(("ramen (cartoon)", open("ramen.jpg", "rb").read()))
imgs.append(("Japanese menu", open("menu.jpg", "rb").read()))

DESC = ("One sentence: what is happening in this travel photo? Name the food, landmark, transport or activity if visible, "
        "and translate any Japanese text. Don't describe faces.")
FOOD = 'Is the main subject of this photo food or a drink? Reply JSON {"food": true|false}.'
story_prompt = json.load(open("/home/ygpt/day-comic/out/2026-04-05-demo.inputs.json"))["llm_prompt"]


def chat(model, content, img=None, fmt=None):
    msg = {"role": "user", "content": content}
    if img:
        msg["images"] = [base64.b64encode(img).decode()]
    body = {"model": model, "stream": False, "think": False, "options": {"num_ctx": 8192, "temperature": 0.3},
            "messages": [msg]}
    if fmt:
        body["format"] = fmt
    t = time.time()
    r = requests.post(OLL + "/api/chat", json=body, timeout=900).json()
    return r.get("message", {}).get("content", str(r)).strip(), time.time() - t


out = {}
for m in MODELS:
    print(f"\n######## {m}")
    chat(m, "hi")  # load
    res = {"photos": [], "story": None}
    for name, img in imgs:
        d, t1 = chat(m, DESC, img)
        f, t2 = chat(m, FOOD, img, "json")
        print(f"[{name}] {t1:.0f}s  {d}\n      food? {f}")
        res["photos"].append({"img": name, "desc": d, "food": f, "s": round(t1, 1)})
    s, t = chat(m, story_prompt, fmt="json")
    try:
        js = json.loads(s)
        print(f"[story] {t:.0f}s  TITLE: {js.get('title')}")
        for p in js.get("panels", []):
            print(f"   - {p.get('caption')} | {p.get('bubble')}")
        print(f"   tagline: {js.get('tagline')}")
    except Exception:
        print(f"[story] {t:.0f}s  INVALID JSON: {s[:200]}")
    res["story"] = {"raw": s, "s": round(t, 1)}
    out[m] = res
    requests.post(OLL + "/api/generate", json={"model": m, "keep_alive": 0})
json.dump(out, open("results-" + "_".join(x.replace(":", "-").replace("/", "-") for x in MODELS) + ".json", "w"),
          ensure_ascii=False, indent=1)
