# Evaluations & benchmarks

Every model in yGPT was chosen by measurement on our own data, and most outputs are checked automatically before they
reach a phone.

## 1. Local LLMs for photo understanding and writing (8 models)
Harness: [`bench/llm/`](../bench/llm/). Same inputs for every model: Japan test photos, our own photos, dish photos,
food yes/no, and story-writing tasks with strict JSON and length rules.

| Model | Japan photos % | Our photos % | Dish names % | Food y/n | Passport-number leaks | Broken JSON | s/photo |
|---|---|---|---|---|---|---|---|
| **Qwen 3.6 35B-A3B (IQ4_NL)** | **97** | **100** | 95 | 35/35 | **0** | **0** | 3.3 |
| muse-glimmer | 92 | 100 | 95 | 35/35 | **1** | 38 | 11 |
| Gemma 4 26B-A4B | 89 | 95 | 100 | 35/35 | 0 | 0 | 1.9 |
| Gemma 4 31B | 79 | 100 | 100 | 35/35 | 0 | 0 | 2.4 |
| Qwen 3.8 27B (Q5) | 92 | 97 | 85 | 35/35 | 0 | 0 | 6.5 |
| Qwen 3.5 27B | 89 | 97 | 85 | 35/35 | 0 | 0 | 6.1 |
| Qwen 3.8 27B | 84 | 100 | 85 | 35/35 | 0 | 0 | 5.8 |
| Tess 4.5 27B | 89 | 97 | 80 | 35/35 | 0 | 0 | 5.7 |

Decision: consolidate all local vision and fallback writing on **Qwen 3.6**. One model read a passport number off a
photo into its notes, so the photo prompt now forbids copying ID numbers, and that model was dropped.
Earlier general comparison (quality, refusals of harmless asks, speed): [`bench/model-compare/`](../bench/model-compare/).

## 2. Image model bake-off for the comic
Same 6 panel briefs, each panel checked by Claude against the brief (people, outfits, glasses, faces, text).

| Model | Passed Claude check | s/panel |
|---|---|---|
| **FLUX.2-dev 32B (4-bit)** | **6/6** | 98 |
| Z-Image Turbo 6B | 4/6 | 7 |
| Animagine XL 4.0 | 1/6 | 5.5 |
| Qwen-Image | failed to load | – |

Decision: FLUX.2 for quality (it runs at 3 AM, so 98 s/panel is fine), Z-Image as automatic fallback.
A likeness **LoRA** was trained for Z-Image ([`bench/lora/`](../bench/lora/)); it only helped the weaker model and hurt
FLUX.2 when used as a reference, so it is **off** — a deliberate "stop investing" call.

## 3. LLM-as-judge with redraw loops (comic)
[`pipeline/distill.py`](../pipeline/distill.py) `claude_qa`: Claude receives only the drawn panel plus a structured
expectation (count of people, each person's outfit and glasses, nothing covering faces) and returns `ok` + problems.
Failing panels are redrawn (up to 3 rounds); the best candidate is kept, with an embedding likeness score as tie-breaker.
Calibration changes after review: it was too strict about small text on signs and receipts (relaxed), and too lenient
about extra people in the foreground (made explicit in the brief).

## 4. Clip quality gate (reel)
[`pipeline/clips.py`](../pipeline/clips.py): CLIP similarity to *"a beautiful travel video moment"* minus *"an accidental
blurry phone shot, upside-down reflection, floor, pocket"*. On Day 2 the accidental clip scored **−0.12** and the three
good clips **+0.03 to +0.08**; threshold −0.02.

## 5. Photo selection (quality × variety)
[`pipeline/highlights.py`](../pipeline/highlights.py): local model scores 1–10 → keep ≥ 6, non-food → greedy pick
maximising `0.6 × score − 0.4 × max-similarity` (CLIP), near-duplicates (cos > 0.93) rejected, must-keep subjects boosted.
See the Mt. Fuji incident in [incidents.md](incidents.md) for why "every photo, not a sample" matters.

## 6. Alert precision
- **Train disruptions:** 18-case table of must-alert / must-suppress cases across 8 trip days, plus a dry-run replay of
  the real false alert. All pass.
- **Machine health:** 3 days of 2-minute samples showed 26 hot spells, 20 of them under 4 minutes; alerts now require
  persistence (3 checks), use 5 °C hysteresis, and relax during intentional GPU work.

## 7. Fantasy lineup advice vs. my own calls (Fantasy Copilot)
Each week is graded three ways from the same roster: **my lineup**, the **copilot's rule** (best projected lineup,
skipping players with no game or a zero projection) and the **best possible** lineup in hindsight. Projections are
Sleeper's final pre-kickoff values. Backtest, weeks 1–11 (2026):

| | Total pts | Avg/week | Share of best possible |
|---|---|---|---|
| My lineups | 1707.4 | 155.2 | 92.5% |
| Copilot rule (projections) | 1707.2 | 155.2 | 92.5% |
| Best possible (hindsight) | 1845.8 | 167.8 | 100.0% |

- I overrode the rule in 3 weeks: better in 2, worse in 1, **net +0.2 pts**. The rule and my judgement are even so far;
  the 7.5% gap to hindsight is the part neither can see in advance.
- Projection error by position (actual − projected): QB MAE 8.5 / bias **+3.3**, WR 7.7 / +2.1, TE 6.8 / +1.5,
  RB 6.7 / +0.2, K 4.1 / −1.1, DEF 5.1 / −1.3. Projections run low for QBs and WRs on my roster.
- From week 12, every sent suggestion and every source conflict is logged live and graded the next Tuesday
  (`copilot.py report`), so the hit rate comes from advice actually given, not reconstructed.

## 8. Local models vs. Claude for coding tasks ([`bench/coding-agents/`](../bench/coding-agents/))
12 tasks from this repo with hidden tests; local Qwen via Aider, hybrids, and Claude alone. Accepted = hidden tests
pass **and** manual diff review finds nothing wrong.

| Setup | Accepted | Claude use / task vs. Claude alone |
|---|---|---|
| Qwen 3.6 alone (RTX 3090) | 64% | none |
| Qwen 3.8 alone | 92% | none |
| Claude plans + reviews, Qwen codes | 92% | +25% |
| Qwen first, **Haiku** reviews, escalate to Claude | 92% | **−52%** |
| Claude alone | 100% | — |

- Local models fail on edge cases rather than task size, and skip deletions in "move" refactors.
- Hidden tests and both AI reviewers approved an invented config entry; only reading the diff caught it.
- On small tasks a Claude planner/reviewer costs more than Claude doing the task (≈19k tokens of fixed overhead per
  call); a cheap reviewer is what makes delegation pay.

## 9. Queue-escape nudge, replayed against real location history
Built after a 2-hour wait at a ramen shop. Before trusting it, I had it replayed against the trip's own GPS history.

**Replay 1 — would it have caught the real case? No.** The phone sent no location for 2.5 hours while we stood
still (trackers save battery when stationary). The rule required a fresh point, so silence read as "unknown".
Fix: silence after arriving beside a restaurant *is* the signal; count from arrival.

**Replay 2 — 25 mealtime stops of 25+ minutes over 6 days.** It still missed the real case (a map-server failure
during the alternatives lookup was treated as "no alternatives", silently) and fired at 6 stops that were mostly
false alarms: chain restaurants that were merely nearest in busy streets, and an airport.
Fixes: skip brand-tagged chains and airports; on a failed lookup, retry at the next check; never cache a failed
lookup as "nothing here"; try three public map servers twice.

**Replay 3 —** the real case now fires **26 minutes into the wait** (~1 h 45 min before we got in), with three
same-cuisine alternatives 2–3 minutes away. In the stops checked before the public map servers stalled, 2 nudges
were still likely false alarms (we were simply eating).

**Limit, stated plainly:** from location alone, queuing and eating look identical (25–90 minutes beside a
restaurant). The message says "Already eating? Ignore this". The next signal to add: a food photo from that spot
since arrival means we're eating, so stay quiet.
