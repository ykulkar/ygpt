"""Original background music for the day reels, composed locally with MusicGen (stereo medium) on the GPU.
A small library is made once (music/*.wav); each reel picks one by the day and fades it to the video's length.
Usage: music.py library [N]   (re)make the library."""
import json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "music")
MODEL = "facebook/musicgen-stereo-medium"
PROMPTS = [
    "gentle Japanese koto melody over a soft lo-fi hip hop beat, warm vinyl crackle, relaxed travel vlog, pentatonic, 85 bpm",
    "uplifting Japanese shamisen and taiko with bright acoustic guitar, cheerful travel montage, festival mood, 110 bpm",
    "calm shakuhachi flute and koto, peaceful zen garden ambience, light chimes, cinematic, slow and airy",
    "Japanese city pop, groovy bass, electric piano, 80s Tokyo night drive, upbeat and nostalgic, 105 bpm",
    "playful Japanese anime slice-of-life background music, piano and glockenspiel, light strings, happy and bouncy, 120 bpm",
    "lo-fi chillhop with koto plucks and soft rhodes piano, rainy Kyoto cafe, mellow drums, 80 bpm",
    "cinematic Japanese orchestral travel theme, koto, strings and soft taiko, hopeful and sweeping",
    "acoustic Japanese folk, shamisen and nylon guitar, warm countryside train journey, gentle rhythm, 95 bpm",
]


def library(n=len(PROMPTS), seconds=50, only=None):
    import torch
    from transformers import AutoProcessor, MusicgenForConditionalGeneration
    import wave
    sys.path.insert(0, HERE)
    import comic
    comic.free_gpu()
    os.makedirs(LIB, exist_ok=True)
    proc = AutoProcessor.from_pretrained(MODEL)
    model = MusicgenForConditionalGeneration.from_pretrained(MODEL, torch_dtype=torch.float16).to("cuda")
    sr = model.config.audio_encoder.sampling_rate
    try:
        meta = json.load(open(os.path.join(LIB, "library.json")))
    except (OSError, ValueError):
        meta = {}
    for i, prompt in enumerate(PROMPTS[:n]):
        if only and i + 1 not in only:
            continue
        for attempt in range(4):  # MusicGen sometimes drifts into silence; keep a take with no gaps
            inp = proc(text=[prompt], padding=True, return_tensors="pt").to("cuda")
            with torch.no_grad():
                audio = model.generate(**inp, do_sample=True, guidance_scale=3.5, max_new_tokens=int(seconds * 50))
            a = audio[0].float().cpu().numpy().T  # (samples, channels)
            if not gaps(a, sr):
                break
            print(f"track {i + 1}: quiet gap, retrying")
        a = a / max(1e-6, np.abs(a).max()) * 0.89
        path = os.path.join(LIB, f"track{i + 1:02d}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(a.shape[1]); w.setsampwidth(2); w.setframerate(sr)
            w.writeframes((a * 32767).astype("<i2").tobytes())
        meta[os.path.basename(path)] = {"prompt": prompt, "seconds": round(len(a) / sr, 1)}
        print("made", path, meta[os.path.basename(path)]["seconds"], "s")
    json.dump(meta, open(os.path.join(LIB, "library.json"), "w"), indent=1)


STYLE_PROMPTS = {
    "physics": "minimal electronic music, pulsing analog synth arpeggios, curious and scientific, Tokyo at night, 100 bpm",
    "ink": "traditional Japanese koto and shakuhachi, calm autumn garden, light wooden percussion, elegant, 80 bpm",
    "arcade": "8-bit chiptune video game music, upbeat Japanese arcade melody, square wave lead, catchy, 140 bpm",
    "material": "calm minimal lo-fi piano and soft electric piano, clean and professional, gentle beat, 90 bpm",
    "constellation": "dreamy ambient music, celesta and soft synth pads, music box melody, starry night sky, slow and gentle",
}


def style_tracks(names=None, seconds=50):
    """One soundtrack per reel style: music/style-<name>.wav."""
    import torch, wave
    from transformers import AutoProcessor, MusicgenForConditionalGeneration
    sys.path.insert(0, HERE)
    import comic
    comic.free_gpu()
    proc = AutoProcessor.from_pretrained(MODEL)
    model = MusicgenForConditionalGeneration.from_pretrained(MODEL, torch_dtype=torch.float16).to("cuda")
    sr = model.config.audio_encoder.sampling_rate
    for name, prompt in STYLE_PROMPTS.items():
        if names and name not in names:
            continue
        for attempt in range(4):
            inp = proc(text=[prompt], padding=True, return_tensors="pt").to("cuda")
            with torch.no_grad():
                audio = model.generate(**inp, do_sample=True, guidance_scale=3.5, max_new_tokens=int(seconds * 50))
            a = audio[0].float().cpu().numpy().T
            if not gaps(a, sr):
                break
        a = a / max(1e-6, np.abs(a).max()) * 0.89
        path = os.path.join(LIB, f"style-{name}.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(a.shape[1]); w.setsampwidth(2); w.setframerate(sr)
            w.writeframes((a * 32767).astype("<i2").tobytes())
        print("made", path)


def gaps(a, sr):
    """Seconds that are much quieter than the track's own median (dropouts)."""
    r = [float(np.sqrt((a[k * sr:(k + 1) * sr] ** 2).mean())) for k in range(len(a) // sr)]
    med = float(np.median(r)) if r else 0
    return [k for k, x in enumerate(r) if x < 0.3 * med]


def pick(day):
    """The day's track (rotates through the library)."""
    tracks = sorted(f for f in os.listdir(LIB) if f.endswith(".wav") and f.startswith("track")) if os.path.isdir(LIB) else []
    if not tracks:
        return None
    import datetime as dt
    return os.path.join(LIB, tracks[dt.date.fromisoformat(day).toordinal() % len(tracks)])


if __name__ == "__main__":
    if sys.argv[1] == "library":
        library(only={int(x) for x in sys.argv[2].split(",")} if len(sys.argv) > 2 else None)
