"""Recurring refresh for app/static/data/brazil_polls.json (see
ingestion/build_brazil_polls.py's own module docstring) -- a 2-hour
cadence, faster than us_house_balance_updater.py's own 12h (this data
genuinely changes roughly daily during an active campaign, as new real
polls get published and Wikipedia's own editors add them), slower than a
live election-night count (nothing here is counted in real time; a poll
release is a discrete, infrequent event, not a running tally).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_brazil_polls import main as build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=2)


async def run_forever() -> None:
    while True:
        try:
            build_and_write()
        except Exception:
            logger.exception("Brazil polls refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
