"""
Step 4: Image generation via Nano Banana 2 (Fal.ai).

- Submits one image job per scene (async queue)
- Polls Fal.ai queue every 15s, timeout 30 min
- Downloads each image to output/images/<date>/
- Returns a list of ImageOutput objects ready for Step 5
"""

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import aiohttp
import aiofiles

from utils import log, log_error, retry_async, poll_until_done
from prompt_generator import PromptOutput

# ── Config ────────────────────────────────────────────────────────────────────

FAL_AI_API_KEY  = os.getenv("FAL_AI_API_KEY")
FAL_BASE_URL    = "https://queue.fal.run"
MODEL_ID        = "fal-ai/nano-banana-2"

IMAGES_DIR      = Path(__file__).parent.parent / "output" / "images"

IMAGE_ASPECT    = "9:16"
IMAGE_RESOLUTION = "1K"
IMAGE_FORMAT    = "jpeg"

POLL_INTERVAL   = 15.0
POLL_TIMEOUT    = 1800.0  # 30 minutes


# ── Data structures ───────────────────────────────────────────────────────────

@dataclass
class ImageOutput:
    scene_number:   int
    local_path:     Path    # Downloaded image path
    image_url:      str     # Fal.ai CDN URL
    task_id:        str     # Fal.ai request_id
    prompt_preview: str     # First 80 chars of prompt used


# ── Helpers ───────────────────────────────────────────────────────────────────

def _headers() -> dict:
    return {
        "Authorization": f"Key {FAL_AI_API_KEY}",
        "Content-Type":  "application/json",
    }


# ── Job submission ────────────────────────────────────────────────────────────

@retry_async(retries=3, delay=5.0)
async def _submit_image_job(
    prompt: PromptOutput,
    session: aiohttp.ClientSession,
) -> str:
    """Submit a Nano Banana 2 job to Fal.ai queue. Returns request_id."""
    payload = {
        "prompt":        prompt.prompt,
        "aspect_ratio":  IMAGE_ASPECT,
        "resolution":    IMAGE_RESOLUTION,
        "output_format": IMAGE_FORMAT,
        "num_images":    1,
    }

    async with session.post(
        f"{FAL_BASE_URL}/{MODEL_ID}",
        headers=_headers(),
        json=payload,
    ) as resp:
        if resp.status not in (200, 201):
            body = await resp.text()
            raise RuntimeError(
                f"[Image] Submit failed for scene {prompt.scene_number} "
                f"[{resp.status}]: {body}"
            )
        data = await resp.json(content_type=None)

    request_id = data.get("request_id")
    if not request_id:
        raise RuntimeError(
            f"[Image] No request_id in response for scene {prompt.scene_number}: {data}"
        )

    log(f"[Image] Scene {prompt.scene_number} submitted — request_id: {request_id}")
    return request_id


# ── Polling ───────────────────────────────────────────────────────────────────

async def _poll_image_job(
    request_id: str,
    scene_number: int,
    session: aiohttp.ClientSession,
) -> str:
    """Poll Fal.ai queue until image is ready. Returns image URL."""

    async def check() -> str | None:
        async with session.get(
            f"{FAL_BASE_URL}/{MODEL_ID}/requests/{request_id}/status",
            headers=_headers(),
        ) as resp:
            if resp.status not in (200, 202):
                body = await resp.text()
                raise RuntimeError(
                    f"[Image] Status check failed scene {scene_number} [{resp.status}]: {body}"
                )
            data = await resp.json(content_type=None)

        status = data.get("status", "")

        if status == "COMPLETED":
            # Fetch the actual result
            async with session.get(
                f"{FAL_BASE_URL}/{MODEL_ID}/requests/{request_id}",
                headers=_headers(),
            ) as resp2:
                result = await resp2.json(content_type=None)

            images = result.get("images", [])
            if not images:
                raise RuntimeError(
                    f"[Image] Scene {scene_number}: COMPLETED but no images in result: {result}"
                )
            url = images[0].get("url")
            if not url:
                raise RuntimeError(
                    f"[Image] Scene {scene_number}: no URL in image result: {images[0]}"
                )
            log(f"[Image] Scene {scene_number} complete.")
            return url

        if status == "FAILED":
            error = data.get("error", "unknown error")
            raise RuntimeError(f"[Image] Scene {scene_number} FAILED: {error}")

        # IN_QUEUE or IN_PROGRESS — keep polling
        queue_pos = data.get("queue_position", "?")
        if status == "IN_QUEUE":
            log(f"[Image] Scene {scene_number} in queue (position {queue_pos})")
        return None

    return await poll_until_done(
        check_fn=check,
        poll_interval=POLL_INTERVAL,
        timeout=POLL_TIMEOUT,
        label=f"image scene {scene_number}",
    )


# ── Download ──────────────────────────────────────────────────────────────────

async def _download_image(
    url: str,
    scene_number: int,
    date_str: str,
    session: aiohttp.ClientSession,
) -> Path:
    """Download the generated image and save locally. Returns local path."""
    save_dir = IMAGES_DIR / date_str
    save_dir.mkdir(parents=True, exist_ok=True)

    local_path = save_dir / f"scene_{scene_number:02d}.jpg"

    async with session.get(url) as resp:
        if resp.status != 200:
            raise RuntimeError(
                f"[Image] Download failed for scene {scene_number} [{resp.status}]"
            )
        content = await resp.read()

    async with aiofiles.open(local_path, "wb") as f:
        await f.write(content)

    log(f"[Image] Scene {scene_number} saved → {local_path}")
    return local_path


# ── Full per-scene flow ───────────────────────────────────────────────────────

async def _generate_one_image(
    prompt: PromptOutput,
    date_str: str,
    session: aiohttp.ClientSession,
) -> ImageOutput:
    """Submit → poll → download for one scene."""
    request_id = await _submit_image_job(prompt, session)
    image_url  = await _poll_image_job(request_id, prompt.scene_number, session)
    local_path = await _download_image(image_url, prompt.scene_number, date_str, session)

    return ImageOutput(
        scene_number=prompt.scene_number,
        local_path=local_path,
        image_url=image_url,
        task_id=request_id,
        prompt_preview=prompt.prompt[:80],
    )


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_images(prompts: list[PromptOutput], date_str: str) -> list[ImageOutput]:
    """
    Generate all scene images in parallel via Fal.ai Nano Banana 2.
    Returns list of ImageOutput sorted by scene number.
    """
    log(f"[Image] Submitting {len(prompts)} image jobs to Fal.ai (Nano Banana 2)...")

    async with aiohttp.ClientSession() as session:
        tasks = [
            _generate_one_image(prompt, date_str, session)
            for prompt in prompts
        ]
        results: list[ImageOutput] = await asyncio.gather(*tasks)

    results.sort(key=lambda r: r.scene_number)
    log(f"[Image] All {len(results)} images downloaded.")
    return results
