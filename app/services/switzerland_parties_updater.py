"""Recurring refresh for app/static/data/switzerland_parties.json (see ingestion/build_switzerland_parties.py): the parties and their leaders on
Wikipedia's party articles change rarely, so the file is rebuilt every 24 hours. A failed refresh keeps
the last good file (the builder refuses to overwrite with partial data) and is retried next cycle. The build runs in a worker thread, not on
the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_switzerland_parties

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=24)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_switzerland_parties.main)
        except Exception:
            logger.exception("Switzerland parties refresh failed")
        await asyncio.sleep(INTERVAL.total_seconds())
