# Incidents (short postmortems)

### 0. Nightly job OOM-killed twice, and the failure alert never fired (trip day 7)
- **Impact:** no comic or reel at 07:00, and no "job failed" alert.
- **Root causes (three):** (a) the audio guide's TTS model sat in GPU memory all night → FLUX.2 ran out of VRAM;
  (b) every model stayed resident in one long process until 32 GB of RAM ran out; (c) the living-photo model alone
  peaked at 21.6 GB of RAM. Separately, an apostrophe in the alert's systemd `ExecStart` made that unit invalid.
- **Fix:** TTS forced to CPU; heavy steps (living photos, music, reel) run as separate processes; living photos made
  two-stage (text encoder → embeddings → free it → video model loaded straight onto the GPU): **peak RAM 21.6 → 11 GB**,
  and 116 s instead of ~190 s per clip; alert moved into a script.
- **Lesson:** a failure alert is a component too — it needs a test, not just a config line.

### 1. Morning reel failed at 03:50, delivered on time anyway (trip day 5)
- **Impact:** "⚠️ Today's reel failed" alert; delivery deadline 07:15.
- **Root causes (two, independent):** (a) the headless browser couldn't click Dawarich's Render button (a studio panel
  made it look covered); (b) on retry, the ink style's random splash generator produced a negative radius and crashed.
- **Fix:** JavaScript click + export-level retry; radius clamped; fuzz-tested 3,000 random splashes.
- **Outcome:** reel rebuilt and scheduled for 07:15 before the deadline.
- **Lesson:** retries only help if each attempt can fail differently — the second failure was a different bug.

### 2. False train-disruption alert (trip day 4)
- **Impact:** "Delays: kinokuni" pushed at 07:43 for a line in Wakayama we were nowhere near.
- **Root cause:** filtering by *operator* (JR West) on Kansai days; JR West's feed reports every line in the region.
- **Fix:** per-day allowed *lines* built from the itinerary, hotel and current city, plus date-specific lines; exact
  matching on the feed's line keys; suppressed alerts logged with the allowed list.
- **Verification:** 18-case test table (true alerts still fire: Nara line, our Nozomi, Kobe line on Osaka days…) and a
  dry-run replay of the original alert → suppressed. A matching bug (anchored patterns applied to concatenated fields)
  was caught by the test table before deploy.
- **Follow-up found:** several lines on our list have no live feed (Tokyo needs an ODPT key) — documented, not hidden.

### 3. Best photo of the day silently dropped (trip day 5)
- **Detection:** I asked "how are the photos chosen?" — the explanation exposed it.
- **Root cause:** scoring a 40-of-84 sample; the Mt. Fuji sunset wasn't sampled. A second issue: the variety rule
  treated it as similar to a skyline shot taken minutes earlier.
- **Fix:** score every photo; must-keep boost for Fuji / Shinkansen / both of us; 8 picks instead of 6.

### 4. Vision model described the wrong photo (trip day 1)
- **Symptom:** a passport photo was described as "a group of friends".
- **Root cause:** reference photos (for naming people) were sent alongside the target; the model described a reference.
- **Fix:** describe the target alone first, then a separate naming step with the target explicitly labelled; Immich face
  tags override model names. Cache rebuilt; the bad cache kept for comparison.

### 5. Nightly job killed by its own timeout (trip day 2)
- **Root cause:** a 30-minute service timeout; FLUX.2 drawing plus QA redraws can take over an hour.
- **Fix:** 4-hour timeout, `OnFailure` alert unit, one automatic retry per stage.

### 6. Notification crash on emoji (trip day 1)
- **Root cause:** emoji in HTTP header titles (latin-1 only).
- **Fix:** send titles as URL parameters everywhere (`ntfy_put`).

### 7. Alert noise (trip day 3)
- **Symptom:** ~70 phone pushes in 3 days ("Memory 0%", "GPU 86 °C"), each with a matching "OK".
- **Analysis:** 20 of 26 hot spells lasted ≤ 4 min; memory dips were model loads during planned jobs.
- **Fix:** persistence (3 checks), hysteresis, busy-mode limits, recovery only after a real alert, 08:00 digest.
- **Side finding:** the desk RGB lights were stuck red because a hidden bookkeeping file lived in the alert folder.
