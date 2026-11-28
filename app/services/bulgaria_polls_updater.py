"""Recurring refresh for app/static/data/bulgaria_polls.json and bulgaria_candidates.json (see ingestion/build_bulgaria_president.py):
rebuilt every 4 hours until the presidential election (25 October 2026, runoff 1 November). A failed refresh keeps the last good
files (the builder refuses to overwrite with empty/partial data) and is retried next cycle. The build runs in a worker thread,
not on the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_bulgaria_president

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=4)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_bulgaria_president.main)
        except Exception:
            logger.exception("Bulgaria presidential polls refresh failed")
        await asyncio.sleep(INTERVAL.total_seconds())
