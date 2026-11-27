"""Build a LoRA training set of Yogesh and Partner from tagged Immich photos (all local).
Solo shots of each + some of both together; head-and-shoulders crops at 1024px; varied (CLIP); captioned with trigger words.
Output: lora/data/ (imagefolder with metadata.jsonl, "text" column)."""
import io, json, os, random, sys
import requests
from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import embed  # noqa: E402

C = json.load(open(os.path.join(os.path.dirname(HERE), "config.json")))
K, B = C["immich_key"], C["immich_url"]
OUT = os.path.join(HERE, "data")
TOKENS = {"Yogesh": "ykm man", "Partner": "tnv woman"}
PER_SOLO, PER_PAIR = 26, 12


def assets_by_people():
    items, page = [], 1
    while page:
        r = requests.post(B + "/api/search/metadata", headers={"x-api-key": K}, timeout=60,
                          json={"type": "IMAGE", "size": 500, "page": page}).json()["assets"]
        items += r["items"]
        page = int(r["nextPage"]) if r.get("nextPage") else None
    out = []
    for a in items:
        d = requests.get(f"{B}/api/assets/{a['id']}", headers={"x-api-key": K}, timeout=30).json()
        names = {p["name"] for p in d.get("people") or [] if p.get("name")}
        if names & set(TOKENS):
            out.append((a["id"], names))
    return out


def preview(aid):
    b = requests.get(f"{B}/api/assets/{aid}/thumbnail", params={"size": "preview"}, headers={"x-api-key": K}, timeout=60).content
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(b))).convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return im, buf.getvalue()


def crop_for(im, faces_, who, refs):
    """Find the faces of the people we want (by reference similarity) and crop head-and-shoulders around them."""
    picked = []
    for nm in who:
        best = max(faces_, key=lambda f: max(embed.cos(f["emb"], e) for e in refs[nm]), default=None)
        if best is None or max(embed.cos(best["emb"], e) for e in refs[nm]) < 0.45:
            return None
        picked.append(best)
    x1 = min(f["box"][0] for f in picked); y1 = min(f["box"][1] for f in picked)
    x2 = max(f["box"][2] for f in picked); y2 = max(f["box"][3] for f in picked)
    fh = max(f["box"][3] - f["box"][1] for f in picked)
    if fh < 90:  # face too small to learn from
        return None
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2 + fh * 0.9
    side = max(x2 - x1 + fh * 2.2, fh * 3.6)
    side = min(side, im.width, im.height)
    left = int(max(0, min(im.width - side, cx - side / 2)))
    top = int(max(0, min(im.height - side, cy - side / 2)))
    c = im.crop((left, top, left + int(side), top + int(side)))
    if c.width < 512:
        return None
    return c.resize((1024, 1024), Image.LANCZOS)


def main():
    os.makedirs(OUT, exist_ok=True)
    refs = embed.ref_faces()
    tagged = assets_by_people()
    random.Random(7).shuffle(tagged)
    groups = {("Yogesh",): [], ("Partner",): [], ("Yogesh", "Partner"): []}
    for aid, names in tagged:
        key = tuple(n for n in ("Yogesh", "Partner") if n in names)
        if key not in groups or len(names) > len(key) + 1:  # skip big group shots
            continue
        want = PER_PAIR if len(key) == 2 else PER_SOLO
        if len(groups[key]) >= want * 3:  # enough candidates
            continue
        try:
            im, jpg = preview(aid)
            fs = embed.faces(jpg)
            crop = crop_for(im, fs, key, refs)
        except Exception as e:
            print("skip", aid, e)
            continue
        if crop is None:
            continue
        b = io.BytesIO(); crop.save(b, "JPEG", quality=90)
        groups[key].append({"aid": aid, "img": crop, "vec": embed.clip_image(b.getvalue()), "score": 7})
        print(key, len(groups[key]))
        if all(len(groups[k]) >= (PER_PAIR if len(k) == 2 else PER_SOLO) * 3 for k in groups):
            break
    meta = []
    for key, cands in groups.items():
        want = PER_PAIR if len(key) == 2 else PER_SOLO
        for k, c in enumerate(embed.diverse(cands, want, weight=0.3)):
            fn = f"{'_'.join(n.lower() for n in key)}_{k:02d}.jpg"
            c["img"].save(os.path.join(OUT, fn), quality=92)
            text = "a photo of " + " and ".join(TOKENS[n] for n in key)
            meta.append({"file_name": fn, "text": text})
    with open(os.path.join(OUT, "metadata.jsonl"), "w") as f:
        for m in meta:
            f.write(json.dumps(m) + "\n")
    print({"/".join(k): sum(1 for m in meta if m["file_name"].startswith("_".join(n.lower() for n in k) + "_")) for k in groups})


if __name__ == "__main__":
    main()
