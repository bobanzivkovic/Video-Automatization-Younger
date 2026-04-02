"""
Step 5: Video clip generation — all scenes via Grok I2V.

ALL SCENES → Grok image-to-video via Fal.ai (xai/grok-imagine-video)
             - Flexible duration: 1–15s based on voiceover word count
             - 720p, always generates audio → stripped after download
             - $0.07/sec + $0.002 image

Content policy retry chain:
  1. Normal prompt → Grok
  2. Safe camera-only prompt → Grok retry
  3. Kling v3 Pro fallback (only if Grok rejects twice)
"""

import asyncio
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import aiofiles

from utils import log, retry_async
from image_generator import ImageOutput
from script_generator import ScriptOutput, Scene

# ── Config ────────────────────────────────────────────────────────────────────

FAL_AI_API_KEY = os.getenv("FAL_AI_API_KEY")
KIE_AI_API_KEY = os.getenv("KIE_AI_API_KEY")

# Grok I2V via Fal.ai (STRUGGLE / WIN)
FAL_SYNC_URL      = "https://fal.run"
GROK_MODEL_ID     = "xai/grok-imagine-video/image-to-video"
GROK_RESOLUTION   = "720p"

# Kling v3 Pro via Fal.ai (SCIENCE — anatomy overlays)
KLING_MODEL_ID    = "fal-ai/kling-video/v3/pro/image-to-video"

VIDEOS_DIR        = Path(__file__).parent.parent / "output" / "videos"

# Duration logic
WORDS_PER_SEC          = 1.75  # Rachel TTS speaks ~1.74 w/s avg (measured)
GROK_MIN_DURATION      = 4    # seconds — Grok supports 1-15, but <4s is too short
GROK_MAX_DURATION      = 15
KLING_DURATION_SHORT   = "5"  # only used for Kling fallback
KLING_DURATION_LONG    = "10" # only used for Kling fallback
KLING_WORDS_THRESHOLD  = 20   # only used for Kling fallback

POLL_INTERVAL   = 15.0
POLL_TIMEOUT    = 1800.0

# ffmpeg binary (imageio-ffmpeg)
try:
    import imageio_ffmpeg
    FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG_EXE = "ffmpeg"  # fallback to system ffmpeg


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class VideoOutput:
    scene_number:  int
    local_path:    Path
    video_url:     str
    task_id:       str
    motion_prompt: str


class ContentPolicyError(RuntimeError):
    """Raised when Grok rejects a clip due to content policy."""
    pass


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fal_headers() -> dict:
    return {
        "Authorization": f"Key {FAL_AI_API_KEY}",
        "Content-Type":  "application/json",
    }


def _calc_grok_duration(scene: Scene) -> int:
    """Duration in seconds based on word count, clamped to Grok's 1–15s range."""
    words = len(scene.voiceover.split())
    secs = round(words / WORDS_PER_SEC)
    clamped = max(GROK_MIN_DURATION, min(GROK_MAX_DURATION, secs))
    log(f"[Video] Scene {scene.number}: {words} words → {clamped}s Grok clip")
    return clamped


def _calc_kling_duration(scene: Scene) -> str:
    """5s or 10s for Kling based on word count."""
    words = len(scene.voiceover.split())
    duration = KLING_DURATION_LONG if words >= KLING_WORDS_THRESHOLD else KLING_DURATION_SHORT
    log(f"[Video] Scene {scene.number}: {words} words → {duration}s Kling clip")
    return duration


def _strip_audio(path: Path) -> None:
    """Remove audio track from video file in-place using ffmpeg."""
    tmp = path.with_suffix(".noaudio.mp4")
    result = subprocess.run(
        [FFMPEG_EXE, "-y", "-i", str(path), "-an", "-c:v", "copy", str(tmp)],
        capture_output=True,
    )
    if result.returncode != 0:
        log(f"[Video] Warning: audio strip failed for {path.name}, keeping original")
        tmp.unlink(missing_ok=True)
        return
    tmp.replace(path)
    log(f"[Video] Audio stripped from {path.name}")


# ── Motion prompt generation ──────────────────────────────────────────────────

@retry_async(retries=3)
async def _generate_motion_prompt(
    scene: Scene,
    session: aiohttp.ClientSession,
    safe_mode: bool = False,
) -> str:
    """
    Generate motion prompt via GPT-5.2.
    safe_mode=True: camera-only prompt, no body/skin references (content policy retry).
    """
    scene_tone = getattr(scene, "scene_tone", "")

    if safe_mode:
        user_msg = f"""Write a minimal video motion prompt for a documentary-style Instagram clip.

SCENE: {scene.action}
MOOD: {scene.mood}

Rules:
- Describe ONLY camera movement and lighting — no subject description
- Max 150 characters
- Start with the camera move: "Slow push in", "Gentle dolly left", "Slow pull back", or "Static wide shot"

Respond with ONLY the prompt string."""
    else:
        tone_hint = ""
        if scene_tone == "SCIENCE":
            tone_hint = "\n- IMPORTANT: Do NOT describe internal anatomy, organs, or overlays in the motion prompt — only camera move, pose, and lighting."
        elif scene_tone == "STRUGGLE":
            tone_hint = "\n- Focus on external body language — slight weight shift, tired exhale, head lowering"
        elif scene_tone == "WIN":
            tone_hint = "\n- Confident and purposeful — slow push in on strong posture, or pull back to show full stance"

        user_msg = f"""You are directing a short health education Instagram Reel clip.
Subject: 3D rendered woman, age 55, Mediterranean olive skin, dark hair.

SCENE:
- Action: {scene.action}
- Setting: {scene.setting}
- Mood: {scene.mood}
- Tone: {scene_tone}

Write ONE motion prompt — camera movement, pose/movement, and lighting only.

STRUCTURE:
1. Camera: one of — "Slow push in", "Gentle dolly left", "Gentle dolly right", "Subtle tilt up", "Slow pull back", "Static wide shot"
2. Subject: what she does physically — specific body parts, posture, movement
3. Background: one prop/element from setting in frame
4. Atmosphere: lighting quality and mood{tone_hint}

RULES:
- Max 220 characters
- SLOW and SMOOTH — documentary-style
- No vague words: no "cinematic", "beautiful", "elegant"
- NEVER mention internal organs, tissue, fat, or medical overlays

Respond with ONLY the prompt string. No JSON, no quotes."""

    async with session.post(
        "https://api.kie.ai/gpt-5-2/v1/chat/completions",
        headers={"Authorization": f"Bearer {KIE_AI_API_KEY}", "Content-Type": "application/json"},
        json={"model": "gpt-5-2", "messages": [{"role": "user", "content": user_msg}], "temperature": 0.6},
    ) as resp:
        if resp.status != 200:
            body = await resp.text()
            raise RuntimeError(f"[Video] Motion prompt failed for scene {scene.number} [{resp.status}]: {body}")
        data = await resp.json(content_type=None)

    prompt = data["choices"][0]["message"]["content"].strip().strip('"').strip("'")
    if len(prompt) > 230:
        prompt = prompt[:227] + "..."

    mode_tag = " [SAFE]" if safe_mode else ""
    log(f"[Video] Scene {scene.number}{mode_tag} motion prompt: \"{prompt}\"")
    return prompt


# ── Grok via Fal.ai (STRUGGLE / WIN) ─────────────────────────────────────────

@retry_async(retries=2, delay=10.0)
async def _run_grok_job(
    image: ImageOutput,
    motion_prompt: str,
    duration: int,
    session: aiohttp.ClientSession,
) -> str:
    """Submit Grok I2V to Fal.ai synchronously. Returns video URL."""
    payload = {
        "image_url":    image.image_url,
        "prompt":       motion_prompt,
        "duration":     duration,
        "resolution":   GROK_RESOLUTION,
        "aspect_ratio": "9:16",
    }

    log(f"[Video] Scene {image.scene_number} [Grok] — {duration}s @ {GROK_RESOLUTION}...")
    async with session.post(
        f"{FAL_SYNC_URL}/{GROK_MODEL_ID}",
        headers=_fal_headers(),
        json=payload,
        timeout=aiohttp.ClientTimeout(total=600),
    ) as resp:
        body_text = await resp.text()
        if resp.status not in (200, 201):
            # Detect content policy rejection
            low = body_text.lower()
            if any(k in low for k in ("content policy", "flagged", "violat", "prohibited", "nsfw")):
                raise ContentPolicyError(
                    f"[Video] Scene {image.scene_number} Grok content policy: {body_text[:200]}"
                )
            raise RuntimeError(
                f"[Video] Scene {image.scene_number} Grok failed [{resp.status}]: {body_text[:300]}"
            )
        import json as _json
        data = _json.loads(body_text)

    # Fal.ai Grok returns video URL — handle both response shapes
    url = (
        (data.get("video") or {}).get("url")
        or data.get("url")
        or data.get("video_url")
    )
    if not url:
        raise RuntimeError(f"[Video] Scene {image.scene_number} Grok: no URL in response: {data}")

    log(f"[Video] Scene {image.scene_number} [Grok] complete.")
    return url


# ── Kling v3 Pro via Fal.ai (SCIENCE) ────────────────────────────────────────

@retry_async(retries=3, delay=10.0)
async def _run_kling_job(
    image: ImageOutput,
    motion_prompt: str,
    duration: str,
    session: aiohttp.ClientSession,
) -> str:
    """Submit Kling v3 Pro to Fal.ai synchronously. Returns video URL."""
    payload = {
        "start_image_url": image.image_url,
        "prompt":          motion_prompt,
        "duration":        duration,
        "generate_audio":  False,
        "cfg_scale":       0.5,
        "negative_prompt": "blur, distort, low quality, fast motion, shaking",
    }

    log(f"[Video] Scene {image.scene_number} [Kling v3 Pro] — {duration}s (SCIENCE)...")
    async with session.post(
        f"{FAL_SYNC_URL}/{KLING_MODEL_ID}",
        headers=_fal_headers(),
        json=payload,
        timeout=aiohttp.ClientTimeout(total=600),
    ) as resp:
        if resp.status not in (200, 201):
            body = await resp.text()
            raise RuntimeError(f"[Video] Scene {image.scene_number} Kling failed [{resp.status}]: {body[:300]}")
        data = await resp.json(content_type=None)

    url = (data.get("video") or {}).get("url")
    if not url:
        raise RuntimeError(f"[Video] Scene {image.scene_number} Kling: no URL in response: {data}")

    log(f"[Video] Scene {image.scene_number} [Kling] complete.")
    return url


# ── Download ──────────────────────────────────────────────────────────────────

async def _download_video(
    url: str,
    scene_number: int,
    date_str: str,
    strip_audio: bool,
    session: aiohttp.ClientSession,
) -> Path:
    save_dir = VIDEOS_DIR / date_str
    save_dir.mkdir(parents=True, exist_ok=True)
    local_path = save_dir / f"scene_{scene_number:02d}.mp4"

    async with session.get(url, timeout=aiohttp.ClientTimeout(total=300)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"[Video] Download failed for scene {scene_number} [{resp.status}]")
        content = await resp.read()

    async with aiofiles.open(local_path, "wb") as f:
        await f.write(content)

    size_mb = len(content) / (1024 * 1024)
    log(f"[Video] Scene {scene_number} saved → {local_path} ({size_mb:.1f} MB)")

    if strip_audio:
        _strip_audio(local_path)

    return local_path


# ── Full per-scene flow ───────────────────────────────────────────────────────

async def _generate_one_clip(
    image: ImageOutput,
    scene: Scene,
    date_str: str,
    session: aiohttp.ClientSession,
) -> VideoOutput:
    """
    All scenes → Grok I2V (Fal.ai), flexible 1-15s duration.
    Content policy retry chain: Grok → safe prompt → Kling fallback.
    """
    # All tones use Grok — flexible duration, better sync with voiceover
    motion_prompt = await _generate_motion_prompt(scene, session)
    duration      = _calc_grok_duration(scene)
    task_id       = "grok-sync"
    do_strip      = True  # Grok always generates audio — strip it

    try:
        video_url = await _run_grok_job(image, motion_prompt, duration, session)
    except ContentPolicyError:
        log(f"[Video] Scene {scene.number} content policy hit — regenerating safe prompt...")
        motion_prompt = await _generate_motion_prompt(scene, session, safe_mode=True)
        try:
            video_url = await _run_grok_job(image, motion_prompt, duration, session)
            log(f"[Video] Scene {scene.number} safe prompt retry succeeded.")
        except ContentPolicyError:
            log(f"[Video] Scene {scene.number} safe prompt still rejected — falling back to Kling.")
            kling_dur = _calc_kling_duration(scene)
            video_url = await _run_kling_job(image, motion_prompt, kling_dur, session)
            task_id   = "kling-fallback"
            do_strip  = False
            local_path = await _download_video(video_url, image.scene_number, date_str, do_strip, session)
            return VideoOutput(
                scene_number=image.scene_number,
                local_path=local_path,
                video_url=video_url,
                task_id=task_id,
                motion_prompt=motion_prompt,
            )

    local_path = await _download_video(video_url, image.scene_number, date_str, do_strip, session)

    return VideoOutput(
        scene_number=image.scene_number,
        local_path=local_path,
        video_url=video_url,
        task_id=task_id,
        motion_prompt=motion_prompt,
    )


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_video_clips(
    images: list[ImageOutput],
    script: ScriptOutput,
    date_str: str,
) -> list[VideoOutput]:
    """
    Generate all clips in parallel — all scenes via Grok I2V (flexible duration).
    Content policy rejection → safe prompt retry → Kling fallback.
    """
    scene_by_number: dict[int, Scene] = {s.number: s for s in script.scenes}

    log(f"[Video] Generating {len(images)} clips — all via Grok I2V (flexible duration)...")

    async with aiohttp.ClientSession() as session:
        tasks = []
        for image in images:
            scene = scene_by_number.get(image.scene_number)
            if not scene:
                raise ValueError(f"[Video] No scene found for scene_number {image.scene_number}")
            tasks.append(_generate_one_clip(image, scene, date_str, session))

        results: list[VideoOutput] = await asyncio.gather(*tasks)

    results.sort(key=lambda r: r.scene_number)
    log(f"[Video] All {len(results)} clips ready.")
    return results
