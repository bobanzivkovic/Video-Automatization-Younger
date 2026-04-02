"""
Research Scout — finds new information that challenges or updates existing project knowledge.

Sources: Hacker News (Algolia API), Reddit (JSON API), DuckDuckGo (HTML scrape)
Topics: auto-generated from project memory context + hardcoded service names
Output: appends validated findings to memory/long-term-memory.md → ## New Learnings (Staging)

Scheduled: 3x nightly via Windows Task Scheduler (23:00, 02:00, 05:00)
Run manually: python scripts/research_scout.py
Run via skill: /research-scout
"""

import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote_plus

import requests
from requests.adapters import HTTPAdapter

# ── Config ────────────────────────────────────────────────────────────────────

PROJECT_ROOT    = Path(__file__).parent.parent
MEMORY_DIR      = PROJECT_ROOT / "memory"
LONGTERM_MEMORY = MEMORY_DIR / "long-term-memory.md"
RECENT_MEMORY   = MEMORY_DIR / "recent-memory.md"
SCOUT_STATE     = MEMORY_DIR / "scout_state.json"

KIE_AI_BASE_URL = "https://api.kie.ai/gpt-5-2/v1"

# Search settings
HN_MAX_AGE_DAYS     = 30   # only return HN stories newer than this
RESULTS_PER_QUERY   = 5    # results per source per query
MAX_QUERIES         = 8    # max queries per run (cost control)
REQUEST_DELAY       = 1.5  # seconds between HTTP requests (be polite)
MAX_FINDINGS        = 12   # max new findings to store per run


# ── Load .env ────────────────────────────────────────────────────────────────

def _load_env():
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ── Seen URL tracking (deduplication) ────────────────────────────────────────

def _load_seen() -> set:
    if SCOUT_STATE.exists():
        try:
            state = json.loads(SCOUT_STATE.read_text(encoding="utf-8"))
            return set(state.get("seen_urls", []))
        except Exception:
            pass
    return set()


def _save_seen(seen: set) -> None:
    # Keep only last 2000 URLs to avoid unbounded growth
    seen_list = list(seen)[-2000:]
    SCOUT_STATE.write_text(
        json.dumps({"seen_urls": seen_list, "last_run": datetime.now().isoformat()}, indent=2),
        encoding="utf-8",
    )


def _url_key(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()


# ── HTTP session ──────────────────────────────────────────────────────────────

def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (research-bot; educational use) AppleWebKit/537.36"
    })
    adapter = HTTPAdapter(max_retries=2)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


# ── Search: Hacker News (Algolia) ─────────────────────────────────────────────

def search_hn(query: str, session: requests.Session) -> list[dict]:
    cutoff = int((datetime.now(timezone.utc) - timedelta(days=HN_MAX_AGE_DAYS)).timestamp())
    url = (
        f"https://hn.algolia.com/api/v1/search"
        f"?query={quote_plus(query)}"
        f"&tags=story"
        f"&hitsPerPage={RESULTS_PER_QUERY}"
        f"&numericFilters=created_at_i>{cutoff}"
    )
    try:
        resp = session.get(url, timeout=10)
        if resp.status_code != 200:
            return []
        hits = resp.json().get("hits", [])
        results = []
        for h in hits:
            item_url = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID','')}"
            results.append({
                "source": "HackerNews",
                "url": item_url,
                "title": h.get("title", ""),
                "snippet": h.get("story_text", "")[:300] if h.get("story_text") else "",
                "date": h.get("created_at", ""),
            })
        return results
    except Exception as e:
        print(f"  [Scout] HN search failed for '{query}': {e}")
        return []


# ── Search: Reddit ────────────────────────────────────────────────────────────

def search_reddit(query: str, session: requests.Session, subreddits: str = "") -> list[dict]:
    base = "https://www.reddit.com"
    endpoint = f"/search.json?q={quote_plus(query)}&sort=new&limit={RESULTS_PER_QUERY}&t=month"
    if subreddits:
        endpoint = f"/r/{subreddits}{endpoint}&restrict_sr=1"
    url = base + endpoint

    try:
        resp = session.get(url, timeout=10)
        if resp.status_code != 200:
            return []
        posts = resp.json().get("data", {}).get("children", [])
        results = []
        for p in posts:
            d = p.get("data", {})
            post_url = d.get("url", "")
            if not post_url:
                continue
            reddit_link = f"https://reddit.com{d.get('permalink', '')}"
            results.append({
                "source": "Reddit",
                "url": post_url if post_url.startswith("http") else reddit_link,
                "reddit_thread": reddit_link,
                "title": d.get("title", ""),
                "snippet": (d.get("selftext", "") or "")[:300],
                "date": datetime.fromtimestamp(d.get("created_utc", 0)).isoformat() if d.get("created_utc") else "",
            })
        return results
    except Exception as e:
        print(f"  [Scout] Reddit search failed for '{query}': {e}")
        return []


# ── Search: DuckDuckGo HTML ────────────────────────────────────────────────────

def search_ddg(query: str, session: requests.Session) -> list[dict]:
    """DuckDuckGo HTML scrape — no API key needed."""
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        resp = session.get(url, timeout=10)
        if resp.status_code != 200:
            return []

        results = []
        # Parse result links and titles from the HTML
        link_pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            re.DOTALL,
        )
        snippet_pattern = re.compile(
            r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
            re.DOTALL,
        )
        links = link_pattern.findall(resp.text)
        snippets = [re.sub(r"<[^>]+>", "", s) for _, s in snippet_pattern.findall(resp.text)]

        for i, (href, title_html) in enumerate(links[:RESULTS_PER_QUERY]):
            # DDG uses redirect URLs — extract the real URL
            real_url = href
            uddg_match = re.search(r"uddg=([^&]+)", href)
            if uddg_match:
                from urllib.parse import unquote
                real_url = unquote(uddg_match.group(1))

            title = re.sub(r"<[^>]+>", "", title_html).strip()
            snippet = snippets[i] if i < len(snippets) else ""

            results.append({
                "source": "Web",
                "url": real_url,
                "title": title,
                "snippet": snippet[:300],
                "date": "",
            })
        return results
    except Exception as e:
        print(f"  [Scout] DDG search failed for '{query}': {e}")
        return []


# ── GPT: generate search queries ──────────────────────────────────────────────

def generate_queries(context: str, api_key: str) -> list[str]:
    """Generate context-aware search queries from project memory."""
    system = """You are a research assistant for a Python video automation project.
Generate targeted web search queries to find NEW information that could affect this project.
Focus on: API changes, new model releases, pricing updates, deprecations, better alternatives,
known bugs, performance improvements, new tools, community discoveries.

Return ONLY a JSON array of query strings — no explanation, no markdown.
Max 8 queries. Each query 3–8 words. Diverse — cover different aspects."""

    user = f"""Project context — exact services and tools in use:
{context}

Generate specific search queries that would surface:
- New model releases or version bumps for the exact models listed (e.g. "fal.ai nano banana update", "kling v4", "grok video API")
- API breaking changes or deprecations (e.g. "fal.ai API changes 2026", "kie.ai GPT-5 deprecated")
- Pricing changes or billing issues (e.g. "fal.ai pricing 2026", "elevenlabs cost increase")
- Known bugs or community workarounds for the exact services listed
- Better alternatives discovered by the community (e.g. "fal.ai alternative 2026")
- Instagram Reels API or automation policy changes

Be SPECIFIC — name the actual service or model in each query. NOT generic Python/AI queries."""

    try:
        resp = requests.post(
            f"{KIE_AI_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "gpt-5-2",
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0.5,
            },
            timeout=30,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"[{resp.status_code}] {resp.text[:200]}")
        raw = resp.json()["choices"][0]["message"]["content"].strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        queries = json.loads(raw)
        if isinstance(queries, list):
            return [str(q) for q in queries[:MAX_QUERIES]]
    except Exception as e:
        print(f"  [Scout] Query generation failed: {e}")

    # Fallback hardcoded queries if GPT fails — all specific to services used
    return [
        "fal.ai API update 2026 new models",
        "kling video v3 v4 image-to-video release",
        "ElevenLabs TTS API v3 changes update",
        "Instagram Reels Graph API 2026 breaking changes",
        "grok xai image to video pricing update",
        "yt-dlp breaking changes YouTube update",
        "fal.ai billing pricing tier change",
        "nano banana 2 fal.ai image model update",
    ]


# ── GPT: evaluate novelty ─────────────────────────────────────────────────────

def evaluate_findings(results: list[dict], existing_knowledge: str, api_key: str) -> list[dict]:
    """Use GPT to cross-reference findings against existing knowledge and filter to genuinely new items."""
    if not results:
        return []

    findings_text = "\n\n".join(
        f"[{i+1}] SOURCE: {r['source']} | URL: {r['url']}\n"
        f"TITLE: {r['title']}\n"
        f"SNIPPET: {r['snippet']}"
        for i, r in enumerate(results)
    )

    system = """You are a knowledge curator for a Python video automation pipeline that uses:
fal.ai, Kling AI, Grok I2V, ElevenLabs TTS, kie.ai GPT-5.2, yt-dlp, ffmpeg, Notion API, Instagram Graph API.

You will receive web search findings and the project's existing knowledge.

KEEP a finding only if ALL of these are true:
1. It is about one of the SPECIFIC services/tools listed above (fal.ai, Kling, Grok, ElevenLabs, kie.ai, yt-dlp, ffmpeg, Notion, Instagram API, aiohttp)
2. It reveals something that could change how we use that service (new model, API change, pricing, bug, deprecation, better approach)
3. It is NOT already in the existing knowledge base

SKIP if: generic Python/AI news, unrelated tools, already known info, speculative/opinion, no direct impact.

Return ONLY a JSON array of kept findings. Each object:
{
  "url": "<original URL>",
  "source": "<HackerNews|Reddit|Web>",
  "title": "<original title>",
  "note": "<one sentence: exactly what changed or what action might be needed — name the service and version>",
  "category": "<API_CHANGE|NEW_MODEL|PRICING|DEPRECATION|BUG_FIX|BETTER_TOOL|WORKFLOW|OTHER>"
}

Be very selective. Return [] if nothing qualifies. Max 6 per call."""

    user = f"""EXISTING KNOWLEDGE (what we already know):
{existing_knowledge[:6000]}

NEW FINDINGS TO EVALUATE:
{findings_text}

Filter to only the genuinely new or contradictory findings."""

    try:
        resp = requests.post(
            f"{KIE_AI_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "gpt-5-2",
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0.2,
            },
            timeout=60,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"[{resp.status_code}] {resp.text[:200]}")
        data = resp.json()
        if "choices" not in data:
            raise RuntimeError(f"No choices: {data}")
        raw = data["choices"][0]["message"]["content"].strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        # Handle GPT sometimes returning wrapped object instead of array
        if raw.startswith("{"):
            parsed = json.loads(raw)
            validated = parsed.get("findings") or parsed.get("results") or parsed.get("kept") or []
        else:
            validated = json.loads(raw)
        if isinstance(validated, list):
            return validated
    except Exception as e:
        print(f"  [Scout] Evaluation failed: {e}")

    return []


# ── Memory: read existing knowledge ──────────────────────────────────────────

def _load_existing_knowledge() -> str:
    parts = []
    for path in [LONGTERM_MEMORY, RECENT_MEMORY]:
        if path.exists():
            parts.append(path.read_text(encoding="utf-8"))
    return "\n\n---\n\n".join(parts)


def _build_project_context() -> str:
    """Explicit list of all services/tools used — drives specific search queries."""
    return """
Project: Python async pipeline that generates Instagram Reels videos daily.

EXACT SERVICES AND MODELS IN USE — search for updates on each:
- fal.ai — image/video/TTS/caption API. Models: fal-ai/nano-banana-2 (images), fal-ai/kling-video/v3/pro (video), xai/grok-imagine-video/image-to-video (video), fal-ai/elevenlabs/tts/eleven-v3 (TTS), fal-ai/workflow-utilities/auto-subtitle (captions)
- kie.ai — GPT-5.2 API proxy (https://api.kie.ai/gpt-5-2/v1)
- Kling AI video generation — v3 Pro, image-to-video
- Grok (xAI) image-to-video — flexible 1-15s duration
- ElevenLabs TTS v3 — voices: Rachel, Charlotte
- yt-dlp — YouTube audio download + MP3 conversion
- ffmpeg — local video/audio processing
- Notion API — logging
- Instagram Graph API — posting Reels
- Python aiohttp — async HTTP client
- imageio-ffmpeg — ffmpeg Python wrapper

CURRENT KNOWN ISSUES:
- fal.ai account balance exhausted (403 error)
- Neue Montreal font not available on fal.ai servers

Search for: new model versions, API changes, pricing changes, new competitors, deprecations,
better alternatives, community bugs/fixes, announcements from these specific companies.
"""


# ── Memory: append to new_learnings section ───────────────────────────────────

def _ensure_learnings_section(content: str) -> str:
    """Add the New Learnings section if it doesn't exist."""
    if "## New Learnings (Staging)" not in content:
        content = content.rstrip() + "\n\n## New Learnings (Staging)\n\n<!-- Auto-populated by scripts/research_scout.py. Promoted weekly by scripts/promote_learnings.py -->\n\n_No findings yet._\n"
    return content


def append_findings_to_memory(findings: list[dict]) -> int:
    """Append validated findings to the New Learnings section. Returns count added."""
    if not findings:
        return 0

    content = LONGTERM_MEMORY.read_text(encoding="utf-8") if LONGTERM_MEMORY.exists() else ""
    content = _ensure_learnings_section(content)

    # Remove placeholder text if present
    content = content.replace("_No findings yet._\n", "")

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    new_lines = []
    for f in findings:
        url      = f.get("url", "")
        source   = f.get("source", "Web")
        note     = f.get("note", "").replace("\n", " ").strip()
        category = f.get("category", "OTHER")
        title    = f.get("title", "")[:80]
        new_lines.append(
            f"- `{now}` [{source}] [{category}] [{title}]({url})  \n"
            f"  → {note}"
        )

    # Insert after the section header comment
    insert_after = "<!-- Auto-populated by scripts/research_scout.py. Promoted weekly by scripts/promote_learnings.py -->"
    if insert_after in content:
        addition = "\n" + "\n\n".join(new_lines) + "\n"
        content = content.replace(insert_after, insert_after + addition)
    else:
        content = content.rstrip() + "\n\n" + "\n\n".join(new_lines) + "\n"

    LONGTERM_MEMORY.write_text(content, encoding="utf-8")
    return len(findings)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print(f"[Scout] Research run started — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    _load_env()

    api_key = os.getenv("KIE_AI_API_KEY")
    if not api_key:
        print("[Scout] ERROR: KIE_AI_API_KEY not set")
        sys.exit(1)

    seen = _load_seen()
    project_context = _build_project_context()
    existing_knowledge = _load_existing_knowledge()

    # Step 1: Generate search queries
    print("[Scout] Generating search queries...")
    queries = generate_queries(project_context, api_key)
    print(f"[Scout] Queries: {queries}")

    # Step 2: Search all sources
    sess = _session()
    all_results: list[dict] = []
    new_count = 0

    for query in queries:
        print(f"[Scout] Searching: '{query}'")

        for fn, kwargs in [
            (search_hn,     {"query": query, "session": sess}),
            (search_reddit, {"query": query, "session": sess}),
            (search_ddg,    {"query": query, "session": sess}),
        ]:
            results = fn(**kwargs)
            for r in results:
                key = _url_key(r["url"])
                if key not in seen and r["url"] and r["title"]:
                    seen.add(key)
                    all_results.append(r)
                    new_count += 1
            time.sleep(REQUEST_DELAY)

        if len(all_results) >= MAX_FINDINGS * 3:
            break  # have enough material to evaluate

    print(f"[Scout] Collected {new_count} new (unseen) results across all sources")

    if not all_results:
        print("[Scout] No new results found. Memory unchanged.")
        _save_seen(seen)
        return

    # Step 3: GPT evaluates novelty in batches of 15
    validated: list[dict] = []
    batch_size = 15
    for i in range(0, len(all_results), batch_size):
        batch = all_results[i:i + batch_size]
        print(f"[Scout] Evaluating batch {i//batch_size + 1} ({len(batch)} items)...")
        batch_validated = evaluate_findings(batch, existing_knowledge, api_key)
        validated.extend(batch_validated)
        time.sleep(1)
        if len(validated) >= MAX_FINDINGS:
            break

    validated = validated[:MAX_FINDINGS]
    print(f"[Scout] Validated {len(validated)} genuinely new findings")

    # Step 4: Append to memory
    added = append_findings_to_memory(validated)
    _save_seen(seen)

    print(f"[Scout] Added {added} findings to long-term-memory.md -> New Learnings section")
    print(f"[Scout] Run complete — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    if validated:
        print("\n[Scout] New findings summary:")
        for f in validated:
            print(f"  [{f.get('category','?')}] {f.get('note','')[:100]}")
            print(f"    {f.get('url','')[:80]}")


if __name__ == "__main__":
    main()
