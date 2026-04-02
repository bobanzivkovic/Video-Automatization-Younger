"""
Step 8: Burn captions via fal_client SDK.

Uses fal_client.upload_file() which routes through v3b.fal.media
(avoids storage.fal.run DNS failures).
Uses fal_client.run() synchronously (avoids queue 405 errors).
Whisper-based speech recognition for accurate word timing.

Caption style:
  Font:     Montserrat Bold, 82px
  Color:    White
  Stroke:   Black, 1px (thin — soft look)
  Position: Bottom, y_offset 220 (higher up)
  Words:    1 per segment (word-by-word sync)
"""

import asyncio
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import aiofiles
import fal_client
import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

from utils import log
from audio_mixer import AudioMixOutput
from voiceover_generator import VoiceoverOutput

# ── Config ────────────────────────────────────────────────────────────────────

FAL_AI_API_KEY = os.getenv("FAL_AI_API_KEY")
os.environ.setdefault("FAL_KEY", FAL_AI_API_KEY or "")

FINAL_DIR = Path(__file__).parent.parent / "output" / "final"

CAPTION_FONT        = "Montserrat"
CAPTION_FONT_SIZE   = 82             # larger — readable on mobile
CAPTION_FONT_WEIGHT = "bold"
CAPTION_COLOR       = "white"
CAPTION_HIGHLIGHT   = "white"
CAPTION_STROKE      = "black"
CAPTION_STROKE_W    = 1              # thin 1px — soft look, not hard outline
CAPTION_BG          = "none"
CAPTION_BG_OPACITY  = 0.0
CAPTION_POSITION    = "bottom"
CAPTION_Y_OFFSET    = 200            # higher up — fal.ai max is 200
CAPTION_WORDS       = 1              # 1 word at a time — word-by-word sync


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class CaptionOutput:
    local_path: Path    # output/final/<run>/final_video.mp4
    fal_url:    str     # fal.ai CDN URL of captioned video


# ── Helpers ───────────────────────────────────────────────────────────────────

def _create_voiceover_only_video(video_path: Path, voiceover_path: Path, out_path: Path) -> None:
    """
    Replace video audio with clean voiceover only (no background music).
    Used to give Whisper a music-free track, preventing hallucinations.
    """
    result = subprocess.run(
        [FFMPEG, "-y",
         "-i", str(video_path),
         "-i", str(voiceover_path),
         "-map", "0:v", "-map", "1:a",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-shortest", str(out_path)],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"[Caption] voiceover-only video failed:\n{result.stderr[-500:]}")
    log(f"[Caption] Voiceover-only video created → {out_path.name}")


def _restore_mixed_audio(captioned_path: Path, mixed_audio_path: Path, out_path: Path) -> None:
    """
    Swap captioned video's audio (voiceover only) back to full mixed audio
    (voiceover + background music).
    """
    result = subprocess.run(
        [FFMPEG, "-y",
         "-i", str(captioned_path),
         "-i", str(mixed_audio_path),
         "-map", "0:v", "-map", "1:a",
         "-c:v", "copy", "-c:a", "copy",
         "-shortest", str(out_path)],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"[Caption] restore mixed audio failed:\n{result.stderr[-500:]}")
    log(f"[Caption] Mixed audio restored → {out_path.name}")


# ── Main entry point ──────────────────────────────────────────────────────────

async def burn_captions(
    video_with_audio: AudioMixOutput,
    voiceover: VoiceoverOutput,
    date_str: str,
) -> CaptionOutput:
    """
    Upload video via fal_client, burn captions with Whisper timing, download result.

    FIX: Whisper receives a voiceover-only version of the video (no background music)
    to prevent hallucinations caused by instrumental audio. After captioning, the
    full mixed audio is restored.

    Uses fal_client SDK to avoid storage.fal.run DNS issue.
    Uses fal_client.run() (synchronous) to avoid queue 405 errors.
    """
    final_dir  = FINAL_DIR / date_str
    final_dir.mkdir(parents=True, exist_ok=True)
    final_path        = final_dir / "final_video.mp4"
    vo_only_path      = final_dir / "caption_input_voiceover_only.mp4"
    captioned_vo_path = final_dir / "captioned_voiceover_only.mp4"

    # Create voiceover-only video for Whisper (strips background music)
    _create_voiceover_only_video(
        video_with_audio.local_path,
        voiceover.local_path,
        vo_only_path,
    )

    size_mb = vo_only_path.stat().st_size / (1024 * 1024)
    log(f"[Caption] Uploading voiceover-only video for captioning ({size_mb:.1f} MB)...")

    # Upload voiceover-only video (no background music → clean Whisper transcription)
    video_url = await asyncio.get_event_loop().run_in_executor(
        None, lambda: fal_client.upload_file(str(vo_only_path))
    )
    log(f"[Caption] Uploaded → {video_url[:70]}...")

    # Run auto-subtitle synchronously (Whisper-based accurate timing)
    log("[Caption] Running auto-subtitle (fal_client.run)...")
    result = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: fal_client.run(
            "fal-ai/workflow-utilities/auto-subtitle",
            arguments={
                "video_url":          video_url,
                "language":           "en",
                "font_name":          CAPTION_FONT,
                "font_size":          CAPTION_FONT_SIZE,
                "font_weight":        CAPTION_FONT_WEIGHT,
                "font_color":         CAPTION_COLOR,
                "highlight_color":    CAPTION_HIGHLIGHT,
                "stroke_color":       CAPTION_STROKE,
                "stroke_width":       CAPTION_STROKE_W,
                "background_color":   CAPTION_BG,
                "background_opacity": CAPTION_BG_OPACITY,
                "position":           CAPTION_POSITION,
                "y_offset":           CAPTION_Y_OFFSET,
                "words_per_subtitle": CAPTION_WORDS,
                "enable_animation":   False,
            },
        ),
    )
    log("[Caption] auto-subtitle complete.")

    final_url = (
        (result.get("video") or {}).get("url")
        or result.get("video_url")
        or result.get("url")
    )
    if not final_url:
        raise RuntimeError(f"[Caption] No video URL in result: {result}")

    # Download captioned video (has voiceover-only audio + burned captions)
    async with aiohttp.ClientSession() as session:
        async with session.get(final_url) as resp:
            if resp.status != 200:
                raise RuntimeError(f"[Caption] Download failed [{resp.status}]")
            content = await resp.read()

    async with aiofiles.open(captioned_vo_path, "wb") as f:
        await f.write(content)

    size_mb = len(content) / (1024 * 1024)
    log(f"[Caption] Captioned (voiceover-only audio) → {captioned_vo_path.name} ({size_mb:.1f} MB)")

    # Restore full mixed audio (voiceover + background music) onto captioned video
    _restore_mixed_audio(captioned_vo_path, video_with_audio.local_path, final_path)

    # Cleanup temp files
    vo_only_path.unlink(missing_ok=True)
    captioned_vo_path.unlink(missing_ok=True)

    size_mb = final_path.stat().st_size / (1024 * 1024)
    log(f"[Caption] Final video → {final_path} ({size_mb:.1f} MB)")

    return CaptionOutput(local_path=final_path, fal_url=final_url)
