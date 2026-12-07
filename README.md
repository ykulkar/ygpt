# yGPT — a home data & AI platform, directed by me, built with Claude Code

yGPT is one desktop at home (Pop!_OS · Ryzen 9 5900X · RTX 3090 24 GB · 32 GB RAM) that runs a set of personal data pipelines,
self-hosted services and local AI models. I designed what it should do, set the quality bar, judged every output and
made the calls; **Claude Code** wrote and operated the code — often directed from my phone while I was travelling in
Japan (a two-week trip in 2026), which is when most of this was built and run for real.

> This repository is a sanitized, code-only copy. No photos, location history, databases, faces, résumés, keys or
> hostnames are included; personal names are replaced. It is published to show the system and the decisions behind it,
> not as a turnkey product.

---

## What it does

### 🗾 Trip Copilot — a live travel assistant ([`trip-copilot/`](trip-copilot/))
Reads our itinerary (a Google Sheet I built with Claude — layout and sample rows in
[`itinerary-template.csv`](trip-copilot/itinerary-template.csv)), my live GPS (self-hosted Dawarich) and official operator
status feeds, and pushes alerts to our phones through a self-hosted ntfy server.
- Rain warnings with indoor options nearby · last-train warnings · "closing soon" nudges · checkout & souvenir reminders
- "Look out the window for Mt. Fuji" on Shinkansen days, gated on forecast cloud cover
- Official JMA earthquake / tsunami / weather warnings
- **Train-disruption alerts only for lines we actually ride that day** (built per day from the itinerary, hotel and
  current city); everything else is logged as `disruption_suppressed`. Dry-run replay: `copilot.py trains YYYY-MM-DD`
- **Queue escape:** at mealtimes, if we've stood beside a restaurant for 25+ minutes, it suggests nearby places with
  the same food and walking times (see the replay evaluation in [docs/evals.md](docs/evals.md))
- Quiet hours, a daily cap, snooze/done buttons and an event log for every decision

### 🎬 Two reels of yesterday, every morning: a full one and a ~40 s Instagram cut — the main deliverable ([`pipeline/reel.py`](pipeline/reel.py), [`styles.py`](pipeline/styles.py))
Built at 03:00 JST, delivered 07:15 JST.
- **Opens from space** ([`earthzoom.py`](pipeline/earthzoom.py)): a 3D globe (MapLibre in a headless browser,
  Sentinel-2 cloudless imagery, real terrain) turns to the country, lingers there with its name, then dives into the
  day's city with a "📍" marker — so you always know where on Earth you are
- **Narrated** ([`narration.py`](pipeline/narration.py)): Claude writes short lines tied to the day's moments (facts
  only from the day's data), a local voice (Kokoro) reads them; each line becomes an on-screen caption in the band
  Instagram doesn't cover, and the music and clip sound ease down under the voice
- Exports the day's GPS route animation by driving Dawarich's in-browser Video Studio with a headless Chrome
- Reads the animation's on-screen clock (glyph templates) so every moment appears at the right minute
- Polaroids of every dish and the day's best photos pop in with motion, pinned to the map with real landmark names
  (OpenStreetMap candidates → Claude picks the name a traveller would use)
- **Real clips:** the liveliest 3 s of each video (scored on sound + motion, screened by CLIP), played with their own
  audio while the music eases down
- **Living photos:** the phone's own motion clips, or Wan 2.2 image-to-video on the GPU (only for photos with no faces)
- Original soundtrack composed locally with MusicGen
- **Museum labels** on photos from notable places (Japanese name, founding year, designations, a sourced fact), a red
  **shrine stamp** pressed onto the map at each place, and an ending **stamp-book page**: today's stamps, the oldest
  place visited, and a **word of the day** that never repeats ([`placefacts.py`](pipeline/placefacts.py))
- A new soundtrack composed for every day (instrument palette rotates; mood from the city, weather and title)
- Ends with Claude naming what the day's route looks like — *"today's route looks like a paper airplane"*
- **The trip film** ([`film.py`](pipeline/film.py)): once a trip is over, hand-picked moments become one three-minute
  story. The camera lands once per chapter and each line is spoken on the way there. Flights follow the van Wijk & Nuij
  zoom-and-pan path, so the picture moves at one calm speed whether the next stop is a street or a city away
  ([`routemap.py`](pipeline/routemap.py)). It closes on a page where the whole route draws itself in ink while the
  kilometres count up. The story file stays private; [an invented one](pipeline/film_story.example.py) shows the format
- Six visual styles: ukiyo-e ink (daily), teamLab neon, physics bubble chamber (live speed, ½mv², and your relativistic
  time dilation in picoseconds), 8-bit arcade, constellation, Material

### 🎧 Audio guide, on the fly ([`pipeline/guide.py`](pipeline/guide.py), [`sources.py`](pipeline/sources.py))
When my location shows we've reached somewhere notable, a 1–2 minute spoken guide arrives on the phone to play in
earbuds; a "Guide me here" button asks for one anywhere. Place choice in tiers: the main sight within 250 m (Sensō-ji,
not a side hall) → the most famous sight within 700 m → the district → the town ("welcome to Hakone").
**Layered sources, not just Wikipedia:** Wikidata for hard facts (founding year, National Treasure / UNESCO status,
official site), UNESCO's World Heritage text, the place's own website, then English and Japanese Wikipedia.
Framing rules: legends told as legends, contested history kept brief and neutral, no promotional superlatives, sources
credited. Claude writes it; Kokoro TTS speaks it, locally.

### 📖 A comic of every day ([`pipeline/comic.py`](pipeline/comic.py), [`distill.py`](pipeline/distill.py))
- A local vision model distills each photo and video frame into structured notes (setting, people via Immich face tags,
  outfits, food, text); Whisper transcribes real quotes from videos
- Claude writes the story; FLUX.2 (32B, 4-bit) draws anime panels with real weather per panel
- **Claude checks every panel against a structured brief** (who's in it, outfits, glasses, faces, text) and triggers
  redraws; a likeness score breaks ties

### 📸 Photos, food & places ([`highlights.py`](pipeline/highlights.py), [`restaurant_memory.py`](pipeline/restaurant_memory.py), [`foodmap/`](foodmap/))
- Every photo of the day is scored 1–10 by a local vision model; 8 are picked for **quality × variety** using CLIP
  embeddings, with must-keep subjects (Mt. Fuji, the Shinkansen, the two of us) → Immich album, scrapbook page, trip map
- Every food photo is recognised locally and pinned to a private **Food Map** (dish, restaurant, neighbourhood)

### 🏠 Self-hosted services ([`services/`](services/), [`home-page/`](home-page/))
Immich (photo backup + face recognition) · Dawarich (location history) · Food Map · Jellyfin (media) ·
Home Assistant + Matter · AdGuard Home (network-wide ad/tracker blocking) · ntfy · a home page tying them together —
all reachable only over Tailscale. Compose files for each are in [`services/`](services/); their live configs (device
names, client lists, password hashes) are not included.

### 🤖 Scheduled AI helpers ([`helpers/`](helpers/))
- **Research digest** — new papers and lab posts, ranked and explained against a profile
- **Deal brief** — daily electronics deals by category, filtered and summarised by a local model
- **Price watch** — price-drop alerts on specific things I want ([`helpers/price-watch/`](helpers/price-watch/))
- **Fantasy Copilot** — Sleeper fantasy football alerts, injuries cross-checked against ESPN, and a weekly grade of its advice vs. my own calls ([`helpers/fantasy-copilot/`](helpers/fantasy-copilot/))

### 🔬 Benchmarks ([`bench/`](bench/))
- Local LLMs compared on quality, refusals and speed ([`bench/model-compare/`](bench/model-compare/), [`bench/llm/`](bench/llm/))
- Image-model bake-off for the comic; a likeness LoRA experiment ([`bench/lora/`](bench/lora/))

### 🛠️ Operations ([`ops/`](ops/))
- Health monitor: alerts only on problems that **persist**, with hysteresis and a "busy on purpose" mode; 08:00 digest;
  desk RGB lights mirror health
- systemd timers for every job, failure alerts, retries; GPU power-capped at 250 W; unauthenticated local services
  firewalled off every interface
- RGB lights driven by OpenRGB (udev rule in [`ops/udev/`](ops/udev/)), plus a "party" light mode
- Claude Code Remote Control runs as a service, so I can direct Claude on yGPT from my phone

---

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    I[Immich<br/>photos + videos + face tags]
    D[Dawarich<br/>GPS points]
    S[Google Sheet<br/>itinerary]
    R[Rail / JMA feeds]
    F[Food Map]
  end
  subgraph "Nightly 03:00 JST (systemd)"
    RM[restaurant_memory<br/>food → Food Map] --> DI[distill<br/>local vision notes]
    DI --> CO[comic<br/>Claude story · FLUX.2 · Claude QA]
    DI --> HL[highlights<br/>score · embed · pick 8]
    HL --> LV[living<br/>Wan 2.2 motion]
    LV --> RE[reel<br/>route export · clips · music]
  end
  subgraph "Live (every minute)"
    CP[Trip Copilot]
  end
  I --> RM & DI & HL & RE
  D --> CO & RE & CP
  S --> CP & CO
  R --> CP
  F --> RE
  CO & HL & RE & CP --> N[ntfy → phones]
```

**Delivery SLAs:** comic 07:00 · photos 07:05 · food 07:10 · reel 07:15 JST. Each stage retries once and sends a
failure alert; a failure in one stage doesn't block the next.

### Self-checking and recovery — what is automatic and what isn't
Automatic: every nightly stage retries once (the browser export retries too); Claude → Qwen fallback for the story and
FLUX.2 → Z-Image fallback for drawing; Claude checks each comic panel and triggers redraws; accidental-looking clips are
screened out; if something still fails, a phone alert goes out and the other stages carry on.
Not automatic: root causes. When the 03:50 reel failed, or the Mt. Fuji photo went missing, the system alerted (or I
noticed), and then Claude diagnosed and fixed it with me. See [docs/incidents.md](docs/incidents.md).

More detail: [docs/data-quality.md](docs/data-quality.md) · [docs/incidents.md](docs/incidents.md) ·
[docs/evals.md](docs/evals.md) · [docs/decisions.md](docs/decisions.md)

---

## How it was built

I worked as the product owner, data owner and reviewer; Claude Code was the engineer. Typical loop: I describe an
outcome ("the alerts are too noisy", "why is Mt. Fuji missing?"), Claude investigates with real data, proposes options,
I choose, Claude implements and verifies, I judge the result on my phone. The interesting parts are the judgment calls —
see [docs/decisions.md](docs/decisions.md).

## Repository map

| Path | What |
|---|---|
| `pipeline/` | Nightly comic, highlights, living photos and reel; shared distill/embed helpers |
| `trip-copilot/` | Live alert service (Docker) + ntfy config |
| `foodmap/` | Food Map web app (FastAPI + Leaflet PWA) |
| `home-page/` | Home page for all services |
| `bench/coding-agents/` | Local models vs Claude on 12 coding tasks from this repo |
| `ops/ygpu/` | GPU lease manager: priorities, preemption, event log |
| `helpers/` | Research digest, deal brief, price watch, fantasy copilot |
| `bench/` | LLM benchmarks, image-model bake-off, the LoRA experiment |
| `services/` | Compose files for Immich, Dawarich, Home Assistant, Matter, AdGuard, Jellyfin |
| `ops/` | Health monitor, digest, RGB lights, systemd units, udev rule |
| `docs/` | Data quality, incidents, evaluations, decisions |

Configs are `*.example.*`; real ones (keys, topics, hostnames) are git-ignored.
