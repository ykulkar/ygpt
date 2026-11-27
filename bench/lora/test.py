import os, sys, torch, json
sys.path.insert(0, os.path.expanduser("~/day-comic"))
os.environ.setdefault("HF_HOME", os.path.expanduser("~/day-comic/cache")); os.environ.setdefault("HF_HUB_OFFLINE", "1")
import comic
from diffusers import ZImagePipeline
from PIL import Image, ImageDraw, ImageFont
S = comic.STYLES["anime"]
OUT = os.path.expanduser("~/day-comic/lora/test"); os.makedirs(OUT, exist_ok=True)
scenes = {
 "torii": "medium shot. {Y} and {T} walking up through a tunnel of vermilion torii gates at Fushimi Inari, smiling at each other. {Y} wears a navy knit sweater and dark rectangular glasses; {T} wears a camel coat.",
 "portrait": "close-up portrait. {Y} laughing at a Kyoto ramen counter, steam rising, wearing dark rectangular glasses and a grey jacket.",
 "partner": "close-up portrait. {T} smiling in a Kyoto cafe holding a matcha latte, wearing a mustard cardigan, autumn leaves outside the window.",
}
WORDS0 = None
WORDS = {"Y": "Yogesh, an Indian man with fair skin, short cropped black hair and a short trimmed black beard",
         "T": "Partner, an Indian woman with fair skin and shoulder-length dark hair"}
TOK = {"Y": "ykm man, " + WORDS["Y"], "T": "tnv woman, " + WORDS["T"]}
configs = [("no LoRA", None, 0), ("words+LoRA 0.5", "final", 0.5), ("words+LoRA 0.8", "final", 0.8), ("words+LoRA 1.0", "final", 1.0)]
pipe = ZImagePipeline.from_pretrained("Tongyi-MAI/Z-Image-Turbo", torch_dtype=torch.bfloat16).to("cuda")
imgs = {}
for label, ck, scale in configs:
    if ck:
        pipe.unload_lora_weights()
        path = os.path.expanduser("~/day-comic/lora/out" + ("" if ck == "final" else "/" + ck))
        pipe.load_lora_weights(path, weight_name="pytorch_lora_weights.safetensors", adapter_name="c")
        pipe.set_adapters(["c"], adapter_weights=[scale])
    for k, sc in scenes.items():
        names = TOK if ck else WORDS
        pr = f"{S}. " + sc.format(Y=names["Y"], T=names["T"])
        im = pipe(prompt=pr, width=768, height=768, num_inference_steps=9, guidance_scale=0.0,
                  generator=torch.Generator("cuda").manual_seed(42)).images[0]
        imgs[(label, k)] = im; im.save(f"{OUT}/{label.replace(' ','_').replace(',','')}_{k}.jpg", quality=90)
        print(label, k, flush=True)
cw = 330; f = ImageFont.truetype(comic.FONT_B, 22)
sheet = Image.new("RGB", (cw * (len(scenes) + 1), 40 + cw * len(configs)), "white"); d = ImageDraw.Draw(sheet)
for r, (label, _, _) in enumerate(configs):
    d.text((10, 40 + r * cw + cw // 2), label, font=f, fill="black")
    for c, k in enumerate(scenes):
        im = imgs[(label, k)].copy(); im.thumbnail((cw - 6, cw - 6)); sheet.paste(im, ((c + 1) * cw, 40 + r * cw))
for c, k in enumerate(scenes): d.text(((c + 1) * cw + 10, 8), k, font=f, fill="black")
sheet.save(os.path.expanduser("~/day-comic/lora/lora-test-sheet2.jpg"), quality=85); print("sheet done")
