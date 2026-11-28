"""Recurring refresh for app/static/data/leg_<key>_polls.json (Finland, Mexico -- see ingestion/build_legislature_polls.py) and the parties/leaders files
(ingestion/build_legislature_parties.py). New polls appear every few days, so polls rebuild every 6 hours; the outgoing-parliament parties and their leaders
rebuild every 24 hours. A failed refresh keeps the last good file (the builders refuse to overwrite with nothing) and is retried next cycle. Builds run in
a worker thread, not on the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_legislature_parties, build_legislature_polls

logger = logging.getLogger(__name__)

POLLS_INTERVAL = timedelta(hours=6)
PARTIES_EVERY_N_CYCLES = 4   # 4 x 6h = 24h


async def run_forever() -> None:
    cycle = 0
    while True:
        if cycle % PARTIES_EVERY_N_CYCLES == 0:
            try:
                await asyncio.to_thread(build_legislature_parties.main_all)
            except Exception:
                logger.exception("Legislature parties refresh failed")
        try:
            await asyncio.to_thread(build_legislature_polls.main)
        except Exception:
            logger.exception("Legislature polls refresh failed")
        cycle += 1
        await asyncio.sleep(POLLS_INTERVAL.total_seconds())
