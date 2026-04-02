"""
Resume pipeline from merge step — uses local ffmpeg (imageio-ffmpeg).

Uses already-generated files from output/<date>/:
  - videos/scene_01..05.mp4  → merge → mix audio → burn captions
  - audio/voiceover.mp3
  - audio/music_*.mp3

Steps:
  6. Merge video clips     → output/final/<date>/merged_silent.mp4
  7. Mix audio             → output/final/<date>/video_with_audio.mp4
  8. Burn captions         → output/final/<date>/final_video.mp4  (via Fal.ai)

Usage:
  python resume_pipeline.py [date] [music_keyword]
  python resume_pipeline.py 20260325
  python resume_pipeline.py 20260325 snowfall
"""

import asyncio
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
import config  # loads .env

import aiohttp
import aiofiles
import fal_client
import imageio_ffmpeg

from utils import log, log_error, retry_async

FAL_AI_API_KEY  = os.getenv("FAL_AI_API_KEY")
FAL_SYNC_BASE   = "https://fal.run"

# Set fal_client key from env
os.environ.setdefault("FAL_KEY", FAL_AI_API_KEY or "")

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
OUTPUT_DIR = Path(__file__).parent / "output"


# ── ffmpeg helpers ────────────────────────────────────────────────────────────

def _run_ffmpeg(args: list, label: str) -> None:
    """Run ffmpeg with given args. Raises on failure."""
    cmd = [FFMPEG] + args
    log(f"[Resume] ffmpeg: {label}")
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"[Resume] ffmpeg failed ({label}):\n{result.stderr[-2000:]}"
        )


def merge_videos(video_files: list[Path], output: Path) -> None:
    """Concatenate MP4 files using ffmpeg concat demuxer."""
    # Write concat list file
    list_file = output.parent / "concat_list.txt"
    list_file.write_text(
        "\n".join(f"file '{vf.resolve()}'" for vf in video_files),
        encoding="utf-8",
    )
    _run_ffmpeg(
        [
            "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file),
            "-c", "copy",
            str(output),
        ],
        "merge clips",
    )
    list_file.unlink()
    log(f"[Resume] Merged silent video → {output} ({output.stat().st_size // 1024 // 1024} MB)")


def _get_duration(path: Path) -> float:
    """Parse duration in seconds from ffmpeg stderr."""
    probe = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    for line in probe.stderr.split("\n"):
        if "Duration:" in line:
            t = line.strip().split("Duration:")[1].split(",")[0].strip()
            h, m, s = t.split(":")
            return float(h) * 3600 + float(m) * 60 + float(s)
    return 0.0


def mix_audio(video: Path, voiceover: Path, music: Path, output: Path) -> None:
    """
    Mix voiceover + music onto silent video.
    Voiceover → -14 LUFS, music → -12dB.

    FIX: if voiceover is longer than merged video, pad the last frame
    to prevent the video from being cut off before audio ends.
    """
    duration    = _get_duration(video)
    vo_duration = _get_duration(voiceover)
    log(f"[Resume] Video: {duration:.1f}s | Voiceover: {vo_duration:.1f}s")

    pad_needed = vo_duration > duration + 0.1
    if pad_needed:
        extra = vo_duration - duration
        log(f"[Resume] Voiceover exceeds video by {extra:.2f}s — padding last frame.")
        filter_complex = (
            f"[0:v]tpad=stop_mode=clone:stop_duration={extra:.3f}[padded_v];"
            "[1:a]loudnorm=I=-14:LRA=7:TP=-1[vo];"
            f"[2:a]aloop=loop=-1:size=2147483647,atrim=duration={vo_duration:.3f},volume=-12dB[mu];"
            "[vo][mu]amix=inputs=2:duration=longest:normalize=0[audio]"
        )
        video_map   = "[padded_v]"
        video_codec = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
    else:
        filter_complex = (
            "[1:a]loudnorm=I=-14:LRA=7:TP=-1[vo];"
            f"[2:a]aloop=loop=-1:size=2147483647,atrim=duration={duration:.3f},volume=-12dB[mu];"
            "[vo][mu]amix=inputs=2:duration=longest:normalize=0[audio]"
        )
        video_map   = "0:v"
        video_codec = ["-c:v", "copy"]

    _run_ffmpeg(
        [
            "-y",
            "-i", str(video),
            "-i", str(voiceover),
            "-i", str(music),
            "-filter_complex", filter_complex,
            "-map", video_map,
            "-map", "[audio]",
            *video_codec,
            "-c:a", "aac", "-b:a", "192k",
            str(output),
        ],
        "mix audio",
    )
    log(f"[Resume] Video with audio → {output} ({output.stat().st_size // 1024 // 1024} MB)")


# ── Fal.ai helpers (captions only — uses fal_client for upload) ───────────────

async def burn_captions_fal(av_path: Path, date_str: str) -> Path:
    """Upload video via fal_client, burn captions, download result."""
    final_dir  = OUTPUT_DIR / "final" / date_str
    final_path = final_dir / "final_video.mp4"

    # Upload using fal_client (uses v3b.fal.media — works even when storage.fal.run DNS fails)
    log(f"[Resume] Uploading video to Fal.ai ({av_path.stat().st_size // 1024 // 1024} MB)...")
    video_url = await asyncio.get_event_loop().run_in_executor(
        None, lambda: fal_client.upload_file(str(av_path))
    )
    log(f"[Resume] Uploaded → {video_url[:70]}...")

    # Run auto-subtitle via fal_client.run (synchronous, returns result)
    log("[Resume] Running auto-subtitle...")
    result = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: fal_client.run(
            "fal-ai/workflow-utilities/auto-subtitle",
            arguments={
                "video_url":          video_url,
                "language":           "en",
                "font_name":          "Montserrat",
                "font_size":          72,
                "font_weight":        "bold",
                "font_color":         "white",
                "highlight_color":    "white",
                "stroke_color":       "black",
                "stroke_width":       3,
                "background_color":   "none",
                "background_opacity": 0.0,
                "position":           "bottom",
                "y_offset":           150,  # px from bottom edge (Fal.ai max = 200)
                "words_per_subtitle": 1,    # word-by-word sync
                "enable_animation":   False,
            },
        ),
    )
    log("[Resume] auto-subtitle done.")

    final_url = (
        (result.get("video") or {}).get("url")
        or result.get("video_url")
        or result.get("url")
    )
    if not final_url:
        raise RuntimeError(f"[Resume] No caption result URL: {result}")

    # Download final video
    async with aiohttp.ClientSession() as session:
        async with session.get(final_url) as resp:
            content = await resp.read()

    async with aiofiles.open(final_path, "wb") as f:
        await f.write(content)

    size_mb = len(content) / (1024 * 1024)
    log(f"[Resume] Final captioned video → {final_path} ({size_mb:.1f} MB)")
    return final_path


# ── Music picker ──────────────────────────────────────────────────────────────

def _pick_music(audio_dir: Path, keyword: str = "") -> Path:
    mp3s = sorted(audio_dir.glob("music_*.mp3"))
    if not mp3s:
        raise FileNotFoundError(f"No music_*.mp3 files in {audio_dir}")
    if keyword:
        matches = [f for f in mp3s if keyword.lower() in f.name.lower()]
        if matches:
            return matches[0]
    for f in mp3s:
        if "snowfall" in f.name.lower():
            return f
    return mp3s[0]


# ── Main ──────────────────────────────────────────────────────────────────────

async def resume(date_str: str, music_keyword: str = "") -> bool:
    log("=" * 60)
    log(f"RESUME PIPELINE — {date_str}")
    log(f"ffmpeg: {FFMPEG}")
    log("=" * 60)

    videos_dir = OUTPUT_DIR / "videos" / date_str
    audio_dir  = OUTPUT_DIR / "audio"  / date_str
    final_dir  = OUTPUT_DIR / "final"  / date_str
    final_dir.mkdir(parents=True, exist_ok=True)

    # Check for already completed final video
    final_check = final_dir / "final_video.mp4"
    if final_check.exists():
        log(f"[Resume] Final video already exists: {final_check} — skipping.")
        return True

    # Verify inputs
    video_files = sorted(videos_dir.glob("scene_*.mp4"))
    if len(video_files) < 1:
        raise FileNotFoundError(f"No video clips in {videos_dir}")
    log(f"[Resume] Found {len(video_files)} clips: {[f.name for f in video_files]}")

    voiceover_file = audio_dir / "voiceover.mp3"
    if not voiceover_file.exists():
        raise FileNotFoundError(f"Voiceover not found: {voiceover_file}")

    music_file = _pick_music(audio_dir, music_keyword)
    log(f"[Resume] Music: {music_file.name}")

    # Step 6: Merge clips
    log("\n-- Step 6: Merge video clips (local ffmpeg) --")
    merged_path = final_dir / "merged_silent.mp4"
    if not merged_path.exists():
        merge_videos(video_files, merged_path)
    else:
        log(f"[Resume] merged_silent.mp4 already exists — skipping merge.")

    # Step 7: Mix audio
    log("\n-- Step 7: Mix audio (local ffmpeg) --")
    av_path = final_dir / "video_with_audio.mp4"
    if not av_path.exists():
        mix_audio(merged_path, voiceover_file, music_file, av_path)
    else:
        log(f"[Resume] video_with_audio.mp4 already exists — skipping mix.")

    # Step 8: Burn captions (Fal.ai)
    log("\n-- Step 8: Burn captions (Fal.ai auto-subtitle) --")
    final_path = await burn_captions_fal(av_path, date_str)

    log("\n" + "=" * 60)
    log("RESUME COMPLETE")
    log(f"Final video: {final_path}")
    log("=" * 60)
    return True


if __name__ == "__main__":
    date_arg  = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d")
    music_kw  = sys.argv[2] if len(sys.argv) > 2 else ""
    try:
        result = asyncio.run(resume(date_arg, music_kw))
        sys.exit(0 if result else 1)
    except Exception as exc:
        import traceback
        log_error(f"RESUME FAILED: {exc}")
        log_error(traceback.format_exc())
        sys.exit(1)
