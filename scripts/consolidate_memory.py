"""
Memory consolidation script.

Reads the last 24hrs of Claude Code conversation logs from ~/.claude,
extracts decisions, preferences, errors, and code changes, then:
  - Updates memory/recent-memory.md  (rolling 48hr context)
  - Updates memory/project-memory.md (current project state)
  - Promotes important facts to memory/long-term-memory.md

Run manually:   python scripts/consolidate_memory.py
Run via skill:  /consolidate-memory  (in Claude Code)
Scheduled:      nightly at 02:00 via Windows Task Scheduler
"""

import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

# ── Config ────────────────────────────────────────────────────────────────────

PROJECT_ROOT   = Path(__file__).parent.parent
MEMORY_DIR     = PROJECT_ROOT / "memory"
CLAUDE_DIR     = Path.home() / ".claude" / "projects" / "c--Users-boban-video-automation"

RECENT_MEMORY  = MEMORY_DIR / "recent-memory.md"
LONGTERM_MEMORY = MEMORY_DIR / "long-term-memory.md"
PROJECT_MEMORY = MEMORY_DIR / "project-memory.md"

# Kie AI for summarisation (already set up in project)
KIE_AI_API_KEY  = os.getenv("KIE_AI_API_KEY")
KIE_AI_BASE_URL = "https://api.kie.ai/gpt-5-2/v1"

LOOKBACK_HOURS = 24   # how far back to read
MAX_TEXT_CHARS = 20000  # cap on raw text sent to GPT (kie.ai token limit)


# ── Load .env ────────────────────────────────────────────────────────────────

def _load_env():
    env_path = PROJECT_ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    global KIE_AI_API_KEY
    KIE_AI_API_KEY = os.getenv("KIE_AI_API_KEY")


# ── JSONL parsing ─────────────────────────────────────────────────────────────

def _read_recent_logs(hours: int = LOOKBACK_HOURS) -> str:
    """
    Read all JSONL files from the Claude project dir.
    Return raw concatenated user + assistant text from the last `hours` hours.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    all_text = []

    if not CLAUDE_DIR.exists():
        print(f"[Memory] Claude dir not found: {CLAUDE_DIR}")
        return ""

    jsonl_files = sorted(CLAUDE_DIR.glob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
    print(f"[Memory] Found {len(jsonl_files)} JSONL files in {CLAUDE_DIR}")

    for jsonl_file in jsonl_files:
        mtime = datetime.fromtimestamp(jsonl_file.stat().st_mtime, tz=timezone.utc)
        if mtime < cutoff:
            continue  # file itself is too old

        lines = jsonl_file.read_text(encoding="utf-8", errors="replace").strip().split("\n")
        for raw_line in lines:
            try:
                obj = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            # Parse timestamp
            ts_str = obj.get("timestamp")
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                    if ts < cutoff:
                        continue
                except Exception:
                    pass

            # Extract user messages
            if obj.get("type") == "user":
                msg = obj.get("message", {})
                for part in msg.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "text":
                        text = part["text"].strip()
                        if text and not text.startswith("<"):
                            all_text.append(f"USER: {text}")

            # Extract assistant text responses (not tool calls)
            elif obj.get("type") in (None, "assistant"):
                msg = obj.get("message", {})
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    for part in msg.get("content", []):
                        if isinstance(part, dict) and part.get("type") == "text":
                            text = part["text"].strip()
                            if text and len(text) > 30:
                                all_text.append(f"ASSISTANT: {text[:600]}")

    combined = "\n\n".join(all_text)
    print(f"[Memory] Extracted {len(combined)} chars from logs")
    return combined[:MAX_TEXT_CHARS]


# ── GPT summarisation ─────────────────────────────────────────────────────────

def _call_gpt(system_prompt: str, user_content: str) -> str:
    """Call GPT-5.2 via Kie AI. Returns the response string."""
    if not KIE_AI_API_KEY:
        raise RuntimeError("[Memory] KIE_AI_API_KEY not set — cannot call GPT")

    resp = requests.post(
        f"{KIE_AI_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {KIE_AI_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": "gpt-5-2",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0.3,
        },
        timeout=120,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"[Memory] GPT call failed [{resp.status_code}]: {resp.text[:300]}")

    data = resp.json()
    if "choices" not in data:
        raise RuntimeError(f"[Memory] GPT response missing 'choices': {str(data)[:300]}")

    return data["choices"][0]["message"]["content"].strip()


# ── Recent memory update ───────────────────────────────────────────────────────

RECENT_SYSTEM = """You are a memory consolidation assistant for a software project.
You will receive raw conversation logs (USER/ASSISTANT format) from the last 24hrs.
Extract and summarise the following into clean markdown sections:

1. RECENT DECISIONS — what was decided (approach, architecture, options rejected)
2. RECENT CODE CHANGES — which files were changed and what was fixed/added
3. RECENT ERRORS & FIXES — errors encountered and how they were resolved
4. OPEN QUESTIONS — things raised but not yet resolved or answered
5. LAST RUN RESULTS — most recent pipeline run: topic, outcome, errors, video path

Write in concise bullet points. Be specific — name exact files, exact errors, exact decisions.
If nothing relevant in a category, write "_Nothing in last 24hrs._"
Format each section with a ## heading exactly as listed above.
"""


def update_recent_memory(raw_logs: str) -> None:
    if not raw_logs.strip():
        print("[Memory] No log content to process for recent memory.")
        return

    print("[Memory] Summarising recent memory with GPT...")
    summary = _call_gpt(RECENT_SYSTEM, f"Conversation logs from last 24hrs:\n\n{raw_logs}")

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = f"""---
updated: {now}
window: 48 hours
---

# Recent Memory — Rolling 48hr Context

> Auto-populated by `scripts/consolidate_memory.py` on {now}.
> Run `/consolidate-memory` to refresh manually.

{summary}
"""
    RECENT_MEMORY.write_text(content, encoding="utf-8")
    print(f"[Memory] recent-memory.md updated.")


# ── Project memory update ──────────────────────────────────────────────────────

PROJECT_SYSTEM = """You are a memory consolidation assistant for a Python video automation project.
You will receive conversation logs. Extract:

1. CURRENT STATUS — is the pipeline working? what's the current blocker if any?
2. LAST SUCCESSFUL RUN — date, topic, what completed, what failed
3. ACTIVE CODE STATE — list of fixes/features currently implemented (use checkboxes)
4. WHAT NEEDS TO HAPPEN NEXT — the 2–4 most important next steps
5. PENDING FEATURES — things discussed but not yet built

Be specific. Use the exact topic names, error messages, file paths from the logs.
If you can't determine something, write "Unknown — check manually."
Format each section with a ## heading exactly as listed above.
"""


def update_project_memory(raw_logs: str) -> None:
    if not raw_logs.strip():
        print("[Memory] No log content to process for project memory.")
        return

    # Read existing project memory to give GPT context
    existing = PROJECT_MEMORY.read_text(encoding="utf-8") if PROJECT_MEMORY.exists() else ""
    # Keep recent logs within budget, leaving room for existing memory
    log_budget = MAX_TEXT_CHARS - min(len(existing), 3000)
    combined = f"EXISTING PROJECT MEMORY:\n{existing[:3000]}\n\nRECENT LOGS:\n{raw_logs[:log_budget]}"

    print("[Memory] Updating project memory with GPT...")
    summary = _call_gpt(PROJECT_SYSTEM, combined)

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    content = f"""---
updated: {now}
---

# Project Memory — Active State

> Updated by `scripts/consolidate_memory.py` on {now}.

{summary}
"""
    PROJECT_MEMORY.write_text(content, encoding="utf-8")
    print(f"[Memory] project-memory.md updated.")


# ── Long-term promotion ────────────────────────────────────────────────────────

LONGTERM_SYSTEM = """You are a memory consolidation assistant. You will receive:
1. The current long-term memory file
2. The newly updated recent memory

Your job: identify any facts from recent memory that should be PROMOTED to long-term memory.
A fact should be promoted if it is:
- A permanent decision (will not change)
- A pattern the user has confirmed or corrected multiple times
- A technical fact about the project architecture
- A resolved bug with a specific root cause

Return ONLY the updated long-term memory file — the full file content, not a diff.
Preserve all existing long-term memory. Add new entries under the appropriate sections.
If nothing needs to be promoted, return the existing long-term memory unchanged.
"""


def promote_to_longterm(recent_content: str) -> None:
    existing_longterm = LONGTERM_MEMORY.read_text(encoding="utf-8") if LONGTERM_MEMORY.exists() else ""
    if not recent_content.strip():
        print("[Memory] Skipping long-term promotion — no recent content.")
        return

    prompt = f"LONG-TERM MEMORY:\n{existing_longterm}\n\nRECENT MEMORY:\n{recent_content}"
    print("[Memory] Checking for long-term promotions with GPT...")
    updated = _call_gpt(LONGTERM_SYSTEM, prompt[:MAX_TEXT_CHARS])

    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    # Ensure the updated header is correct
    if not updated.startswith("---"):
        updated = f"---\nupdated: {now}\n---\n\n{updated}"

    LONGTERM_MEMORY.write_text(updated, encoding="utf-8")
    print(f"[Memory] long-term-memory.md updated (promotions applied).")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print(f"[Memory] Consolidation started — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    _load_env()

    if not KIE_AI_API_KEY:
        print("[Memory] ERROR: KIE_AI_API_KEY not found in environment or .env")
        sys.exit(1)

    # Read raw logs
    raw_logs = _read_recent_logs(hours=LOOKBACK_HOURS)

    if not raw_logs.strip():
        print("[Memory] No conversation activity in the last 24hrs. Memory unchanged.")
        sys.exit(0)

    # Update recent and project memory
    update_recent_memory(raw_logs)
    update_project_memory(raw_logs)

    # Promote to long-term
    recent_content = RECENT_MEMORY.read_text(encoding="utf-8") if RECENT_MEMORY.exists() else ""
    promote_to_longterm(recent_content)

    print(f"[Memory] Consolidation complete — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")


if __name__ == "__main__":
    main()
