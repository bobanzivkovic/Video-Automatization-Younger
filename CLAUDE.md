# Video Automation — Instagram Reels Pipeline

## Memory System

**Load at every session start:**

<!-- RECENT MEMORY — inline load -->
<details>
<summary>recent-memory.md (last 48hrs)</summary>

> See: [memory/recent-memory.md](memory/recent-memory.md)

</details>

**Reference by path (load only when needed):**
- Long-term facts & patterns: [memory/long-term-memory.md](memory/long-term-memory.md)
- Active project state: [memory/project-memory.md](memory/project-memory.md)

**To refresh memory:** run `/consolidate-memory` or `python scripts/consolidate_memory.py`
**Scheduled:** nightly at 02:00 (Windows Task Scheduler — `VideoAutomation-MemoryConsolidate`)

---

## Project Overview
Fully automated daily pipeline that generates educational Instagram Reels for women 45+.
Features a transparent 3D female skeleton performing daily activities, with science-backed health content.

## Concept
- **Audience:** Women 45+
- **Style:** Transparent female skeleton, 3D cinematic render, documentary narrator tone
- **Topics:** Hormones, menopause, gut health, sleep, bone density, brain health, nutrition, fitness
- **Format:** Instagram Reels, 9:16 vertical, max 60 seconds, 4–5 scenes per video

---

## Full Pipeline (in order)

| Step | Task | API |
|------|------|-----|
| 1 | Generate unique topic | GPT-5.2 via Kie AI |
| 2 | Generate voiceover script + scene visual concepts | GPT-5.2 via Kie AI |
| 3 | Generate detailed image prompts per scene | GPT-5.2 via Kie AI |
| 4 | Generate images | Nano Banana 2 via Kie AI (async) |
| 5 | Generate video clips from images | Kling 3.0 via Kie AI (async) |
| 6 | Generate voiceover | ElevenLabs via Kie AI (voice: Rachel or Serena) |
| 7 | Select + download background music | GPT-5.2 (song selection) + yt-dlp (download) |
| 8 | Merge video clips | Fal.ai FFmpeg API |
| 9 | Mix voiceover + background music (music at 20%) | Fal.ai |
| 10 | Burn captions into video | Fal.ai |
| 11 | Log everything to Notion | Notion API |
| 12 | Post to Instagram | Instagram Graph API |

---

## Folder Structure
```
video-automation/
├── src/
│   ├── topic_generator.py        # Step 1: Topic generation + Notion dedup
│   ├── script_generator.py       # Step 2: Voiceover script + scene concepts
│   ├── prompt_generator.py       # Step 3: Image prompt generation
│   ├── image_generator.py        # Step 4: Nano Banana 2 image generation
│   ├── video_generator.py        # Step 5: Kling 1.6 video clip generation
│   ├── voiceover_generator.py    # Step 6: ElevenLabs voiceover
│   ├── music_downloader.py       # Step 7: Pixabay music download
│   ├── video_merger.py           # Step 8: Merge clips via Fal.ai
│   ├── audio_mixer.py            # Step 9: Mix audio via Fal.ai
│   ├── caption_burner.py         # Step 10: Burn captions via Fal.ai
│   ├── notion_logger.py          # Step 11: Notion logging
│   ├── instagram_poster.py       # Step 12: Instagram Graph API post
│   └── utils.py                  # Shared utilities (polling, retry, logging)
├── output/
│   ├── images/                   # Generated scene images
│   ├── videos/                   # Generated video clips
│   ├── audio/                    # Voiceover + music files
│   └── final/                    # Final merged + captioned videos
├── logs/                         # Daily run logs
├── main.py                       # Orchestrator — runs full pipeline
├── scheduler.py                  # Runs main.py daily at 9 AM
├── config.py                     # All API keys + constants (loaded from .env)
├── .env                          # API keys (never commit)
├── .env.example                  # Template for .env
├── requirements.txt
└── CLAUDE.md
```

---

## API Keys Required

| Variable | Description |
|----------|-------------|
| `KIE_AI_API_KEY` | Kie AI — GPT-5.2, Nano Banana 2, Kling 1.6, ElevenLabs |
| `FAL_AI_API_KEY` | Fal.ai — FFmpeg merge, audio mix, caption burn |
| `NOTION_API_KEY` | Notion integration token |
| `NOTION_DATABASE_ID` | Notion database for topic tracking + run logs |
| `INSTAGRAM_ACCESS_TOKEN` | Instagram Graph API long-lived token |
| `INSTAGRAM_ACCOUNT_ID` | Instagram Business Account ID |
| ~~`PIXABAY_API_KEY`~~ | ~~Removed — replaced by yt-dlp playlist system~~ |

---

## Image Prompt Rules (CRITICAL)

Every image prompt must include ALL elements in this order:

1. **Shot type** — medium front / wide / close up / three-quarter
2. **Character** — `"female skeleton figure with a fully transparent body, realistic feminine skeleton clearly visible beneath translucent skin, warm yellowish bone color with a soft inner glow, human hair [specific style and color], no facial features, skull fully visible"`
3. **Exact action** with specific body parts mentioned
4. **Every prop** described in detail (material, color, size, position)
5. **Full environment** (room type, furniture, walls, floor, window size, objects on surfaces)
6. **Exact lighting** (source, direction, time of day, color temperature, particles/glow)
7. **Always end with:** `"Cinematic 3D, photorealistic, clean and detailed render"`

### Strict Rules
- NEVER use vague words — name everything specifically
- NEVER describe her as old, aging, or elderly
- NEVER include facial features, eyes, nose, mouth — skull only
- NEVER leave background elements unnamed

---

## Voiceover Script Rules

- Hook in first 3 seconds — must make viewer stop scrolling
- Science-backed facts only
- Conversational but authoritative tone
- Max 150 words total (fits 30–45 seconds at natural pace)
- Open loop structure — tease the answer, explain it, close with empowerment
- End with: `"once you understand this, everything changes"`

---

## Topic Rules

- Always science-based, never generic advice
- Never repeat a topic — checked against Notion database before generating
- Frame as surprising revelations or "what actually happens" angles

### Topic Categories (rotate through)
hormones, gut health, sleep, inflammation, lymphatic system, metabolism,
bone density, pelvic floor, brain fog, stress/nervous system, menopause belly fat,
joint pain, skin/collagen, libido, supplements, emotional eating, heart health,
hair thinning, blood sugar/insulin resistance

---

## Technical Requirements

- Python async with `aiohttp` for all API calls
- Polling: check every 15 seconds, timeout after 5 minutes
- Retry: 3 attempts before marking step as failed
- All intermediate files saved locally with date-stamped folders
- Console logging with timestamps at every step
- Scheduled daily run at 9 AM via `schedule` library
- On failure: log error to Notion, continue next day

---

## ElevenLabs Voices
- **Rachel** — warm, authoritative
- **Serena** — calm, documentary feel
- Default: Rachel

## Music
- Source: `music_playlist.csv` — 40 curated songs with YouTube URLs
- Selection: GPT-5.2 reads the video topic + all 40 song titles, picks the best mood match
- Download: yt-dlp downloads and converts to MP3 automatically
- Cached locally — won't re-download if MP3 already exists
- Volume: 15% maximum (voiceover must be clearly dominant — music is subtle atmosphere only)
- No Pixabay API key needed

## Captions
- Font: clean white sans-serif
- Position: bottom third of screen
- No background box — white text with subtle drop shadow
- Synced to voiceover timing
