# Decisions I made (and why)

Claude Code wrote the code; these are the calls that shaped what it does.

**Quality bar**
- Had Claude produce the comic first as a **gold standard**, then judged the local models against it.
- Chose the image model from a side-by-side bake-off (FLUX.2 6/6) and consolidated local text + vision on one model
  after an 8-model benchmark.
- Asked whether the LoRA was worth it; it only helped the weaker model → turned off.

**Errors only someone who was there would catch**
- Beard drawn grey instead of black, wrong skin tone, glasses on people who don't wear them, a saree instead of the
  salwar kameez actually worn, henna on the wrong hand, captions covering faces → each became a written rule or check.
- A false train alert for a line we weren't using → specified the exact lines per day and required a suppression log
  and a replay to prove the fix.
- "How are the photos chosen?" → exposed the sampling bug that dropped Mt. Fuji.

**Fix the system, not the output**
- "Look at the extra information I had to give — auto-fix these errors": led to local photo distillation, face tags as
  ground truth and Claude panel QA with redraws, instead of me correcting each comic.
- "Can we use embeddings?" → variety in photo picks, likeness scoring, callbacks to earlier trip days.

**Audience over technology**
- Judged the comic "technologically amazing, but its punch with the audience is not great" → made the daily product a
  reel of real moments (our clips with their sound, photos that move).
- Asked for wild variants (physics, arcade, constellation, teamLab), then a subtle Material option; chose ukiyo-e ink
  with the "today's route looks like…" ending, and cut what didn't earn its place (watermarks, clutter, the comic).

**Signal over noise**
- Health alerts were firing on momentary spikes → persistence + digest, keeping real alerts.
- Train alerts limited to lines we ride; everything else logged, not pushed.

**Privacy and restraint**
- Did not back up all WhatsApp media — only photos my partner chooses to share.
- Photos, locations and most AI stay on our hardware; no faces in anything public.
- Turned GPS off on the bullet train to save battery, then had the gap rebuilt from track geometry instead of tracking
  constantly.

**Operations**
- Draw at 03:00 after the phone syncs overnight; deliver at 07:00–07:15 so nothing wakes anyone.
- Kept extra models installed for future tests rather than deleting them; kept the machine's other services untouched
  while building trip tooling ("don't change anything else on the machine").

**Fantasy Copilot**
- Read-only: it recommends, I make every move. No login token, so it cannot act on my account.
- Built it to grade itself: my lineup vs. its rule vs. hindsight each week, so "is the AI helping?" has a number.
- When Sleeper and ESPN disagree on an injury, it asks me to verify instead of picking a winner, and logs which source
  turned out right.

**Delegating code to local models**
- Wanted hybrid: Claude for the hard calls, the local model for simple edits. Measured it before adopting it; the
  first design cost more Claude than doing the work directly, so the default became Qwen first → Haiku diff review
  → escalate to Claude.
- Every result counts only after reading the diff, because tests and AI review both missed invented data.

**GPU scheduling**
- Asked for priorities so the nightly reel always wins the GPU; chose a small lease manager over a cluster scheduler.
- Graceful preemption (signal + grace) rather than instant kills, and fail-open for the nightly: a scheduler bug must
  never cost the day's reel.
