# Can my local GPU models do my coding tasks? (coding-agent benchmark)

12 real tasks taken from this repo's code (fantasy copilot + trip copilot): 4 easy, 5 medium, 3 hard (a module
refactor, a bug given only as a symptom with mocked network calls, a new city in the train-line filter).
Agents see only the task text, like a ticket. **Hidden tests** are copied in afterwards, plus a generic check that
every call site still matches its function signature. Nobody can run code during the task.

Setups:
- **qwen36 / qwen38** — local Qwen 3.6 35B-A3B or Qwen 3.8 27B on the RTX 3090, through Aider
- **hybrid** — Claude writes a ≤250-word plan (no code), Qwen 3.6 implements, Claude reviews the diff, one fix round
- **cascade** — Qwen 3.6 first; Claude reviews **only the diff**; one Qwen fix round; escalate to Claude if still wrong
- **cascade-h** — same, but the reviewer is **Claude Haiku**; escalations still go to the default Claude model
- **claude** — Claude Code alone

Manual review: h3 checked in every run, other tasks sampled (see review-notes.md), so "accepted" is an upper bound.
Small sample (1–3 runs per task per setup): treat differences of one task as noise.

`runner.py <setup> <reps>` runs it; `report.py` re-grades everything with the final tests.

## Results

| Setup | Accepted (tests + manual review) | Tests only | Median time | Claude use per task (API-equivalent) |
|---|---|---|---|---|
| Qwen 3.6 alone | **64%** (23/36) | 72% | 10 s | none |
| Qwen 3.8 alone | **92%** (22/24) | 92% | 34 s | none |
| Hybrid | 92% (11/12) | 100% | 52 s | $0.34 (**+25%**) |
| Cascade, Claude reviewer | 100% (12/12) | 100% | 52 s | $0.30 (**+11%**) |
| **Cascade, Haiku reviewer** | 92% (11/12) | 100% | 61 s | **$0.13 (−52%)** |
| Claude alone | 100% (12/12) | 100% | 30 s | $0.27 |

## What I learned
- **Local models fail on edge cases, not size.** Qwen 3.6 passed 89% of "hard" tasks but 50% of "easy" ones:
  "13pm" → "25:00", a 16-point compass when 8 were asked for, a Monday season start. My difficulty labels measured
  the wrong thing.
- **"Move" refactors: local models copy and don't delete** (3 of 5 local runs left two copies of the code).
- **Tests and AI review both missed invented data.** Qwen 3.6 added a made-up date to a config dict in every h3 run;
  tests passed, and both the Claude and the Haiku review approved it in their runs. Only reading the diff caught it.
- **Hybrid did not save Claude on small tasks — it cost more.** Each Claude Code call carries ≈19k tokens of fixed
  overhead (≈$0.08 on the default model), so plan + review costs more than just doing a small task. What saves is a
  cheap reviewer: Haiku has the same overhead for ≈$0.002, so the Haiku cascade cut Claude use by half.
- **Qwen 3.8 is the better local coder** (92% vs 64% accepted) but 3× slower; Qwen 3.6 is faster but makes repeatable
  edge-case mistakes.
- Prices are API-equivalent from Claude Code's own usage report; on a subscription they show up as usage-limit
  headroom. The benchmark hit the 5-hour limit once (24 hybrid runs discarded and re-run, see the judgement log).

## Human-judgement log
[`judgement-log.md`](judgement-log.md): 7 corrections to the harness and tests made during the run (a thinking-mode
bug that swallowed local edits, three wrong or weak tests, a missed call-site check, a usage-limit invalidation), each
with what was re-graded. [`review-notes.md`](review-notes.md): what manual review found that tests didn't.

## Day-to-day: `ydelegate`
The winning setup as a command: `ydelegate "task" file.py …` inside a git repo. Qwen 3.8 (more careful; `YD_MODEL=qwen36` for faster) writes the change, Haiku reviews
only the diff (and is told to reject invented data), one local fix round, then escalation to Claude if Haiku still
objects. Nothing is committed — the last step is always me reading `git diff`.
