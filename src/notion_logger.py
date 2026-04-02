"""
Step 11: Log pipeline run to Notion database.

Creates one Notion page per run with all metadata.
Called twice per run:
  - create_run_entry()  → at pipeline start (status: In Progress)
  - update_run_success() → on completion (status: Done, adds all metadata)
  - update_run_failed()  → on any fatal error (status: Failed, adds error message)

Expected Notion database properties (create these in your database):
  Name        — Title    — video topic
  Date        — Date     — run date
  Status      — Select   — "In Progress" | "Done" | "Failed"
  Video Path  — Text     — local path to final_video.mp4
  Duration    — Number   — video duration in seconds
  Hook        — Text     — first line of the voiceover script
  Voice       — Text     — ElevenLabs voice used (Rachel / Serena)
  Music       — Text     — song title selected from playlist
  Word Count  — Number   — voiceover word count
  Error       — Text     — error message (only on failure)
  Clips       — Number   — number of scene clips merged

Properties that don't exist in the database are silently skipped.
"""

import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

import aiohttp

from utils import log, log_error, retry_async

# ── Config ────────────────────────────────────────────────────────────────────

NOTION_API_KEY     = os.getenv("NOTION_API_KEY")
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID")

NOTION_BASE_URL = "https://api.notion.com/v1"
NOTION_VERSION  = "2022-06-28"


# ── Run data container ────────────────────────────────────────────────────────

@dataclass
class RunData:
    """All metadata for one pipeline run. Populated progressively."""
    topic: str
    date_str: str                        # YYYYMMDD

    # Populated as pipeline progresses
    hook: str               = ""
    voice: str              = ""
    music_title: str        = ""
    word_count: int         = 0
    clip_count: int         = 0
    duration_sec: float     = 0.0
    video_local_path: str   = ""
    error_message: str      = ""

    # Set internally
    page_id: Optional[str]  = field(default=None, repr=False)


# ── Notion property builders ──────────────────────────────────────────────────

def _title(text: str) -> dict:
    return {"title": [{"text": {"content": text[:2000]}}]}

def _rich_text(text: str) -> dict:
    return {"rich_text": [{"text": {"content": str(text)[:2000]}}]}

def _date(date_str: str) -> dict:
    # date_str may be YYYYMMDD or YYYYMMDD_HHMMSS — always use first 8 digits
    d = date_str[:8]
    if len(d) == 8 and d.isdigit():
        d = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return {"date": {"start": d}}

def _select(name: str) -> dict:
    return {"select": {"name": name}}

def _number(value: float) -> dict:
    return {"number": round(value, 2)}


def _build_properties(run: RunData, status: str) -> dict:
    """Build a Notion properties dict from a RunData object."""
    d = run.date_str[:8]
    date_iso = f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 and d.isdigit() else d
    props = {
        "Name":        _title(run.topic),
        "Date":        _date(run.date_str),
        "Status":      _select(status),
    }

    if run.hook:
        props["Hook"] = _rich_text(run.hook)
    if run.voice:
        props["Voice"] = _rich_text(run.voice)
    if run.music_title:
        props["Music"] = _rich_text(run.music_title)
    if run.word_count:
        props["Word Count"] = _number(run.word_count)
    if run.clip_count:
        props["Clips"] = _number(run.clip_count)
    if run.duration_sec:
        props["Duration"] = _number(run.duration_sec)
    if run.video_local_path:
        props["Video Path"] = _rich_text(run.video_local_path)
    if run.error_message:
        props["Error"] = _rich_text(run.error_message)

    return props


def _notion_headers() -> dict:
    return {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }


# ── API calls ─────────────────────────────────────────────────────────────────

async def _fetch_db_schema(session: aiohttp.ClientSession) -> set[str]:
    """
    Fetch the actual property names from the Notion database.
    Returns a set of property name strings.
    Used to filter out properties that don't exist yet.
    """
    async with session.get(
        f"{NOTION_BASE_URL}/databases/{NOTION_DATABASE_ID}",
        headers=_notion_headers(),
    ) as resp:
        if resp.status != 200:
            body = await resp.text()
            log_error(f"[Notion] Could not fetch DB schema [{resp.status}]: {body}")
            return set()
        data = await resp.json(content_type=None)

    return set(data.get("properties", {}).keys())


def _filter_properties(props: dict, existing_keys: set[str]) -> dict:
    """Remove any properties that don't exist in the database schema."""
    if not existing_keys:
        return props  # if schema fetch failed, try sending everything
    filtered = {k: v for k, v in props.items() if k in existing_keys}
    skipped = set(props.keys()) - set(filtered.keys())
    if skipped:
        log(f"[Notion] Skipping unknown properties: {skipped}")
    return filtered


@retry_async(retries=3, delay=5.0)
async def create_run_entry(run: RunData) -> str:
    """
    Create a new Notion page for this run with status 'In Progress'.
    Returns the Notion page_id, which is stored in run.page_id.
    """
    log(f"[Notion] Creating run entry for: \"{run.topic}\"")

    async with aiohttp.ClientSession() as session:
        existing_keys = await _fetch_db_schema(session)

        props = _build_properties(run, status="In Progress")
        props = _filter_properties(props, existing_keys)

        payload = {
            "parent": {"database_id": NOTION_DATABASE_ID},
            "properties": props,
        }

        async with session.post(
            f"{NOTION_BASE_URL}/pages",
            headers=_notion_headers(),
            json=payload,
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(
                    f"[Notion] Failed to create page [{resp.status}]: {body}"
                )
            data = await resp.json(content_type=None)

    page_id = data["id"]
    run.page_id = page_id
    log(f"[Notion] Entry created — page_id: {page_id}")
    return page_id


@retry_async(retries=3, delay=5.0)
async def update_run_success(run: RunData) -> None:
    """
    Update the Notion page with full metadata and status 'Done'.
    Call this at the end of a successful pipeline run.
    """
    if not run.page_id:
        log_error("[Notion] Cannot update — no page_id. Was create_run_entry() called?")
        return

    log(f"[Notion] Marking run as Done: \"{run.topic}\"")

    async with aiohttp.ClientSession() as session:
        existing_keys = await _fetch_db_schema(session)

        props = _build_properties(run, status="Done")
        props = _filter_properties(props, existing_keys)

        async with session.patch(
            f"{NOTION_BASE_URL}/pages/{run.page_id}",
            headers=_notion_headers(),
            json={"properties": props},
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(
                    f"[Notion] Failed to update page [{resp.status}]: {body}"
                )

    log(f"[Notion] Run logged as Done. Duration: {run.duration_sec:.1f}s, "
        f"Video: {run.video_local_path}")


@retry_async(retries=3, delay=5.0)
async def update_run_failed(run: RunData, error: str) -> None:
    """
    Update the Notion page with error details and status 'Failed'.
    Call this in the pipeline's exception handler.
    """
    run.error_message = error[:2000]

    if not run.page_id:
        # Page was never created — try to create it now so the failure is logged
        log("[Notion] No page_id found; creating failed entry from scratch.")
        try:
            await create_run_entry(run)
        except Exception as e:
            log_error(f"[Notion] Could not create fallback failed entry: {e}")
            return

    log(f"[Notion] Marking run as Failed: \"{run.topic}\"")

    async with aiohttp.ClientSession() as session:
        existing_keys = await _fetch_db_schema(session)

        props = _build_properties(run, status="Failed")
        props = _filter_properties(props, existing_keys)

        async with session.patch(
            f"{NOTION_BASE_URL}/pages/{run.page_id}",
            headers=_notion_headers(),
            json={"properties": props},
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                log_error(
                    f"[Notion] Failed to update page as Failed [{resp.status}]: {body}"
                )
                return

    log(f"[Notion] Run logged as Failed. Error: {error[:120]}")
