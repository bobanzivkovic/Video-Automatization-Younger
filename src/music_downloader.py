"""
Step 7: Music selection and download.

- Loads songs from music_playlist.csv (15 curated tracks)
- Picks the next song in sequence, loops back to #1 after the last
- State tracked in music_state.json (next index to use)
- yt-dlp downloads the chosen YouTube video and converts to MP3
- MP3 is cached locally — won't re-download if already present
- Music is mixed at -20dB (~10% relative) in Step 7 (voiceover is dominant)
"""

import csv
import json
import os
import re
import shutil
import asyncio
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

from utils import log, log_error

# ── Config ────────────────────────────────────────────────────────────────────

PLAYLIST_PATH  = Path(__file__).parent.parent / "music_playlist.csv"
AUDIO_DIR      = Path(__file__).parent.parent / "output" / "audio"
STATE_PATH     = Path(__file__).parent.parent / "music_state.json"


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class MusicOutput:
    local_path: Path     # Path to the downloaded MP3
    title: str           # Song title as listed in the CSV
    video_url: str       # YouTube URL it was downloaded from
    selection_reason: str  # Static note for logging


# ── Playlist loading ──────────────────────────────────────────────────────────

def _load_playlist() -> list[dict]:
    """Load all songs from music_playlist.csv."""
    songs = []
    with open(PLAYLIST_PATH, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("videoUrl", "").strip() and row.get("title", "").strip():
                songs.append(row)

    if not songs:
        raise ValueError("[Music] music_playlist.csv has no songs with videoUrl filled in.")

    log(f"[Music] Loaded {len(songs)} songs from playlist.")
    return songs


# ── Sequential selection ──────────────────────────────────────────────────────

def _pick_next_song(songs: list[dict]) -> dict:
    """
    Pick the next song in sequence, looping back to the start.
    State (current index) is persisted in music_state.json.
    """
    # Load current index
    current_index = 0
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            current_index = int(state.get("next_index", 0)) % len(songs)
        except Exception:
            current_index = 0

    selected = songs[current_index]
    next_index = (current_index + 1) % len(songs)

    # Save next index
    STATE_PATH.write_text(
        json.dumps({"next_index": next_index}, indent=2),
        encoding="utf-8",
    )

    log(f"[Music] Selected #{current_index + 1}: '{selected['title']}' (next will be #{next_index + 1})")
    return selected


# ── yt-dlp download (sync, run in executor) ───────────────────────────────────

def _download_mp3_sync(video_url: str, mp3_path: Path) -> None:
    """
    Synchronous yt-dlp download + MP3 conversion.
    Intended to be called via asyncio.get_event_loop().run_in_executor()
    so it doesn't block the event loop.
    """
    output_template = str(mp3_path.with_suffix("")) + ".%(ext)s"

    # Locate ffmpeg — check PATH first, then WinGet install location (any version)
    ffmpeg_location = None
    if shutil.which("ffmpeg"):
        ffmpeg_location = shutil.which("ffmpeg")
    else:
        winget_base = Path(
            r"C:\Users\boban\AppData\Local\Microsoft\WinGet\Packages"
            r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
        )
        if winget_base.exists():
            for candidate in sorted(winget_base.iterdir(), reverse=True):
                bin_dir = candidate / "bin"
                if bin_dir.exists() and (bin_dir / "ffmpeg.exe").exists():
                    ffmpeg_location = str(bin_dir)
                    break

    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "quiet": True,
        "no_warnings": True,
        "ratelimit": 2_000_000,
    }
    if ffmpeg_location:
        ydl_opts["ffmpeg_location"] = ffmpeg_location

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([video_url])


async def _download_song(song: dict, date_str: str) -> Path:
    """
    Download and convert a YouTube song to MP3.
    Returns the local MP3 path.
    Skips download if the file is already cached.
    """
    save_dir = AUDIO_DIR / date_str
    save_dir.mkdir(parents=True, exist_ok=True)

    safe_title = re.sub(r"[^\w\s-]", "", song["title"]).strip().replace(" ", "_")
    mp3_path   = save_dir / f"music_{safe_title}.mp3"

    if mp3_path.exists():
        log(f"[Music] Using cached MP3: {mp3_path.name}")
        return mp3_path

    log(f"[Music] Downloading: {song['title']}")
    log(f"[Music] URL: {song['videoUrl']}")

    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        _download_mp3_sync,
        song["videoUrl"],
        mp3_path,
    )

    if not mp3_path.exists():
        raise FileNotFoundError(
            f"[Music] yt-dlp finished but MP3 not found at: {mp3_path}"
        )

    size_mb = mp3_path.stat().st_size / (1024 * 1024)
    log(f"[Music] Saved → {mp3_path.name} ({size_mb:.1f} MB)")
    return mp3_path


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_background_music(topic: str, date_str: str) -> MusicOutput:
    """
    Full music selection + download flow.

    1. Load playlist from music_playlist.csv
    2. Pick next song in sequence (loops after last track)
    3. yt-dlp downloads + converts to 192kbps MP3 (cached if already downloaded)
    4. Returns MusicOutput with local path + metadata

    Args:
        topic:    The video topic string (unused — selection is sequential)
        date_str: Date string for folder organisation (YYYYMMDD)
    """
    songs = _load_playlist()
    selected_song = _pick_next_song(songs)
    mp3_path = await _download_song(selected_song, date_str)

    return MusicOutput(
        local_path=mp3_path,
        title=selected_song["title"],
        video_url=selected_song["videoUrl"],
        selection_reason="sequential playlist",
    )
