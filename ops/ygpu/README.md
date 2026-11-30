# ygpu — GPU lease manager

One RTX 3090, many jobs (nightly FLUX/Wan/MusicGen reel, local coding agent, benchmarks, ad-hoc models). Two GPU
jobs at once means an out-of-memory crash, and the nightly reel is the one that must not lose.

- **Priorities** in one file (`priorities.yml`): nightly reel 100 → LoRA 50 → `ydelegate` 30 → benchmark 20 → ad-hoc 10.
- `ygpu run JOB [--wait S | --no-wait] -- CMD`: free GPU → lease; lower-priority holder → it gets SIGTERM, a
  grace period, then SIGKILL; equal/higher holder → wait in a priority queue or give up (exit 75).
- On grant, idle ollama models are unloaded and ygpu **waits until the VRAM is actually free** (ollama frees it
  asynchronously).
- Nested calls inside a lease pass through, so a job's own subprocesses don't deadlock.
- **Fail-open for critical jobs:** a ygpu error never stops a job at priority ≥ 90. A broken config falls back to the
  last good copy, then to a built-in table that still gives the nightly 100.
- Every decision (grant, wait, preempt, stop, kill, release, config error, VRAM warning with the GPU processes) goes
  to an event log: `ygpu log`, `ygpu status`.

Tested: grant/release · high preempts low · low refused while high runs · queue order by priority · child ignoring
SIGTERM killed after grace · nested pass-through · broken config (last-good copy and built-in fallback) · real VRAM
release from ollama · end-to-end rehearsal where a systemd "nightly" preempted a running `ydelegate`, and a second
`ydelegate` queued and finished after it.

Limit: it only governs jobs that go through it. Anything calling ollama directly isn't gated; the VRAM warning lists
the processes so bypasses are visible.
