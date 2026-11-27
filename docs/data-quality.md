# Data quality & contracts

## Sources
| Source | What we use | Trusted fields | Known problems → handling |
|---|---|---|---|
| **Immich** (phone backup) | photos, videos, motion clips, EXIF time/GPS, face tags | `dateTimeOriginal`, GPS, **face tags are authoritative over model guesses** | Forwarded WhatsApp images carry the forward time, not the capture time → `time_trusted=false`, excluded from timelines and outfit inference |
| **Dawarich** (GPS) | points (time, lat/lon, accuracy) | points with accuracy ≤ 100 m | GPS jumps (> 50 km between points ignored for distance); gaps when tracking is off → **tagged backfill** |
| **Google Sheet** (itinerary) | dates, times, places, hotels, notes | the sheet is the plan of record | Cached in the copilot's store; sheet errors are logged and the last good copy is used |
| **Operator feeds** (JR West, JR Central, Kintetsu, Hakone, JMA) | line status, warnings | per-line status + key | Feeds report every line in a region → filtered to the lines we use that day |
| **Food Map** | dishes with time, place, restaurant | dish time & location | AI-named restaurants can be wrong → shown as-is, fixable in the app |

## Checks and what they caught

**Completeness.** The highlight picker scored a 40-photo *sample* of each day. Day 2 had 84 photos; the sample silently
excluded the best one (Mt. Fuji at sunset). Now every photo of the day is scored (cap 120); cached scores keep it at
~34 s. Lesson: a sampled input can look fine downstream while dropping the records that matter most.

**Reconciliation.** Day 4's total distance read **158.8 km** for a Tokyo → Kyoto day. Expected ≈ 514 km by rail. Cause:
location tracking was off on the Shinkansen (battery), leaving an 86-minute, 260 km gap that drew as a straight line.
Fix: route along the real Tokaido Shinkansen track from OpenStreetMap, time it with GPS from photos taken on the train
(two anchors), insert 171 points every 30 s. Speeds between anchors came out at 229–252 km/h (plausible for a Nozomi
with a Nagoya stop). Total after backfill: **493.7 km**. Every inserted row carries device `ygpt-fill-shinkansen` and
the returned IDs are saved, so the backfill can be rolled back exactly.

**Source of truth for time.** Matching photos to the route animation by distance put 13:05 ramen at the 15:16 mark: the
animation's distance counter doesn't match our own distance calculation. Switched to reading the animation's on-screen
clock (template-matched glyphs). For map styles where roads cross the digits, the clock and marker are read from a
second, plain export of the same day — Dawarich renders the same frames for the same data, verified frame-by-frame.

**De-duplication.** Photo bursts (same minute) count once; the same dish shot twice within 90 s is one moment;
near-identical photos (CLIP cosine > 0.93) are never both picked; alerts are keyed so each fires once.

**Freshness / SLAs.** Draw at 03:00 JST after the phone has synced overnight; deliver 07:00–07:15. Each stage retries
once and sends a failure alert; the reel stage is independent of the comic stage.

**Audit trail.** Every alert decision is logged (`sent`, `held_quiet_hours`, `suppressed` with reason,
`disruption_suppressed` with the allowed-line list). Dry-run tools replay a day without sending anything.
