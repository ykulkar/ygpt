#!/usr/bin/env python3
"""Coding-agent benchmark: local model vs hybrid (Claude plans+reviews, local implements) vs Claude alone.
Agents see only the task text; hidden tests are copied in after the agent finishes."""
import json, os, re, shutil, subprocess, sys, time
from pathlib import Path
B = Path(__file__).parent; TASKS = B/"tasks"; RUNS = B/"runs"; RUNS.mkdir(exist_ok=True)
VENV = B/".venv/bin"
LOCAL = {"qwen36": "ollama_chat/hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-IQ4_NL",
         "qwen38": "ollama_chat/hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q5_K_M"}
ENV = dict(os.environ, OLLAMA_API_BASE="http://127.0.0.1:11434", PATH=f"{VENV}:{os.environ['PATH']}")

def sh(cmd, cwd, timeout=1200, inp=None):
    t = time.time()
    try:
        p = subprocess.run(cmd, cwd=cwd, env=ENV, capture_output=True, text=True, timeout=timeout, input=inp)
        out, rc = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
    return out, rc, round(time.time() - t, 1)

def setup(task, cond, rep):
    d = RUNS/cond/task/f"r{rep}"
    if d.exists(): shutil.rmtree(d)
    shutil.copytree(B/"fixtures"/(TASKS/task/"fixture").read_text().strip(), d)
    for c in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "-c", "user.name=b", "-c", "user.email=b@b", "commit", "-qm", "base"]):
        subprocess.run(c, cwd=d, check=True)
    return d

def aider(d, model, msg, log):
    files = ["copilot.py"] + (["espn.py"] if (d/"espn.py").exists() else [])
    out, rc, s = sh(["aider", "--model", LOCAL[model], "--model-settings-file", str(B/"model-settings.yml"),
                     "--yes-always", "--no-auto-commits", "--no-show-model-warnings", "--no-check-update", "--no-analytics",
                     "--no-gitignore", "--no-stream", "--no-pretty", "--message", msg, *files], d, 1500)
    log.append({"stage": "aider", "model": model, "rc": rc, "sec": s,
                "tokens": [list(map(lambda x: x, m)) for m in re.findall(r"Tokens: ([\d.]+k?) sent, ([\d.]+k?) received", out)],
                "edit_fail": out.count("SearchReplaceNoExactMatch") + out.count("Failed to apply edit"), "tail": out[-1500:]})
    return out

def claude(d, prompt, tools, log, stage, model=None):
    out, rc, s = sh(["claude", "-p", "--output-format", "json", "--no-session-persistence",
                     "--allowedTools", tools, "--permission-mode", "acceptEdits"] + (["--model", model] if model else []), d, 1500, inp=prompt)
    try: j = json.loads(out[out.index("{"):])
    except Exception: j = {"result": "", "raw": out[-800:]}
    u = j.get("usage", {})
    log.append({"stage": stage, "rc": rc, "sec": s, "cost_usd": j.get("total_cost_usd"), "models": list((j.get("modelUsage") or {}).keys()),
                "in": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
                "out": u.get("output_tokens", 0), "is_error": j.get("is_error"), "result": (j.get("result") or "")[:3000]})
    if j.get("is_error") or rc != 0:
        raise RuntimeError(f"claude {stage} failed (not recorded): {(j.get('result') or j.get('raw',''))[:200]}")
    return j.get("result") or ""

PLAN = ("You are the tech lead. A smaller local model (via the Aider coding tool) will implement the task below in this repo; "
        "it cannot run code. Read the relevant code, then write an implementation plan for it: which functions to change or add, "
        "exact signatures, the edge cases the spec implies, and pitfalls in the existing code. Prose and signatures only — "
        "no full implementations. Max 250 words.\n\nTASK:\n")
REVIEW = ("You are reviewing a change made by a junior coder for the task below. Read the diff (and the code if needed). "
          "If it fully and correctly implements the task, reply with exactly LGTM. Otherwise list the concrete problems and "
          "what to change, max 150 words, no full implementations.\n\nTASK:\n{task}\n\nDIFF:\n{diff}")

def full_diff(d):
    out = subprocess.run(["git", "diff"], cwd=d, capture_output=True, text=True).stdout
    for f in subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=d, capture_output=True, text=True).stdout.split():
        if f.endswith(".py"): out += f"\n+++ new file {f}\n" + (d/f).read_text()
    return out

def run(task, cond, rep):
    spec = (TASKS/task/"task.md").read_text(); d = setup(task, cond, rep); log = []; t0 = time.time()
    if cond in LOCAL:
        aider(d, cond, spec, log)
    elif cond.startswith("hybrid"):
        m = cond.split("-")[1]
        plan = claude(d, PLAN + spec, "Read Glob Grep", log, "plan")
        aider(d, m, spec + "\n\nImplementation plan from your tech lead:\n" + plan, log)
        diff = subprocess.run(["git", "diff"], cwd=d, capture_output=True, text=True).stdout + \
               "".join(f"\n+++ new file {f}\n" + (d/f).read_text() for f in subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=d, capture_output=True, text=True).stdout.split() if f.endswith(".py"))
        rv = claude(d, REVIEW.format(task=spec, diff=diff[:60000]), "Read Glob Grep", log, "review")
        if rv.strip().upper().rstrip(".") != "LGTM":
            aider(d, m, "Your code reviewer asked for these fixes to the task you just did:\n" + rv + "\n\nOriginal task:\n" + spec, log)
    elif cond.startswith("cascade"):
        m = cond.split("-")[1]; rm = "haiku" if cond.startswith("cascadeh") else None
        aider(d, m, spec, log)
        for rnd in (1, 2):
            rv = claude(d, REVIEW.format(task=spec, diff=full_diff(d)[:60000]), "", log, "review", rm)
            if rv.strip().upper().rstrip(".") == "LGTM": break
            if rnd == 1:
                aider(d, m, "Your code reviewer asked for these fixes to the task you just did:\n" + rv + "\n\nOriginal task:\n" + spec, log)
            else:
                claude(d, "A junior's attempt at the task below is already applied in this repo but a reviewer found problems:\n" + rv
                       + "\n\nFinish the task correctly with minimal edits.\n\nTASK:\n" + spec, "Read Edit Write Glob Grep", log, "solve")
    elif cond == "claude":
        claude(d, spec, "Read Edit Write Glob Grep", log, "solve")
    wall = round(time.time() - t0, 1)
    diff = subprocess.run(["git", "diff", "--stat"], cwd=d, capture_output=True, text=True).stdout.strip().splitlines()
    shutil.copy(TASKS/task/"test_hidden.py", d); shutil.copy(B/"test_generic.py", d)
    out, rc, _ = sh([str(VENV/"python"), "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_hidden.py", "test_generic.py"], d, 300)
    m = re.search(r"(?:(\d+) failed)?,? ?(?:(\d+) passed)?(?:, (\d+) error)?", out.strip().splitlines()[-1] if out.strip() else "")
    last = out.strip().splitlines()[-1] if out.strip() else ""
    passed = int((re.search(r"(\d+) passed", last) or [0, 0])[1]); failed = int((re.search(r"(\d+) failed", last) or [0, 0])[1])
    errors = int((re.search(r"(\d+) errors?", last) or [0, 0])[1])
    res = {"task": task, "tier": (TASKS/task/"tier").read_text().strip(), "cond": cond, "rep": rep, "wall": wall,
           "passed": passed, "failed": failed, "errors": errors, "all_pass": failed == 0 and errors == 0 and passed > 0,
           "pytest_tail": out[-2500:], "diffstat": diff[-1:] , "log": log}
    (d/"result.json").write_text(json.dumps(res, indent=1))
    print(f"{cond:14} {task:16} r{rep} {'PASS' if res['all_pass'] else 'fail'} {passed}/{passed+failed+errors} {wall}s", flush=True)
    return res

if __name__ == "__main__":
    cond, reps = sys.argv[1], int(sys.argv[2]); only = sys.argv[3:] or sorted(p.name for p in TASKS.iterdir())
    for r in range(1, reps + 1):
        for t in only:
            if (RUNS/cond/t/f"r{r}"/"result.json").exists(): continue
            try: run(t, cond, r)
            except Exception as e: print("ERR", cond, t, r, e, flush=True)
