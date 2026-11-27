"""AI living photos: a ~2 s subtle motion for the day's best stills that have no motion clip of their own,
made locally with Wan 2.2 TI2V-5B on the GPU. Only photos without people (scenery, food, temples): image-to-video
models still warp faces. Output: cache/living/<asset-or-time>.mp4, which the reel plays inside the polaroid.
Usage: living.py DAY [N]"""
import datetime as dt, io, json, os, sqlite3, sys, time
import requests
from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import clips, distill  # noqa: E402

OUT = os.path.join(HERE, "cache", "living")
MODEL = "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
FOOD = os.path.expanduser("~/foodmap/data")
SIZE = 704  # square; the polaroid shows 560 px
NEG = ("people appearing, faces, warping, morphing, melting, distorted, deformed, text changing, flicker, jitter, "
       "camera shake, fast motion, zoom, cartoon, low quality, blurry")


def has_face(img):
    try:
        import embed
        b = io.BytesIO()
        im = ImageOps.exif_transpose(img).convert("RGB")
        im.thumbnail((1280, 1280))
        im.save(b, "JPEG", quality=88)
        return bool(embed.faces(b.getvalue(), min_score=0.45))
    except Exception:
        return True  # unsure -> leave it still


def candidates(day):
    """Stills of the day without people and without a motion clip: (key, image, what it shows)."""
    notes = {n.get("asset"): n for n in distill._cache().values()}
    out = []
    hl = os.path.join(HERE, "out", "highlights.json")
    keys = distill.keys()
    for h in (json.load(open(hl)).get(day, []) if os.path.exists(hl) else []):
        n = notes.get(h["asset"]) or {}
        if n.get("people_count") or n.get("people") or n.get("immich_names"):
            continue
        key = keys.get(h.get("phone", "yogesh")) or next(iter(keys.values()))
        if clips.motion_for(h["asset"], key):
            continue
        r = requests.get(f"{distill.CFG['immich_url']}/api/assets/{h['asset']}/thumbnail", params={"size": "preview"},
                         headers={"x-api-key": key}, timeout=30)
        out.append((h["asset"], Image.open(io.BytesIO(r.content)), h.get("caption") or n.get("summary", "")))
    c = sqlite3.connect(f"file:{FOOD}/food.db?mode=ro", uri=True)
    for taken, name, photo in c.execute("select taken_at,name_en,photo from dishes where taken_at like ? and status!='error'",
                                        (day + "%",)):
        ts = dt.datetime.fromisoformat(taken).timestamp()
        p = os.path.join(FOOD, "photos", photo or "")
        if os.path.exists(p) and not clips.motion_at(ts):
            out.append((str(int(ts)), Image.open(p), f"{name}, a dish of Japanese food on the table"))
    keep, last_ts = [], {}
    for c in out:  # no people in frame; and not two shots of the same meal
        if c[0].isdigit() and any(abs(int(c[0]) - t) < 300 for t in last_ts):
            continue
        if has_face(c[1]):
            continue
        if c[0].isdigit():
            last_ts[int(c[0])] = 1
        keep.append(c)
    return keep


def save_mp4(frames, path, fps=24):
    import numpy as np
    import imageio_ffmpeg
    arr = [np.asarray(f if isinstance(f, Image.Image) else Image.fromarray((np.clip(f, 0, 1) * 255).astype("uint8")))
           for f in frames]
    h, w = arr[0].shape[:2]
    w_ = imageio_ffmpeg.write_frames(path, (w, h), fps=fps, codec="libx264", quality=8, macro_block_size=16)
    w_.send(None)
    for a in arr:
        w_.send(np.ascontiguousarray(a[..., :3]))
    w_.close()


def run(day, n=3, steps=30, frames=49):
    os.makedirs(OUT, exist_ok=True)
    todo = [c for c in candidates(day) if not os.path.exists(os.path.join(OUT, c[0] + ".mp4"))]
    photos = [c for c in todo if not c[0].isdigit()]
    food = [c for c in todo if c[0].isdigit()]
    todo = (photos + food)[:n]  # scenery first: motion shows best there
    if not todo:
        print("living: nothing to do")
        return []
    import torch
    from diffusers import AutoencoderKLWan, WanImageToVideoPipeline
    sys.path.insert(0, HERE)
    import comic
    comic.free_gpu()
    vae = AutoencoderKLWan.from_pretrained(MODEL, subfolder="vae", torch_dtype=torch.float32)
    pipe = WanImageToVideoPipeline.from_pretrained(MODEL, vae=vae, torch_dtype=torch.bfloat16)
    pipe.enable_model_cpu_offload()
    made = []
    for key, img, what in todo:
        t0 = time.time()
        im = ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"), (SIZE, SIZE))
        prompt = (f"{what}. Very subtle natural motion, like a living photograph: gentle breeze, soft light shimmer, "
                  "steam or water moving slightly, leaves swaying. The camera stays still. Realistic, high detail.")
        vid = pipe(image=im, prompt=prompt, negative_prompt=NEG, height=SIZE, width=SIZE, num_frames=frames,
                   num_inference_steps=steps, guidance_scale=5.0,
                   generator=torch.Generator("cpu").manual_seed(7)).frames[0]
        path = os.path.join(OUT, key + ".mp4")
        save_mp4(vid, path)
        made.append(path)
        print(f"living: {key} '{what[:40]}' in {time.time() - t0:.0f}s")
    del pipe
    torch.cuda.empty_cache()
    return made


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3)
