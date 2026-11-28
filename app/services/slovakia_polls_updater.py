"""Recurring refresh for app/static/data/slovakia_polls.json and slovakia_parties.json (see ingestion/build_slovakia_polls.py
and build_slovakia_parties.py): new polls appear roughly weekly-to-daily, so the polls rebuild every 4 hours; the
polled parties and their leaders change rarely, so they rebuild every 24 hours. A failed refresh keeps the last
good file (builders refuse to overwrite with empty/partial data) and is retried next cycle. Builds run in a
worker thread, not on the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_slovakia_parties, build_slovakia_polls

logger = logging.getLogger(__name__)

POLLS_INTERVAL = timedelta(hours=4)
PARTIES_EVERY_N_CYCLES = 6  # 6 x 4h = 24h


async def run_forever() -> None:
    cycle = 0
    while True:
        try:
            if cycle % PARTIES_EVERY_N_CYCLES == 0:
                await asyncio.to_thread(build_slovakia_parties.main)
        except Exception:
            logger.exception("Slovakia parties refresh failed")
        try:
            await asyncio.to_thread(build_slovakia_polls.main)
        except Exception:
            logger.exception("Slovakia polls refresh failed")
        cycle += 1
        await asyncio.sleep(POLLS_INTERVAL.total_seconds())
