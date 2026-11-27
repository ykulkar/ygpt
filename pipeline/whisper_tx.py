"""Transcribe a video's speech with Whisper large-v3 on the GPU (all local). Prints JSON.
Usage: whisper_tx.py <video_path> [name1,name2,...]
Non-English speech is translated to English; misheard known names are corrected."""
import difflib, json, re, subprocess, sys
import imageio_ffmpeg

src = sys.argv[1]
names = [n for n in (sys.argv[2].split(",") if len(sys.argv) > 2 else []) if n]
wav = src + ".wav"
subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000", wav],
               check=True)
from faster_whisper import WhisperModel  # noqa: E402

m = WhisperModel("large-v3", device="cuda", compute_type="float16")
segs, info = m.transcribe(wav, vad_filter=True, beam_size=5)
segs = list(segs)
task = "transcribe"
if info.language != "en" and info.language_probability > 0.5:
    segs, info2 = m.transcribe(wav, vad_filter=True, beam_size=5, task="translate", language=info.language)
    segs = list(segs)
    task = "translate"
# keep confident speech only (music / crowd noise produces low-probability gibberish)
lines = [s.text.strip() for s in segs if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0 and len(s.text.strip()) > 2]


def fix_names(t):
    def repl(mo):
        w = mo.group(0)
        hit = difflib.get_close_matches(w, names, n=1, cutoff=0.72)
        return hit[0] if hit else w
    return re.sub(r"\b[A-Z][a-z]{2,}\b", repl, t)


text = " ".join(fix_names(l) for l in lines)
print(json.dumps({"lang": info.language, "task": task, "speech": len(text) >= 60, "text": text[:2500]}, ensure_ascii=False))
