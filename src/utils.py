"""
Shared utilities: logging, retry logic, async polling.
"""

import asyncio
import functools
import io
import sys
from datetime import datetime

# Force UTF-8 output on Windows to avoid cp1252 encoding errors
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


# ── Logging ──────────────────────────────────────────────────────────────────

def log(message: str, level: str = "INFO") -> None:
    """Print a timestamped log line to stdout."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [{level}] {message}", flush=True)


def log_error(message: str) -> None:
    log(message, level="ERROR")


def log_warn(message: str) -> None:
    log(message, level="WARN")


# ── Retry decorator ───────────────────────────────────────────────────────────

def retry_async(retries: int = 3, delay: float = 5.0):
    """
    Decorator: retry an async function up to `retries` times with `delay` seconds between attempts.
    Raises the last exception if all attempts fail.
    """
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(1, retries + 1):
                try:
                    return await func(*args, **kwargs)
                except Exception as exc:
                    last_exc = exc
                    if attempt < retries:
                        log_warn(
                            f"{func.__name__} failed (attempt {attempt}/{retries}): {exc}. "
                            f"Retrying in {delay}s..."
                        )
                        await asyncio.sleep(delay)
                    else:
                        log_error(
                            f"{func.__name__} failed after {retries} attempts: {exc}"
                        )
            raise last_exc
        return wrapper
    return decorator


# ── Async polling ─────────────────────────────────────────────────────────────

async def poll_until_done(
    check_fn,
    poll_interval: float = 15.0,
    timeout: float = 300.0,
    label: str = "job",
) -> any:
    """
    Repeatedly call `check_fn()` (an async callable) every `poll_interval` seconds
    until it returns a non-None result or `timeout` seconds have elapsed.

    `check_fn` should return:
      - None / falsy  → still in progress, keep polling
      - any truthy    → done, return the value

    Raises TimeoutError if timeout is reached.
    """
    elapsed = 0.0
    while elapsed < timeout:
        result = await check_fn()
        if result:
            return result
        log(f"[Poll] {label} still processing... ({int(elapsed)}s elapsed)")
        await asyncio.sleep(poll_interval)
        elapsed += poll_interval

    raise TimeoutError(
        f"[Poll] {label} did not complete within {int(timeout)}s."
    )
