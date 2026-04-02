"""
Weekly learning promotion script.

Reads the ## New Learnings (Staging) section from long-term-memory.md,
has GPT review each finding for stability and importance, then:
  - Promotes confirmed patterns into the appropriate permanent sections
  - Clears the staging section

Scheduled: every Sunday at 03:00 via Windows Task Scheduler
Run manually: python scripts/promote_learnings.py
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

# ── Config ────────────────────────────────────────────────────────────────────

PROJECT_ROOT    = Path(__file__).parent.parent
MEMORY_DIR      = PROJECT_ROOT / "memory"
LONGTERM_MEMORY = MEMORY_DIR / "long-term-memory.md"
PROJECT_MEMORY  = MEMORY_DIR / "project-memory.md"

KIE_AI_BASE_URL = "https://api.kie.ai/gpt-5-2/v1"


# ── Load .env ────────────────────────────────────────────────────────────────

def _load_env():
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ── Parse staging section ──────────────────────────────────────────────────────

def _extract_staging(content: str) -> tuple[str, str, str]:
    """
    Returns (before_staging, staging_body, after_staging).
    staging_body is everything between the section header comment and the next ## heading.
    """
    pattern = re.compile(
        r"(.*?## New Learnings \(Staging\)\s*\n.*?<!--.*?-->\s*\n)"  # before + header
        r"(.*?)"                                                        # staging body
        r"(\Z|(?=\n## ))",                                             # until next section or end
        re.DOTALL,
    )
    m = pattern.search(content)
    if not m:
        return content, "", ""
    return m.group(1), m.group(2).strip(), m.group(3)


# ── GPT: promote learnings ────────────────────────────────────────────────────

PROMOTE_SYSTEM = """You are a knowledge curator for a Python video automation engineering project.

You will receive:
1. The current long-term memory (the stable knowledge base)
2. A list of staged new learnings (recent web research findings)

Your job: for each staged learning, decide:
- PROMOTE: it's confirmed, stable, and should be added to the permanent knowledge base
- DISCARD: it's speculative, outdated, irrelevant, or already covered

For PROMOTED items: write the exact text to add to the appropriate section.

Return a JSON object:
{
  "promotions": [
    {
      "section": "<exact section name to add to, e.g. 'Resolved Decisions', 'Critical Technical Facts', 'Known External Service Issues', 'Project Architecture Facts'>",
      "text": "<the exact markdown bullet or table row to add>",
      "source_note": "<original finding summary>"
    }
  ],
  "discard_count": <number of discarded items>,
  "summary": "<1-2 sentence summary of what was promoted and why>"
}

Only promote findings that are clearly confirmed and useful. When in doubt, discard."""


def promote_with_gpt(staging_body: str, longterm_content: str, api_key: str) -> dict:
    if not staging_body.strip():
        return {"promotions": [], "discard_count": 0, "summary": "Staging was empty."}

    user_content = f"""CURRENT LONG-TERM MEMORY:
{longterm_content[:8000]}

STAGED LEARNINGS TO REVIEW:
{staging_body[:4000]}

Review each staged finding. Promote confirmed, stable, useful ones. Discard the rest."""

    try:
        resp = requests.post(
            f"{KIE_AI_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "gpt-5-2",
                "messages": [
                    {"role": "system", "content": PROMOTE_SYSTEM},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
            },
            timeout=90,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"[{resp.status_code}] {resp.text[:200]}")

        data = resp.json()
        if "choices" not in data:
            raise RuntimeError(f"No choices in response: {data}")

        raw = data["choices"][0]["message"]["content"].strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        return json.loads(raw)

    except Exception as e:
        print(f"[Promote] GPT call failed: {e}")
        return {"promotions": [], "discard_count": 0, "summary": f"GPT call failed: {e}"}


# ── Apply promotions to long-term memory ──────────────────────────────────────

def apply_promotions(result: dict, content: str) -> str:
    """Insert promoted items into the appropriate sections of long-term memory."""
    for promo in result.get("promotions", []):
        section = promo.get("section", "")
        text    = promo.get("text", "").strip()
        if not section or not text:
            continue

        # Find the section heading
        section_pattern = re.compile(
            r"(## " + re.escape(section) + r".*?\n)(.*?)(\n## |\Z)",
            re.DOTALL,
        )
        m = section_pattern.search(content)
        if m:
            # Append to the end of the section's content
            section_end = m.start(3)
            insert_text = f"\n{text}"
            content = content[:section_end] + insert_text + content[section_end:]
            print(f"  [Promote] Added to '{section}': {text[:80]}")
        else:
            # Section not found — append to end of file before New Learnings
            insert_before = "## New Learnings (Staging)"
            if insert_before in content:
                new_section = f"\n## {section}\n{text}\n\n"
                content = content.replace(insert_before, new_section + insert_before)
                print(f"  [Promote] Created new section '{section}' with: {text[:80]}")

    return content


def clear_staging_section(content: str) -> str:
    """Replace staging body with cleared placeholder."""
    before, staging_body, after = _extract_staging(content)
    if not staging_body:
        return content
    now = datetime.now().strftime("%Y-%m-%d")
    cleared_note = f"\n_Cleared {now} — {len(staging_body.splitlines())} lines promoted or discarded._\n"
    return before + cleared_note + after


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print(f"[Promote] Weekly promotion started — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    _load_env()

    api_key = os.getenv("KIE_AI_API_KEY")
    if not api_key:
        print("[Promote] ERROR: KIE_AI_API_KEY not set")
        sys.exit(1)

    if not LONGTERM_MEMORY.exists():
        print("[Promote] long-term-memory.md not found — nothing to promote")
        sys.exit(0)

    content = LONGTERM_MEMORY.read_text(encoding="utf-8")
    _, staging_body, _ = _extract_staging(content)

    if not staging_body or staging_body.startswith("_No findings") or staging_body.startswith("_Cleared"):
        print("[Promote] Staging section is empty — nothing to promote")
        sys.exit(0)

    staged_lines = [l for l in staging_body.splitlines() if l.strip() and not l.startswith("_")]
    print(f"[Promote] Found {len(staged_lines)} lines in staging to review")

    # GPT review
    result = promote_with_gpt(staging_body, content, api_key)
    promotions = result.get("promotions", [])
    discards   = result.get("discard_count", 0)
    summary    = result.get("summary", "")

    print(f"[Promote] GPT decision: {len(promotions)} promoted, {discards} discarded")
    print(f"[Promote] Summary: {summary}")

    # Apply promotions
    if promotions:
        content = apply_promotions(result, content)

    # Clear staging
    content = clear_staging_section(content)

    # Update timestamp
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = re.sub(r"^updated: .*$", f"updated: {now}", content, flags=re.MULTILINE, count=1)

    LONGTERM_MEMORY.write_text(content, encoding="utf-8")
    print(f"[Promote] long-term-memory.md updated — staging cleared")
    print(f"[Promote] Complete — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")


if __name__ == "__main__":
    main()
