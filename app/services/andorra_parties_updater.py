"""Recurring refresh for app/static/data/andorra_parties.json (see ingestion/build_andorra_parties.py): the parties and their leaders on
Wikipedia's article for Andorra's 2027 General Council election change rarely, so the file is rebuilt every 24 hours. A failed refresh keeps
the last good file (the builder refuses to overwrite with partial data) and is retried next cycle. The build runs in a worker thread, not on
the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_andorra_parties

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=24)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_andorra_parties.main)
        except Exception:
            logger.exception("Andorra parties refresh failed")
        await asyncio.sleep(INTERVAL.total_seconds())
