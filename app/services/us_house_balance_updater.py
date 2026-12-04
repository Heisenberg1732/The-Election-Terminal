"""Recurring low-frequency refresh for app/static/data/us_house_balance.json
(see ingestion/build_us_house_balance.py's own module docstring) -- same
real self-rescheduling, deliberately slow (12h) cadence as us_senate_
balance_updater.py's own, for the same real reason: the current House
composition this refreshes changes only on a real resignation, death,
expulsion, or party switch -- genuinely rare, not worth polling
Wikipedia every few minutes the way an actual live election-night count
would be.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_us_house_balance import build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=12)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_and_write)      # off the event loop: its synchronous fetch would hold up every request
        except Exception:
            logger.exception("US House balance refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
