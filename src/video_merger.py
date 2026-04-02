"""
Step 6: Merge all video clips into one via local ffmpeg (imageio-ffmpeg).

No API calls — runs entirely on your machine.
Uses ffmpeg concat demuxer to join clips in scene order.

Output: output/final/<date>/merged_silent.mp4
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg

from utils import log
from video_generator import VideoOutput

# ── Config ────────────────────────────────────────────────────────────────────

FFMPEG    = imageio_ffmpeg.get_ffmpeg_exe()
FINAL_DIR = Path(__file__).parent.parent / "output" / "final"


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class MergeOutput:
    local_path:   Path     # output/final/<date>/merged_silent.mp4
    fal_url:      str      # empty — merged locally
    request_id:   str      # "local"
    duration_sec: float
    clip_count:   int


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_duration(path: Path) -> float:
    """Parse video duration from ffmpeg stderr output."""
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
            f"[Merge] ffmpeg failed ({label}):\n{result.stderr[-2000:]}"
        )


# ── Main entry point ──────────────────────────────────────────────────────────

async def merge_video_clips(clips: list[VideoOutput], date_str: str) -> MergeOutput:
    """
    Concatenate scene clips in order using local ffmpeg.
    No API calls — completely free.

    Args:
        clips:    VideoOutput list from Step 5
        date_str: YYYYMMDD date string

    Returns:
        MergeOutput with local path to merged_silent.mp4
    """
    ordered = sorted(clips, key=lambda c: c.scene_number)
    log(f"[Merge] Merging {len(ordered)} clips in scene order: "
        f"{[c.scene_number for c in ordered]}")

    final_dir = FINAL_DIR / date_str
    final_dir.mkdir(parents=True, exist_ok=True)
    output_path = final_dir / "merged_silent.mp4"

    # Write ffmpeg concat list
    list_file = final_dir / "concat_list.txt"
    list_file.write_text(
        "\n".join(f"file '{c.local_path.resolve()}'" for c in ordered),
        encoding="utf-8",
    )

    _run_ffmpeg(
        [
            "-y", "-f", "concat", "-safe", "0",
            "-i", str(list_file),
            "-c", "copy",
            str(output_path),
        ],
        "concat clips",
    )

    list_file.unlink()

    duration = _get_duration(output_path)
    size_mb  = output_path.stat().st_size / (1024 * 1024)
    log(f"[Merge] Merged → {output_path} ({size_mb:.1f} MB, {duration:.1f}s)")

    return MergeOutput(
        local_path=output_path,
        fal_url="",
        request_id="local",
        duration_sec=duration,
        clip_count=len(ordered),
    )
