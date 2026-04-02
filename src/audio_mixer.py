"""
Step 7: Mix voiceover + background music onto the merged video via local ffmpeg.

Volume targets:
  Voiceover → loudnorm -14 LUFS  (clear, dominant narration)
  Music     → -12 dB             (noticeable background, ~25% relative)

Runs entirely locally — no API calls, no cost.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg

from utils import log
from video_merger import MergeOutput
from voiceover_generator import VoiceoverOutput
from music_downloader import MusicOutput

# ── Config ────────────────────────────────────────────────────────────────────

FFMPEG    = imageio_ffmpeg.get_ffmpeg_exe()
FINAL_DIR = Path(__file__).parent.parent / "output" / "final"

MUSIC_VOLUME_DB = "-20dB"   # background music at ~10% level (subtle, voiceover dominant)


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class AudioMixOutput:
    local_path: Path    # output/final/<date>/video_with_audio.mp4
    fal_url:    str     # empty — mixed locally


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_duration(path: Path) -> float:
    """Parse video duration from ffmpeg stderr."""
    probe = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    for line in probe.stderr.split("\n"):
        if "Duration:" in line:
            t = line.strip().split("Duration:")[1].split(",")[0].strip()
            h, m, s = t.split(":")
            return float(h) * 3600 + float(m) * 60 + float(s)
    return 0.0


def _run_ffmpeg(args: list, label: str) -> None:
    cmd = [FFMPEG] + args
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"[Audio] ffmpeg failed ({label}):\n{result.stderr[-2000:]}"
        )


# ── Main entry point ──────────────────────────────────────────────────────────

async def mix_audio(
    merged_video: MergeOutput,
    voiceover: VoiceoverOutput,
    music: MusicOutput,
    date_str: str,
) -> AudioMixOutput:
    """
    Mix voiceover + music onto the silent merged video using local ffmpeg.

    - Voiceover normalised to -14 LUFS (dominant)
    - Music looped if needed, reduced to -12 dB (~25% of voiceover level)
    - Output length = voiceover length (amix duration=first)
    - Music trimmed to exact video duration, voiceover plays its full length

    No API calls — completely free.
    """
    save_dir = FINAL_DIR / date_str
    save_dir.mkdir(parents=True, exist_ok=True)
    output_path = save_dir / "video_with_audio.mp4"

    duration    = _get_duration(merged_video.local_path)
    vo_duration = _get_duration(voiceover.local_path)
    log(f"[Audio] Mixing audio (local ffmpeg). Video: {duration:.1f}s | Voiceover: {vo_duration:.1f}s")
    log(f"[Audio] Voiceover: {voiceover.local_path.name} | Music: {music.local_path.name}")

    # FIX: if voiceover is longer than merged video, pad the last frame to cover the gap.
    # Without this, the video stream ends early and the output appears cut off.
    pad_needed = vo_duration > duration + 0.1  # 100ms tolerance
    if pad_needed:
        extra = vo_duration - duration
        log(f"[Audio] Voiceover exceeds video by {extra:.2f}s — padding last frame to fill gap.")
        filter_complex = (
            f"[0:v]tpad=stop_mode=clone:stop_duration={extra:.3f}[padded_v];"
            "[1:a]loudnorm=I=-14:LRA=7:TP=-1[vo];"
            f"[2:a]aloop=loop=-1:size=2147483647,atrim=duration={vo_duration:.3f},volume={MUSIC_VOLUME_DB}[mu];"
            "[vo][mu]amix=inputs=2:duration=longest:normalize=0[audio]"
        )
        video_map   = "[padded_v]"
        video_codec = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
    else:
        filter_complex = (
            "[1:a]loudnorm=I=-14:LRA=7:TP=-1[vo];"
            f"[2:a]aloop=loop=-1:size=2147483647,atrim=duration={duration:.3f},volume={MUSIC_VOLUME_DB}[mu];"
            "[vo][mu]amix=inputs=2:duration=longest:normalize=0[audio]"
        )
        video_map   = "0:v"
        video_codec = ["-c:v", "copy"]

    _run_ffmpeg(
        [
            "-y",
            "-i", str(merged_video.local_path),
            "-i", str(voiceover.local_path),
            "-i", str(music.local_path),
            "-filter_complex", filter_complex,
            "-map", video_map,
            "-map", "[audio]",
            *video_codec,
            "-c:a", "aac", "-b:a", "192k",
            str(output_path),
        ],
        "mix audio",
    )

    size_mb = output_path.stat().st_size / (1024 * 1024)
    log(f"[Audio] Saved → {output_path} ({size_mb:.1f} MB)")

    return AudioMixOutput(local_path=output_path, fal_url="")
