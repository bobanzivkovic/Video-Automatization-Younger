"""
Step 6: Voiceover generation via ElevenLabs v3 (Fal.ai).

- Submits the full voiceover script to ElevenLabs v3 via Fal.ai queue
- Voice: Rachel (default) — warm, authoritative
- Polls Fal.ai queue until complete, downloads MP3
- Estimates per-scene timing for caption sync in Step 10
- Saves voiceover to output/audio/<date>/voiceover.mp3
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
import aiofiles

from utils import log, retry_async
from script_generator import ScriptOutput

# ── Config ────────────────────────────────────────────────────────────────────

FAL_AI_API_KEY  = os.getenv("FAL_AI_API_KEY")
FAL_QUEUE_URL   = "https://queue.fal.run"
FAL_SYNC_URL    = "https://fal.run"
MODEL_ID        = "fal-ai/elevenlabs/tts/eleven-v3"

AUDIO_DIR       = Path(__file__).parent.parent / "output" / "audio"

DEFAULT_VOICE   = "Rachel"    # warm, authoritative female narrator — primary voice
FALLBACK_VOICE  = "Charlotte" # British female documentary — backup

STABILITY       = 0.55   # consistent, authoritative delivery

POLL_INTERVAL   = 15.0
POLL_TIMEOUT    = 1800.0  # 30 minutes


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class CaptionSegment:
    """Timing + text for one caption segment (per scene voiceover line)."""
    scene_number: int
    text:         str
    start_sec:    float
    end_sec:      float


@dataclass
class VoiceoverOutput:
    local_path:             Path
    audio_url:              str
    task_id:                str
    voice_used:             str
    full_text:              str
    caption_segments:       list[CaptionSegment] = field(default_factory=list)
    estimated_duration_sec: float = 0.0


# ── Caption timing estimation ─────────────────────────────────────────────────

def _estimate_caption_timing(script: ScriptOutput) -> list[CaptionSegment]:
    """Estimate per-scene start/end times based on word count (~2.6 words/sec)."""
    WORDS_PER_SECOND = 1.75  # Rachel TTS speaks ~1.74 w/s avg (measured)
    cursor = 0.0
    segments: list[CaptionSegment] = []

    for scene in script.scenes:
        words    = len(scene.voiceover.split())
        duration = words / WORDS_PER_SECOND
        segments.append(CaptionSegment(
            scene_number=scene.number,
            text=scene.voiceover,
            start_sec=round(cursor, 2),
            end_sec=round(cursor + duration, 2),
        ))
        cursor += duration

    return segments


# ── Helpers ───────────────────────────────────────────────────────────────────

def _headers() -> dict:
    return {
        "Authorization": f"Key {FAL_AI_API_KEY}",
        "Content-Type":  "application/json",
    }


# ── TTS call (synchronous — ElevenLabs on Fal.ai returns result directly) ─────

@retry_async(retries=3, delay=5.0)
async def _run_tts(
    text: str,
    voice: str,
    session: aiohttp.ClientSession,
) -> str:
    """Call ElevenLabs v3 on Fal.ai synchronously. Returns audio URL."""
    payload = {
        "text":      text,
        "voice":     voice,
        "stability": STABILITY,
    }

    log(f"[Voiceover] Calling ElevenLabs v3 — voice: {voice} (synchronous)...")
    async with session.post(
        f"{FAL_SYNC_URL}/{MODEL_ID}",
        headers=_headers(),
        json=payload,
        timeout=aiohttp.ClientTimeout(total=300),  # 5 min max
    ) as resp:
        if resp.status not in (200, 201):
            body = await resp.text()
            raise RuntimeError(
                f"[Voiceover] TTS call failed [{resp.status}]: {body}"
            )
        data = await resp.json(content_type=None)

    # Synchronous response contains the audio directly
    audio = data.get("audio", {})
    url   = audio.get("url")
    if not url:
        raise RuntimeError(f"[Voiceover] No audio URL in response: {data}")

    log("[Voiceover] TTS complete.")
    return url


# ── Download ──────────────────────────────────────────────────────────────────

async def _download_audio(
    url: str,
    date_str: str,
    session: aiohttp.ClientSession,
) -> Path:
    """Download the MP3 and save locally. Returns local path."""
    save_dir = AUDIO_DIR / date_str
    save_dir.mkdir(parents=True, exist_ok=True)
    local_path = save_dir / "voiceover.mp3"

    async with session.get(url) as resp:
        if resp.status != 200:
            raise RuntimeError(f"[Voiceover] Download failed [{resp.status}]")
        content = await resp.read()

    async with aiofiles.open(local_path, "wb") as f:
        await f.write(content)

    size_kb = len(content) / 1024
    log(f"[Voiceover] Saved → {local_path} ({size_kb:.0f} KB)")
    return local_path


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_voiceover(script: ScriptOutput, date_str: str) -> VoiceoverOutput:
    """
    Full voiceover flow via Fal.ai ElevenLabs v3:
    1. Submit TTS job (Rachel voice, falls back to Serena)
    2. Poll until complete
    3. Download MP3
    4. Estimate caption timing
    5. Return VoiceoverOutput
    """
    log(f"[Voiceover] Starting TTS via Fal.ai — {script.word_count} words, voice: {DEFAULT_VOICE} (female narrator)")

    caption_segments   = _estimate_caption_timing(script)
    estimated_duration = caption_segments[-1].end_sec if caption_segments else 0.0
    log(f"[Voiceover] Estimated duration: {estimated_duration:.1f}s")

    async with aiohttp.ClientSession() as session:
        voice_used = DEFAULT_VOICE
        try:
            audio_url = await _run_tts(script.full_voiceover, DEFAULT_VOICE, session)
        except RuntimeError as e:
            log(f"[Voiceover] Rachel failed ({e}), trying {FALLBACK_VOICE}...")
            voice_used = FALLBACK_VOICE
            audio_url = await _run_tts(script.full_voiceover, FALLBACK_VOICE, session)

        local_path = await _download_audio(audio_url, date_str, session)

    return VoiceoverOutput(
        local_path=local_path,
        audio_url=audio_url,
        task_id="sync",
        voice_used=voice_used,
        full_text=script.full_voiceover,
        caption_segments=caption_segments,
        estimated_duration_sec=estimated_duration,
    )
