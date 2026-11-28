"""Recurring low-frequency refresh for app/static/data/us_senate_balance.json
(see ingestion/build_us_senate_balance.py's own module docstring) -- the
same self-rescheduling asyncio.create_task pattern as live_updater.py/
sweden_updater.py, but at a real, deliberately slow cadence: the data
this refreshes (the CURRENT, pre-2026 Senate composition) changes only
on a real resignation, death, appointment, or party switch -- genuinely
rare events, not something worth polling Wikipedia every few minutes
for the way an actual live election-night count is (see russia_duma_
updater.py/israel_updater.py for that faster real cadence instead).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_us_senate_balance import build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=12)


async def run_forever() -> None:
    while True:
        try:
            # Same sync-fetch-inside-an-async-loop convention already used
            # by israel_updater.py/kazakhstan's own build step (both built
            # on the same synchronous fetch_wikitext) -- briefly blocking
            # the event loop for one real HTTP round-trip every 12 real
            # hours is an accepted tradeoff already made elsewhere in this
            # app, not something newly introduced here.
            build_and_write()
        except Exception:
            logger.exception("US Senate balance refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
