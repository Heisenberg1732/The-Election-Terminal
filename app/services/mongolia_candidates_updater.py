"""Recurring refresh for app/static/data/mongolia_candidates.json (see ingestion/build_mongolia_candidates.py): the people listed as interested in running on
Wikipedia's article for Mongolia's next presidential election change rarely, so the file is rebuilt every 24 hours. A failed refresh keeps
the last good file (the builder refuses to overwrite with no candidates) and is retried next cycle. The build runs in a worker thread, not on
the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_mongolia_candidates

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=24)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_mongolia_candidates.main)
        except Exception:
            logger.exception("Mongolia candidates refresh failed")
        await asyncio.sleep(INTERVAL.total_seconds())
