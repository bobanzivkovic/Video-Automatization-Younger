"""
Daily scheduler — runs the pipeline every day at 9:00 AM.

Usage:
    python scheduler.py

Keep this process running (e.g. via a terminal, screen session, or Windows Task Scheduler).
The pipeline runs automatically at 9 AM and then waits until the next day.
"""

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

import schedule

import config  # loads .env and validates keys
from utils import log, log_error
from main import run_pipeline

RUN_TIME = "09:00"   # 24h format, local system time


def _run_now():
    """Synchronous wrapper called by schedule — runs the async pipeline."""
    log(f"\n{'=' * 60}")
    log(f"SCHEDULED RUN TRIGGERED — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"{'=' * 60}")
    try:
        asyncio.run(run_pipeline())
    except Exception as exc:
        log_error(f"Unhandled error in scheduled run: {exc}")


def main():
    log(f"Scheduler started. Pipeline will run daily at {RUN_TIME} (local time).")
    log(f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log("Press Ctrl+C to stop.\n")

    schedule.every().day.at(RUN_TIME).do(_run_now)

    while True:
        schedule.run_pending()
        next_run = schedule.next_run()
        if next_run:
            delta = next_run - datetime.now()
            hours, remainder = divmod(int(delta.total_seconds()), 3600)
            minutes = remainder // 60
            log(f"Waiting... next run in {hours}h {minutes}m  "
                f"(at {next_run.strftime('%Y-%m-%d %H:%M:%S')})")
        time.sleep(60)   # check every minute


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\nScheduler stopped.")
