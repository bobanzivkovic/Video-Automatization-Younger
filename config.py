"""
Configuration loader. Import this at the top of any module that needs env vars.
Loads .env automatically when imported.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from project root
_ENV_PATH = Path(__file__).parent / ".env"
load_dotenv(_ENV_PATH)

# ── Validate required keys on import ─────────────────────────────────────────

REQUIRED_KEYS = [
    "KIE_AI_API_KEY",
    "FAL_AI_API_KEY",
]

# Optional — only required if SKIP_NOTION is not set to "true"
SKIP_NOTION = os.getenv("SKIP_NOTION", "false").lower() == "true"
if not SKIP_NOTION:
    _notion_keys = [k for k in ["NOTION_API_KEY", "NOTION_DATABASE_ID"] if not os.getenv(k)]
    if _notion_keys:
        raise EnvironmentError(
            f"Missing Notion keys: {', '.join(_notion_keys)}\n"
            f"Set SKIP_NOTION=true in .env to skip Notion, or add the missing keys."
        )

_missing = [k for k in REQUIRED_KEYS if not os.getenv(k)]
if _missing:
    raise EnvironmentError(
        f"Missing required environment variables: {', '.join(_missing)}\n"
        f"Check your .env file at: {_ENV_PATH}"
    )
