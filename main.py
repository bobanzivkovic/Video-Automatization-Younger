"""
Main pipeline orchestrator.

Execution order with parallelism:
  [1] Generate topic
  [2] Generate script
  [3] Generate image prompts
  [4a] Generate images          ─┐
  [4b] Generate voiceover        ├─ run in parallel after step 3
  [4c] Select + download music  ─┘
  [5]  Generate video clips     (after images complete)
  [6]  Merge video clips        (after clips complete)
  [7]  Mix audio                (after merge + voiceover + music complete)
  [8]  Burn captions            (after audio mix)

Run manually:    python main.py
Run on schedule: python scheduler.py
"""

import asyncio
import sys
import traceback
from datetime import datetime
from pathlib import Path

# Add src/ to path so modules can import each other
sys.path.insert(0, str(Path(__file__).parent / "src"))

import config  # loads .env and validates keys

from utils import log, log_error

from topic_generator      import get_todays_topic
from script_generator     import get_script
from prompt_generator     import get_image_prompts
from image_generator      import get_images
from video_generator      import get_video_clips
from voiceover_generator  import get_voiceover
from music_downloader     import get_background_music
from video_merger         import merge_video_clips
from audio_mixer          import mix_audio
from caption_burner       import burn_captions

# ── Lock file — prevents accidentally running twice at the same time ──────────
LOCK_FILE = Path(__file__).parent / ".pipeline_running"

def _acquire_lock() -> bool:
    """Create lock file. Returns False if pipeline is already running."""
    if LOCK_FILE.exists():
        age_seconds = (datetime.now().timestamp() - LOCK_FILE.stat().st_mtime)
        if age_seconds < 7200:  # 2 hours — assume stale after that
            log_error(
                f"Pipeline is already running (lock file exists, {int(age_seconds)}s old). "
                "If this is wrong, delete .pipeline_running and try again."
            )
            return False
        else:
            log_error("Stale lock file found (>2h old) — removing and continuing.")
            LOCK_FILE.unlink()
    LOCK_FILE.write_text(datetime.now().isoformat())
    return True

def _release_lock():
    if LOCK_FILE.exists():
        LOCK_FILE.unlink()


# ── Pipeline ──────────────────────────────────────────────────────────────────

async def run_pipeline() -> bool:
    """
    Execute the full video creation pipeline.
    Returns True on success, False on failure.
    """
    if not _acquire_lock():
        return False

    date_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    success  = False

    log("=" * 60)
    log(f"PIPELINE START — {date_str}")
    log("=" * 60)

    # ── Skip if a final video was already made in the last 10 minutes ────────
    today_prefix = date_str[:8]  # YYYYMMDD
    final_dir    = Path(__file__).parent / "output" / "final"
    recent_runs  = sorted(final_dir.glob(f"{today_prefix}_*/final_video.mp4")) if final_dir.exists() else []
    if recent_runs:
        latest = recent_runs[-1]
        age_s  = datetime.now().timestamp() - latest.stat().st_mtime
        if age_s < 600:  # 10 minutes
            log(f"A video was just made {int(age_s)}s ago: {latest}")
            log("Pipeline skipped — wait 10 minutes or delete the file to re-run.")
            _release_lock()
            return True

    try:
        # -- Step 1: Topic --------------------------------------------------------
        log("\n-- Step 1: Topic Generation --")
        topic = await get_todays_topic()

        # -- Step 2: Script -------------------------------------------------------
        log("\n-- Step 2: Script Generation --")
        script = await get_script(topic)

        # -- Step 3: Image prompts ------------------------------------------------
        log("\n-- Step 3: Image Prompt Generation --")
        prompts = await get_image_prompts(script)

        # -- Steps 4a / 4b / 4c: Images + Voiceover + Music in parallel ----------
        log("\n-- Steps 4a/4b/4c: Images + Voiceover + Music (parallel) --")
        images, voiceover, music = await asyncio.gather(
            get_images(prompts, date_str),
            get_voiceover(script, date_str),
            get_background_music(topic, date_str),
        )

        # -- Step 5: Video clips --------------------------------------------------
        log("\n-- Step 5: Video Clip Generation --")
        clips = await get_video_clips(images, script, date_str)

        # -- Step 6: Merge clips --------------------------------------------------
        log("\n-- Step 6: Merge Video Clips --")
        merged_video = await merge_video_clips(clips, date_str)

        # -- Step 7: Mix audio ----------------------------------------------------
        log("\n-- Step 7: Audio Mix (voiceover + music) --")
        video_with_audio = await mix_audio(merged_video, voiceover, music, date_str)

        # -- Step 8: Burn captions ------------------------------------------------
        log("\n-- Step 8: Caption Burn --")
        final = await burn_captions(video_with_audio, voiceover, date_str)

        success = True

        log("\n" + "=" * 60)
        log("PIPELINE COMPLETE")
        log(f"Topic:    {topic}")
        log(f"Video:    {final.local_path}")
        log(f"Voice:    {voiceover.voice_used}  |  Music: {music.title}")
        log(f"Duration: {merged_video.duration_sec:.1f}s  |  Words: {script.word_count}")
        log("=" * 60)

    except Exception as exc:
        log_error(f"\nPIPELINE FAILED: {type(exc).__name__}: {exc}")
        log_error(traceback.format_exc())

    finally:
        _release_lock()

    return success


# -- Entry point ----------------------------------------------------------------

if __name__ == "__main__":
    result = asyncio.run(run_pipeline())
    sys.exit(0 if result else 1)
