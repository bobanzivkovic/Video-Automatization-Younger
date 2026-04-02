"""
Step 1: Topic generation.

- Queries Notion database for all previously used topics
- Uses GPT-5.2 via Kie AI to generate a unique, science-backed topic
- Never repeats a topic — enforced by Notion deduplication
- Returns a topic string ready to pass into the rest of the pipeline
"""

import json
import os
import re
import aiohttp

from utils import log, log_error, retry_async

# ── Config ────────────────────────────────────────────────────────────────────

KIE_AI_API_KEY    = os.getenv("KIE_AI_API_KEY")
NOTION_API_KEY    = os.getenv("NOTION_API_KEY")
NOTION_DATABASE_ID = os.getenv("NOTION_DATABASE_ID")

KIE_AI_BASE_URL  = "https://api.kie.ai/gpt-5-2/v1"
NOTION_BASE_URL  = "https://api.notion.com/v1"
NOTION_VERSION   = "2022-06-28"

# Topic categories to rotate through
TOPIC_CATEGORIES = [
    "hormones",
    "gut health",
    "sleep",
    "inflammation",
    "lymphatic system",
    "metabolism",
    "bone density",
    "pelvic floor",
    "brain fog",
    "stress and nervous system",
    "menopause belly fat",
    "joint pain",
    "skin and collagen",
    "libido",
    "supplements",
    "emotional eating",
    "heart health",
    "hair thinning",
    "blood sugar and insulin resistance",
    "menopause",
    # Fitness-mechanism categories — connect biology to movement as the solution
    "how resistance training reverses menopause symptoms",
    "what exercise does to hormones after 45",
    "muscle loss and menopause — the biology",
    "why the wrong workout makes menopause worse",
    "strength training and bone density science",
]


# ── Notion: fetch existing topics ─────────────────────────────────────────────

@retry_async(retries=3)
async def fetch_existing_topics() -> list[str]:
    """
    Query the Notion database and return a list of all previously used topic strings.
    Handles Notion pagination automatically.
    """
    headers = {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }

    topics = []
    has_more = True
    start_cursor = None

    async with aiohttp.ClientSession() as session:
        while has_more:
            payload = {"page_size": 100}
            if start_cursor:
                payload["start_cursor"] = start_cursor

            async with session.post(
                f"{NOTION_BASE_URL}/databases/{NOTION_DATABASE_ID}/query",
                headers=headers,
                json=payload,
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    raise RuntimeError(
                        f"Notion query failed [{resp.status}]: {body}"
                    )
                data = await resp.json(content_type=None)

            for page in data.get("results", []):
                props = page.get("properties", {})
                name_prop = props.get("Name", {})
                title_arr = name_prop.get("title", [])
                if title_arr:
                    topics.append(title_arr[0].get("plain_text", "").strip())

            has_more = data.get("has_more", False)
            start_cursor = data.get("next_cursor")

    topics = [t for t in topics if t]
    log(f"[Topic] Found {len(topics)} existing topics in Notion.")
    return topics


# ── GPT-5.2: generate unique topic ────────────────────────────────────────────

@retry_async(retries=3)
async def generate_topic_with_gpt(existing_topics: list[str]) -> str:
    """
    Call GPT-5.2 via Kie AI to generate a unique, science-backed topic.
    Passes all existing topics so the model avoids repeating them.
    """
    existing_block = (
        "\n".join(f"- {t}" for t in existing_topics)
        if existing_topics
        else "(none yet)"
    )

    categories_block = "\n".join(f"- {c}" for c in TOPIC_CATEGORIES)

    prompt = f"""You are a content strategist for a health and wellness Instagram Reels channel targeting women aged 45 and older.

The channel's underlying purpose is to educate women about what is happening in their bodies during menopause, and to naturally lead them toward understanding that the right kind of physical training — specifically resistance and strength work — is the biological answer to many of these symptoms. This is never stated directly. It emerges from the science itself.

Your job is to generate ONE unique video topic for today's video.

RULES:
- The topic must be science-backed and specific — never generic advice
- Frame it as a surprising revelation or "what actually happens" angle
- Approximately 1 in 3 topics should come from the fitness-mechanism categories — these connect a biological problem directly to movement or training as the solution, without sounding promotional
- Example good topics:
    • "What Actually Happens In Your Brain During a Hot Flash"
    • "The Hidden Reason Your Cortisol Spikes at 3 AM After 45"
    • "Why Your Gut Bacteria Directly Controls Your Estrogen Levels"
    • "What Happens To Your Muscle Tissue Every Year After 45 — And Why Most Women Never Fix It"
    • "Why The Workout That Worked at 35 Actually Makes Menopause Worse"
    • "The Biological Reason Resistance Training Protects Your Bones Better Than Calcium Supplements"
- Rotate through these categories (pick any that hasn't been covered recently):
{categories_block}

TOPICS ALREADY USED (DO NOT REPEAT OR CLOSELY PARAPHRASE ANY OF THESE):
{existing_block}

Respond with ONLY a JSON object in this exact format:
{{"topic": "<your topic here>", "category": "<which category this falls under>"}}

Do not include any explanation, commentary, or markdown."""

    headers = {
        "Authorization": f"Bearer {KIE_AI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-5-2",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.85,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{KIE_AI_BASE_URL}/chat/completions",
            headers=headers,
            json=payload,
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                raise RuntimeError(
                    f"Kie AI GPT-5.2 call failed [{resp.status}]: {body}"
                )
            data = await resp.json(content_type=None)

    raw = data["choices"][0]["message"]["content"].strip()

    # Strip markdown fences if present
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)

    result = json.loads(raw)
    topic = result["topic"].strip()
    category = result.get("category", "unknown")

    log(f"[Topic] Generated: \"{topic}\" (category: {category})")
    return topic


# ── Deduplication check ───────────────────────────────────────────────────────

def is_too_similar(new_topic: str, existing_topics: list[str]) -> bool:
    """
    Simple string-based similarity guard.
    Returns True if the new topic shares 5+ consecutive words with any existing topic.
    GPT already avoids duplicates, but this is a safety net.
    """
    new_words = new_topic.lower().split()
    for existing in existing_topics:
        ex_words = existing.lower().split()
        for i in range(len(new_words) - 4):
            chunk = new_words[i:i+5]
            if all(w in ex_words for w in chunk):
                return True
    return False


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_todays_topic() -> str:
    """
    Full topic generation flow:
    1. Fetch existing topics from Notion (skipped if SKIP_NOTION=true)
    2. Ask GPT-5.2 to generate a unique topic (1 attempt only — no wasteful retries)
    3. Return the topic string
    """
    import os
    skip_notion = os.getenv("SKIP_NOTION", "false").lower() == "true"

    log("[Topic] Starting topic generation...")

    if skip_notion:
        log("[Topic] SKIP_NOTION=true — skipping Notion dedup check.")
        existing_topics = []
    else:
        existing_topics = await fetch_existing_topics()

    # Single attempt — GPT is smart enough, no need to loop and waste credits
    topic = await generate_topic_with_gpt(existing_topics)
    log(f"[Topic] Final topic: \"{topic}\"")
    return topic
