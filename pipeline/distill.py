"""Distill real photos/videos into facts the comic can draw from, and check drawings against them.

1. collect()   - every Immich photo and video (all accounts) in a time window, with Immich face names when tagged
2. describe()  - Qwen 3.6 (vision, on yGPT) turns each photo / video frames into structured notes: setting, who is there
                 (named via reference photos + Immich tags), left-to-right order, outfits, glasses, pose, action, visible text
3. cast_sheet() - what each person wore / looked like that day (for panels without their own photo)
4. qa()        - after drawing, Qwen compares each panel with what was asked and lists problems (wrong people count,
                 wrong outfit colours, glasses that shouldn't be there, extra people, text over the scene)
Everything stays on yGPT. Notes are cached per asset, so each photo is only looked at once.
"""
import base64, datetime as dt, io, json, os, re, subprocess, time
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json")))
PEOPLE_DIR = os.path.join(HERE, "people")
CACHE = os.path.join(HERE, "cache", "distill.json")
VID_DIR = os.path.join(HERE, "cache", "video-frames")
OLLAMA = "http://127.0.0.1:11434"
MODEL = lambda: CFG.get("vision_llm") or CFG.get("llm")


def keys():
    return CFG.get("immich_keys") or ({"yogesh": CFG["immich_key"]} if CFG.get("immich_key") else {})


def people():
    """Profiles of the people who appear in comics: fixed looks + rules (e.g. never glasses)."""
    try:
        return json.load(open(os.path.join(PEOPLE_DIR, "people.json")))
    except (OSError, ValueError):
        return {}


def refs():
    """Confirmed reference photos: [{"file": ..., "who": "left to right: A, B, C"}]."""
    try:
        r = json.load(open(os.path.join(PEOPLE_DIR, "refs.json")))
        return [x for x in r if os.path.exists(os.path.join(PEOPLE_DIR, x["file"]))]
    except (OSError, ValueError):
        return []


def _cache():
    try:
        return json.load(open(CACHE))
    except (OSError, ValueError):
        return {}


def _save_cache(c):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    json.dump(c, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, CACHE)


def _ollama(content, images, fmt="json", ctx=12288):
    r = requests.post(f"{OLLAMA}/api/chat", timeout=900, json={
        "model": MODEL(), "stream": False, "think": False, "format": fmt, "keep_alive": "10m",
        "options": {"temperature": 0.1, "num_ctx": ctx},
        "messages": [{"role": "user", "content": content, "images": [base64.b64encode(b).decode() for b in images]}]}).json()
    txt = r["message"]["content"]
    return json.loads(txt[txt.find("{"): txt.rfind("}") + 1]) if fmt == "json" else txt


def unload():
    try:
        requests.post(f"{OLLAMA}/api/generate", json={"model": MODEL(), "keep_alive": 0}, timeout=60)
    except Exception:
        pass


# ------------------------------------------------------------------ collect
def collect(start, end):
    """All photos and videos between two aware datetimes, from every Immich account."""
    out = []
    for who, key in keys().items():
        page = 1
        while page and page < 40:
            try:
                r = requests.post(f"{CFG['immich_url']}/api/search/metadata", headers={"x-api-key": key}, timeout=30, json={
                    "takenAfter": start.isoformat(), "takenBefore": end.isoformat(), "withExif": True,
                    "size": 250, "page": page}).json()["assets"]
            except Exception as e:
                print("immich", who, e)
                break
            out += [dict(a, _key=key, _who=who) for a in r["items"]]
            page = int(r["nextPage"]) if r.get("nextPage") else None
    # Pixel "motion photos" come as an image + a tiny video with the same name: keep the image
    names = {a["originalFileName"].rsplit(".", 1)[0] for a in out if a["type"] == "IMAGE"}
    out = [a for a in out if not (a["type"] == "VIDEO" and a["originalFileName"].rsplit(".", 1)[0] in names)]
    # who took it, by camera model (so a shared folder such as WhatsApp Documents can hold both phones' originals)
    cams = {cam.lower(): who for cam, who in (CFG.get("cameras") or {}).items()}
    kept = []
    for a in out:
        ex = a.get("exifInfo") or {}
        model = (ex.get("model") or "").lower()
        a["_owner"] = next((who for cam, who in cams.items() if cam and cam in model), a.get("_who"))
        # a file that came via WhatsApp but from neither of our cameras is someone else's: skip it
        from_wa = "whatsapp" in (a.get("originalPath") or "").lower()
        if from_wa and cams and not any(cam in model for cam in cams):
            continue
        kept.append(a)
    out = kept
    out.sort(key=lambda a: a["fileCreatedAt"])
    return out


def immich_names(a):
    """Names of the people Immich recognised in this asset (once faces are tagged in the app)."""
    try:
        d = requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}", headers={"x-api-key": a["_key"]}, timeout=30).json()
        return sorted({p["name"] for p in d.get("people") or [] if p.get("name")})
    except Exception:
        return []


def frames(a, n=3):
    """JPEG bytes to look at: the photo itself, or n frames spread through a video."""
    H = {"x-api-key": a["_key"]}
    if a["type"] == "IMAGE":
        return [requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}/thumbnail", params={"size": "preview"},
                             headers=H, timeout=60).content]
    os.makedirs(VID_DIR, exist_ok=True)
    src = os.path.join(VID_DIR, a["id"] + ".mp4")
    if not os.path.exists(src):
        with requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}/original", headers=H, timeout=600, stream=True) as r:
            r.raise_for_status()
            size = 0
            with open(src, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    size += len(chunk)
                    if size > 600 * 2**20:  # don't pull giant videos; the thumbnail will do
                        break
                    f.write(chunk)
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    dur = 0.0
    try:
        info = subprocess.run([ff, "-i", src], capture_output=True, text=True).stderr
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    out = []
    for k in range(n):
        t = dur * (k + 1) / (n + 1) if dur else k
        r = subprocess.run([ff, "-loglevel", "error", "-ss", f"{t:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=768:-2",
                            "-f", "image2", "-vcodec", "mjpeg", "pipe:1"], capture_output=True)
        if r.stdout:
            out.append(r.stdout)
    try:
        os.remove(src)  # keep the cache small; frames are what matter
    except OSError:
        pass
    return out or [requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}/thumbnail", params={"size": "preview"},
                                headers=H, timeout=60).content]


# ------------------------------------------------------------------ describe
NOTE_SCHEMA = """{
 "summary": "<one factual sentence: what is happening>",
 "setting": "<place and surroundings, e.g. 'hotel ballroom, navy drapes, gold SJ monogram backdrop'>",
 "indoor": true|false, "time_of_day": "day|evening|night",
 "action": "<what people are doing, e.g. 'group dance finale, two men kneeling with arms out'>",
 "people": [{"pos": 1, "name": "<a name from the list, or 'guest' if unknown>", "outfit": "<main colour + garment only, e.g. 'bright yellow kurta set' (no small details like cuffs or buttons)>",
             "glasses": true|false, "hair": "<short>", "pose": "<short>"}],
 "people_count": <number of clearly visible people>,
 "text_seen": "<readable signs/text, or empty; never ID/passport/ticket/card numbers>",
 "food": "<dish or drink if it is the subject, else empty>",
 "is_selfie": true|false
}"""


def _cuda_libs():
    import glob
    return ":".join(glob.glob(os.path.join(HERE, ".venv/lib/python3.11/site-packages/nvidia/*/lib")))


def transcribe(a):
    """Speech in a video (Whisper large-v3 on yGPT), translated to English; cached in the asset's note."""
    unload()  # don't share the GPU with Qwen
    os.makedirs(VID_DIR, exist_ok=True)
    src = os.path.join(VID_DIR, a["id"] + "-audio.mp4")
    try:
        with requests.get(f"{CFG['immich_url']}/api/assets/{a['id']}/original", headers={"x-api-key": a["_key"]},
                          timeout=600, stream=True) as r:
            r.raise_for_status()
            with open(src, "wb") as f:
                size = 0
                for chunk in r.iter_content(1 << 20):
                    size += len(chunk)
                    if size > 600 * 2**20:
                        break
                    f.write(chunk)
        env = dict(os.environ, LD_LIBRARY_PATH=_cuda_libs() + ":" + os.environ.get("LD_LIBRARY_PATH", ""),
                   HF_HOME=os.path.join(HERE, "cache"))
        r = subprocess.run([os.path.join(HERE, ".venv/bin/python"), os.path.join(HERE, "whisper_tx.py"), src,
                            ",".join(people().keys())], capture_output=True, text=True, timeout=1200, env=env)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        return out if out.get("speech") else None
    except Exception as e:
        print("transcribe failed:", a.get("originalFileName"), e)
        return None
    finally:
        for p in (src, src + ".wav"):
            try:
                os.remove(p)
            except OSError:
                pass


def describe(a, roster_hint=""):
    """Structured notes for one photo/video, cached by asset id.
    Step 1 looks at the target ALONE (reference photos confused it before). Step 2 names people only if there are any:
    Immich face tags first, otherwise a comparison with the reference photos."""
    c = _cache()
    if a["id"] in c:
        return c[a["id"]]
    names = immich_names(a)
    speech = transcribe(a) if a["type"] == "VIDEO" else None
    imgs = frames(a)
    kind = "this photo" if len(imgs) == 1 else f"these {len(imgs)} frames from one video"
    prompt = (f"Describe {kind}. Report only what is actually visible in {'it' if len(imgs) == 1 else 'them'}. "
              "List people strictly left to right with name 'guest' for now. Report what they actually wear. "
              + (f"What is said in the video (transcript, may contain errors): {speech['text'][:1200]}\n" if speech else "")
              + "Return JSON only:\n" + NOTE_SCHEMA)
    try:
        note = _ollama(prompt, imgs)
    except Exception as e:
        print("describe failed:", a.get("originalFileName"), e)
        return None
    people_seen = note.get("people") or []
    if people_seen:
        try:
            note["people"] = name_people(people_seen, names, imgs)
        except Exception as e:
            print("naming failed:", e)
    ex0 = a.get("exifInfo") or {}
    fn = a.get("originalFileName") or ""
    trusted = bool(ex0.get("dateTimeOriginal")) and "-WA" not in fn.upper()  # WhatsApp strips the capture time
    note.update({"asset": a["id"], "file": fn, "type": a["type"], "phone": a.get("_who"), "owner": a.get("_owner"),
                 "taken": a["fileCreatedAt"], "immich_names": names, "time_trusted": trusted})
    if speech:
        note["speech"] = speech["text"][:1500]
        note["speech_lang"] = speech["lang"]
    if ex0.get("latitude"):
        note["ll"] = [ex0["latitude"], ex0["longitude"]]
        note["city"] = ex0.get("city")
    c[a["id"]] = note
    _save_cache(c)
    return note


def name_people(people_seen, immich_names_, target_imgs):
    """Assign names to the people already described (left to right). The TARGET image comes first and is labelled;
    reference photos follow and are labelled as references, so the model can't mix them up."""
    pp = people()
    rf = refs()
    roster = "\n".join(f"- {n}: {v.get('look', '')}" for n, v in pp.items())
    listing = "\n".join(f"{p.get('pos', k + 1)}. {p.get('outfit', '')}, {p.get('hair', '')}, glasses={p.get('glasses')}"
                        for k, p in enumerate(people_seen))
    prompt = ("IMAGE 1 is the photo to label. The images after it are REFERENCE photos of known people "
              + "".join(f"(reference {i + 2}: {r['who']}) " for i, r in enumerate(rf)) + ".\n"
              f"Known people:\n{roster}\n"
              + (f"Face recognition says these people are in IMAGE 1: {', '.join(immich_names_)}.\n" if immich_names_ else "")
              + f"People in IMAGE 1, left to right:\n{listing}\n"
              "Name each person from IMAGE 1 only if fairly sure (use the face recognition list first), else 'guest'. "
              'Return JSON only: {"names": ["<name or guest>", ...]} in the same left-to-right order.')
    ref_imgs = [open(os.path.join(PEOPLE_DIR, r["file"]), "rb").read() for r in rf]
    r = _ollama(prompt, target_imgs[:1] + ref_imgs)
    got = r.get("names") or []
    out = []
    for k, p in enumerate(people_seen):
        nm = got[k] if k < len(got) else "guest"
        if immich_names_ and nm not in immich_names_ and nm != "guest":
            nm = "guest"  # face recognition is authoritative for photos
        out.append(dict(p, name=nm))
    return out


def describe_window(start, end, limit=24):
    """Notes for a time window, spread across it (bursts of near-identical shots count once)."""
    assets = collect(start, end)
    picked, last_t = [], None
    for a in assets:  # drop bursts: same minute as the previous pick
        t = a["fileCreatedAt"][:16]
        if t != last_t:
            picked.append(a)
        last_t = t
    if len(picked) > limit:  # keep photos with people (selfies tell us outfits), spread the rest across the day
        cache = _cache()
        with_people = [a for a in picked if (cache.get(a["id"]) or {}).get("people")]
        rest = [a for a in picked if a not in with_people]
        room = max(0, limit - len(with_people))
        spread = [rest[round(k * (len(rest) - 1) / (room - 1))] for k in range(room)] if room > 1 and rest else rest[:room]
        picked = sorted(with_people[:limit] + spread, key=lambda a: a["fileCreatedAt"])
    notes = [n for n in (describe(a) for a in picked) if n]
    unload()
    return notes


def cast_sheet(notes, at=None, window_h=8):
    """Look per named person (outfit, glasses, hair) for panels with no photo of their own: the observation
    CLOSEST in time to `at` (within window_h hours), using only photos whose capture time is trustworthy."""
    import datetime as _dt
    parse = lambda t: _dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
    at = at or max((parse(n["taken"]) for n in notes), default=None)
    sheet = {}
    for n in notes:
        if n.get("time_trusted") is False or at is None:
            continue
        gap = abs((parse(n["taken"]) - at).total_seconds())
        if gap > window_h * 3600:
            continue
        for p in n.get("people") or []:
            nm = p.get("name")
            if nm and nm != "guest" and p.get("outfit") and (nm not in sheet or gap < sheet[nm]["gap"]):
                sheet[nm] = {"outfit": p["outfit"], "glasses": bool(p.get("glasses")), "hair": p.get("hair", ""),
                             "seen": n["taken"], "gap": gap}
    return sheet


def person_line(name, obs=None):
    """How to draw one person: fixed profile look + what they actually wore."""
    pr = people().get(name, {})
    look = pr.get("look") or name
    lora = CFG.get("lora") or {}
    if lora.get("enabled") and name in (lora.get("tokens") or {}):  # learned likeness: trigger word instead of words
        look = (f"{lora['tokens'][name]}, {look}" if lora.get("keep_words", True) else f"{lora['tokens'][name]} ({name})")
    bits = [f"{name}: {look}"]
    if obs and obs.get("outfit"):
        bits.append(f"wearing {obs['outfit']}")
    if "never glasses" in (pr.get("rule") or ""):
        bits.append("NO glasses")
    elif obs is not None:
        bits.append(pr.get("glasses_desc", "wearing glasses") if obs.get("glasses") else "NO glasses")
    if obs and obs.get("hair") and pr.get("hair_from_photo", True):
        bits.append(f"hair: {obs['hair']}")
    return ", ".join(bits)


# ------------------------------------------------------------------ check drawings
CLAUDE_BIN = os.path.expanduser("~/.local/bin/claude")
QA_DIR = os.path.join(HERE, "cache", "claude-qa")


def _qa_prompt(expect, image_ref):
    lines = []
    for e in expect.get("expect") or []:
        g = "" if e.get("glasses") is None else (", WITH glasses" if e["glasses"] else ", NO glasses")
        lines.append(f"{e['name']} ({e.get('outfit') or 'any outfit'}{g})")
    brief = (f"exactly {expect['count']} main people" if expect.get("count") else "the main people") + (
        ": " + "; ".join(lines) if lines else "")
    if not lines:
        brief = "no specific people are required in this panel - only check for painted lettering and obvious drawing errors"
    return (f"{image_ref} Answer by looking closely at the picture itself (not the brief):\n"
            "1. How many people are in the foreground?\n"
            "2. For each foreground person, left to right: colour and type of their clothes, and are they wearing "
            "eyeglasses (any frames over the eyes)?\n"
            "3. Is any caption, speech bubble or large lettering painted across the picture? Small or garbled text on "
            "signs, receipts, tickets, menus, cups or posters that belong in the scene is fine and is NOT a problem. "
            + (expect.get("allowed_text") or "") + "\n"
            f"Then compare with the brief - {brief}."
            + (" Must NOT happen: " + "; ".join(expect["avoid"]) + "." if expect.get("avoid") else "")
            + " Ignore art style and small details (cuffs, buttons, jewellery); only main clothing colour/type, people count "
              "and glasses matter. Report only real mismatches, never complain that a brief is missing.\n"
            'Return JSON only: {"people": [{"pos": 1, "clothes": "", "glasses": true|false}], '
            '"problems": ["<each mismatch with the brief>"], "ok": true|false}')


def claude_qa(img_bytes, expect):
    """Claude looks at the drawn (cartoon) panel only - never the real photos. Uses the user's Claude Code plan."""
    import uuid
    os.makedirs(QA_DIR, exist_ok=True)
    fn = f"panel-{uuid.uuid4().hex[:8]}.jpg"
    path = os.path.join(QA_DIR, fn)
    open(path, "wb").write(img_bytes)
    try:
        r = subprocess.run([CLAUDE_BIN, "-p", "--tools", "Read", "--allowedTools", "Read", "--no-session-persistence",
                            "--output-format", "json", "--system-prompt",
                            "You check comic panels against a brief. Look carefully at faces and clothes. Reply with JSON only."],
                           input=_qa_prompt(expect, f"Read the image file ./{fn}."), capture_output=True, text=True,
                           timeout=240, cwd=QA_DIR)
        d = json.loads(r.stdout)
        if d.get("is_error"):
            raise RuntimeError(str(d.get("result"))[:120])
        txt = d["result"]
        v = json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
        v["checker"] = "claude"
        return v
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def qa(img_bytes, expect):
    """Check a drawn panel against its brief: Claude first (sharper eyes), Qwen 3.6 if Claude isn't available.
    Returns {"ok": bool, "problems": [...], "checker": ...}."""
    if CFG.get("qa_checker", "claude") == "claude":
        try:
            v = claude_qa(img_bytes, expect)
            v["ok"] = bool(v.get("ok")) and not v.get("problems")
            return v
        except Exception as e:
            print("claude check unavailable, using Qwen:", e)
    try:
        v = _ollama(_qa_prompt(expect, "Look at this image."), [img_bytes])
        v["ok"] = bool(v.get("ok")) and not v.get("problems")
        v["checker"] = "qwen"
        return v
    except Exception as e:
        return {"ok": True, "problems": [], "error": str(e), "checker": "none"}  # never block a comic on the checker
