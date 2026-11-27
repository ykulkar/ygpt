"""Picture-model bake-off on real comic panels (anime style). Usage: bakeoff.py MODEL [MODEL...]
MODEL in: zimage, animagine, qwenimage, flux2.  Results: bench/images/<model>/pN.jpg + results.json; sheet: make_sheet()."""
import gc, io, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("HF_HOME", os.path.join(ROOT, "cache"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
import torch  # noqa: E402
import distill, comic  # noqa: E402

STYLE = comic.STYLES["anime"]
NEG = "lowres, bad anatomy, bad hands, extra fingers, text, watermark, signature, speech bubble, blurry, worst quality"

Y = lambda outfit, glasses: distill.person_line("Yogesh", {"outfit": outfit, "glasses": glasses})
T = lambda outfit, glasses=False: distill.person_line("Partner", {"outfit": outfit, "glasses": glasses})
PANELS = [
    {"id": "p1", "w": 1008, "h": 640, "scene": "Fushimi Inari Taisha, a long tunnel of vermilion torii gates climbing a wooded hill in light "
     "rain, Yogesh and Partner walking up the stone steps under clear umbrellas, smiling",
     "people": [Y("a charcoal wool overcoat over a grey turtleneck", True), T("a camel wool coat with a cream scarf")],
     "expect": [{"name": "Yogesh", "outfit": "charcoal coat", "glasses": True}, {"name": "Partner", "outfit": "camel coat", "glasses": False}]},
    {"id": "p2", "w": 640, "h": 1008, "scene": "inside a Shinkansen bullet train cabin, two seats by a large window, Mount Fuji with snow "
     "cap filling the window, Partner in the window seat pointing at Fuji, Yogesh leaning over to look",
     "people": [Y("a dark green quilted jacket", False), T("a white puffer jacket")],
     "expect": [{"name": "Yogesh", "outfit": "dark green jacket", "glasses": False}, {"name": "Partner", "outfit": "white puffer jacket", "glasses": False}]},
    {"id": "p3", "w": 1008, "h": 640, "scene": "small Kyoto ramen shop at night, steam rising from two bowls of spicy red ramen on a wooden "
     "counter, Yogesh and Partner on stools laughing, paper lanterns",
     "people": [Y("a navy knit sweater", True), T("a mustard cardigan over a black top")],
     "expect": [{"name": "Yogesh", "outfit": "navy sweater", "glasses": True}, {"name": "Partner", "outfit": "mustard cardigan", "glasses": False}]},
    {"id": "p4", "w": 640, "h": 1008, "scene": "festive living room with marigold garlands at night: Friend holds out his open palm showing "
     "a henna medallion with the initials J S, his friends leaning in to admire it",
     "people": ["Friend: Indian man with a slim face, tousled wavy dark hair and light stubble, wearing a pale mint-green kurta, NO glasses",
                Y("a mustard-yellow kurta", False), T("a maroon embroidered kurta")],
     "expect": [{"name": "Friend", "outfit": "mint-green kurta", "glasses": False}, {"name": "Yogesh", "outfit": "mustard-yellow kurta", "glasses": False},
                {"name": "Partner", "outfit": "maroon kurta", "glasses": False}], "allowed": "Henna initials J S on the palm are allowed."},
    {"id": "p5", "w": 1008, "h": 640, "scene": "hotel ballroom dance floor in front of a navy backdrop, the big finish of a group dance: "
     "Yogesh and Friend3 kneeling side by side with arms flung wide, Partner and Friend4 posing behind them, guests cheering",
     "people": [Y("a bright yellow kurta set", True), "Friend3: Indian man with very short dark hair and a full dark beard, in a dark navy kurta",
                T("a green salwar kameez"), "Friend4: Indian woman with long curly dark hair, in a light green saree"],
     "expect": [{"name": "Yogesh", "outfit": "yellow kurta set", "glasses": True}, {"name": "Friend3", "outfit": "navy kurta", "glasses": False},
                {"name": "Partner", "outfit": "green salwar kameez", "glasses": False}, {"name": "Friend4", "outfit": "light green saree", "glasses": False}]},
    {"id": "p6", "w": 1008, "h": 640, "scene": "rainy night in Harvard Square, group selfie of four friends outside a warmly lit chocolate "
     "shop, wet brick sidewalk, paper hot-chocolate cups, peace signs; left to right Yogesh holding the phone, Friend3 in a black cap, "
     "Partner in round glasses, Friend4 with curly hair",
     "people": [Y("a grey puffer jacket", True), "Friend3: very short dark hair, full beard, black baseball cap, navy puffer jacket",
                T("a black puffer jacket", True), "Friend4: long curly dark hair, grey jacket"],
     "expect": [{"name": "Yogesh", "outfit": "grey puffer", "glasses": True}, {"name": "Friend3", "outfit": "navy puffer, black cap", "glasses": False},
                {"name": "Partner", "outfit": "black puffer", "glasses": True}, {"name": "Friend4", "outfit": "grey jacket", "glasses": False}]},
]


SHORT = {
    "p1": "1boy, 1girl, indian man, black beard, glasses, charcoal coat, indian woman, camel coat, cream scarf, clear umbrellas, fushimi inari, torii gates, rain, smiling",
    "p2": "1boy, 1girl, indian man, black beard, dark green jacket, indian woman, white puffer jacket, pointing, shinkansen interior, window, mount fuji",
    "p3": "1boy, 1girl, indian man, black beard, glasses, navy sweater, indian woman, mustard cardigan, ramen shop, night, steam, ramen bowls, lanterns, laughing",
    "p4": "3people, indian man, mint green kurta, open palm, henna on palm, man with beard, yellow kurta, indian woman, maroon kurta, marigold garlands, night",
    "p5": "4people, two men kneeling, arms spread, yellow kurta, navy kurta, beard, glasses, woman in green salwar kameez, woman in light green saree, ballroom, dancing",
    "p6": "4people, group selfie, peace sign, night, rain, wet street, chocolate shop, man with glasses, man in black cap, woman with round glasses, woman with curly hair, paper cups",
}


def prompt_for(p):
    n = len(p["expect"])
    return (f"{STYLE}. {p['scene']}. " + " ".join(x + "." for x in p["people"])
            + f" Exactly {n} main people. No text, no letters, no speech bubbles, no watermark.")


def load(model):
    if model == "zimage":
        from diffusers import ZImagePipeline
        pipe = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16).to("cuda")
        return lambda pr, w, h, g: pipe(prompt=pr, width=w, height=h, num_inference_steps=9, guidance_scale=0.0, generator=g).images[0], pipe
    if model == "animagine":
        from diffusers import StableDiffusionXLPipeline
        pipe = StableDiffusionXLPipeline.from_pretrained("cagliostrolab/animagine-xl-4.0", torch_dtype=torch.float16).to("cuda")
        tags = "masterpiece, best quality, very aesthetic, anime, "
        by_prompt = {prompt_for(p): SHORT[p["id"]] for p in PANELS}
        return lambda pr, w, h, g: pipe(prompt=tags + by_prompt.get(pr, pr), negative_prompt=NEG, width=_r(w, 64), height=_r(h, 64),
                                        num_inference_steps=28, guidance_scale=5.0, generator=g).images[0], pipe
    if model in ("qwenimage", "flux2"):
        return None, None  # two-stage, handled in run_two_stage
    raise ValueError(model)


def _r(v, m):
    return int(round(v / m) * m)


def run_two_stage(model, prompts):
    """Big models: encode all prompts with the text encoder alone, free it, then load the drawing model alone."""
    from diffusers import PipelineQuantizationConfig
    if model == "flux2":
        from diffusers import Flux2Pipeline as P
        repo, kw = "diffusers/FLUX.2-dev-bnb-4bit", {}
        kw_te = kw_tr = {}
        steps, extra = 28, {"guidance_scale": 4.0}
    else:
        from diffusers import QwenImagePipeline as P
        repo = "Qwen/Qwen-Image-2512"
        qk = {"load_in_4bit": True, "bnb_4bit_quant_type": "nf4", "bnb_4bit_compute_dtype": torch.bfloat16}
        kw = {}
        kw_te = {"quantization_config": PipelineQuantizationConfig(quant_backend="bitsandbytes_4bit", quant_kwargs=qk,
                                                                   components_to_quantize=["text_encoder"])}
        kw_tr = {"quantization_config": PipelineQuantizationConfig(quant_backend="bitsandbytes_4bit", quant_kwargs=qk,
                                                                   components_to_quantize=["transformer"])}
        steps, extra = 30, {"true_cfg_scale": 4.0, "negative_prompt": " "}
    t0 = time.time()
    te = P.from_pretrained(repo, transformer=None, torch_dtype=torch.bfloat16, **kw_te)
    te.text_encoder.to("cuda")  # move only what's loaded (pipeline.to() trips over the missing transformer)
    embeds = []
    with torch.no_grad():
        for pr in prompts:
            if model == "flux2":
                e = te.encode_prompt(prompt=pr, device="cuda")
                embeds.append({"prompt_embeds": e[0] if isinstance(e, tuple) else e})
            else:
                pe, pm = te.encode_prompt(prompt=pr, device="cuda")
                ne, nm = te.encode_prompt(prompt=" ", device="cuda")
                embeds.append({"prompt_embeds": pe, "prompt_embeds_mask": pm, "negative_prompt_embeds": ne,
                               "negative_prompt_embeds_mask": nm})
    embeds = [{k: v.to("cpu") for k, v in e.items()} for e in embeds]
    del te; gc.collect(); torch.cuda.empty_cache()
    enc_s = time.time() - t0
    pipe = P.from_pretrained(repo, text_encoder=None, tokenizer=None, torch_dtype=torch.bfloat16, **kw_tr)
    try:
        pipe.transformer.to("cuda"); pipe.vae.to("cuda")
    except torch.cuda.OutOfMemoryError:
        torch.cuda.empty_cache(); pipe.enable_model_cpu_offload()
    extra = {k: v for k, v in extra.items() if k != "negative_prompt"}

    def draw(i, w, h, g):
        e = {k: v.to("cuda") for k, v in embeds[i].items()}
        return pipe(width=_r(w, 16), height=_r(h, 16), num_inference_steps=steps, generator=g, **e, **extra).images[0]
    return draw, pipe, enc_s


def main(models):
    res_path = os.path.join(HERE, "results.json")
    try:
        results = json.load(open(res_path))
    except (OSError, ValueError):
        results = {}
    prompts = [prompt_for(p) for p in PANELS]
    for model in models:
        comic.free_gpu()
        out_dir = os.path.join(HERE, model)
        os.makedirs(out_dir, exist_ok=True)
        t0 = time.time()
        try:
            draw, pipe = load(model)
            enc_s = 0
            if draw is None:
                draw, pipe, enc_s = run_two_stage(model, prompts)
                two = True
            else:
                two = False
        except Exception as e:
            results[model] = {"error": f"load failed: {e}"[:300]}
            json.dump(results, open(res_path, "w"), indent=1)
            print(model, "load failed:", e)
            continue
        load_s = time.time() - t0
        rows = []
        for i, p in enumerate(PANELS):
            g = torch.Generator("cuda").manual_seed(1234 + i)
            t = time.time()
            try:
                im = draw(i, p["w"], p["h"], g) if two else draw(prompts[i], p["w"], p["h"], g)
            except Exception as e:
                rows.append({"id": p["id"], "error": str(e)[:200]})
                print(model, p["id"], "failed:", e)
                torch.cuda.empty_cache()
                continue
            secs = time.time() - t
            path = os.path.join(out_dir, p["id"] + ".jpg")
            im.convert("RGB").save(path, quality=90)
            rows.append({"id": p["id"], "secs": round(secs, 1), "path": path})
            print(model, p["id"], f"{secs:.1f}s", flush=True)
        del pipe; gc.collect(); torch.cuda.empty_cache()
        results[model] = {"load_s": round(load_s, 1), "encode_s": round(enc_s, 1), "panels": rows}
        json.dump(results, open(res_path, "w"), indent=1)
    # Claude checks every image (cartoons only)
    for model, r in results.items():
        for row in r.get("panels", []):
            if row.get("path") and "qa" not in row:
                p = next(x for x in PANELS if x["id"] == row["id"])
                exp = {"count": len(p["expect"]), "expect": p["expect"], "allowed_text": p.get("allowed", "")}
                row["qa"] = distill.qa(open(row["path"], "rb").read(), exp)
                print(model, row["id"], "ok" if row["qa"].get("ok") else row["qa"].get("problems"), flush=True)
                json.dump(results, open(res_path, "w"), indent=1)


def make_sheet():
    from PIL import Image, ImageDraw, ImageFont
    results = json.load(open(os.path.join(HERE, "results.json")))
    models = [m for m in ("zimage", "animagine", "qwenimage", "flux2") if m in results]
    cw, ch, hdr = 420, 300, 110
    sheet = Image.new("RGB", (cw * len(models), hdr + ch * len(PANELS)), "white")
    d = ImageDraw.Draw(sheet)
    fb = ImageFont.truetype(comic.FONT_B, 22); fr = ImageFont.truetype(comic.FONT_R, 17)
    names = {"zimage": "Z-Image Turbo 6B (now)", "animagine": "Animagine XL 4.0 (anime)", "qwenimage": "Qwen-Image 20B", "flux2": "FLUX.2 dev 32B"}
    for c, m in enumerate(models):
        r = results[m]
        rows = r.get("panels", [])
        ok = sum(1 for x in rows if (x.get("qa") or {}).get("ok"))
        secs = [x["secs"] for x in rows if x.get("secs")]
        d.text((c * cw + 10, 10), names.get(m, m), font=fb, fill="black")
        d.text((c * cw + 10, 44), f"checks passed: {ok}/{len(PANELS)}", font=fr, fill="#0a7")
        d.text((c * cw + 10, 68), f"{(sum(secs) / len(secs)) if secs else 0:.0f} s/panel" + (f" · {r.get('error','')[:30]}" if r.get("error") else ""),
               font=fr, fill="#555")
        for i, p in enumerate(PANELS):
            row = next((x for x in rows if x["id"] == p["id"]), None)
            y = hdr + i * ch
            if row and row.get("path"):
                im = Image.open(row["path"]); im.thumbnail((cw - 10, ch - 40))
                sheet.paste(im, (c * cw + 5, y + 5))
                q = row.get("qa") or {}
                d.text((c * cw + 8, y + ch - 32), ("✓ " if q.get("ok") else "✗ ") + ("; ".join(q.get("problems") or [])[:48]),
                       font=fr, fill="#0a7" if q.get("ok") else "#c0392b")
    path = os.path.join(HERE, "bakeoff-sheet.jpg")
    sheet.save(path, quality=85)
    return path


if __name__ == "__main__":
    if sys.argv[1:] == ["sheet"]:
        print(make_sheet())
    else:
        main(sys.argv[1:])
