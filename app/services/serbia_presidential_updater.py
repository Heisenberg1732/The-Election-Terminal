"""Recurring refresh for app/static/data/serbia_presidential_results.json (see
ingestion/build_serbia_presidential_results.py). Hourly while no presidential
count exists (it checks whether RIK has added the election to its results
service), every two minutes while a count is in progress -- one refresh is up to
~190 requests to RIK, so not faster.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_serbia_presidential_results import main as build_and_write

logger = logging.getLogger(__name__)

IDLE_INTERVAL = timedelta(hours=1)
COUNTING_INTERVAL = timedelta(minutes=2)


async def run_forever() -> None:
    while True:
        interval = IDLE_INTERVAL
        try:
            in_progress = await asyncio.to_thread(build_and_write)
            if in_progress:
                interval = COUNTING_INTERVAL
        except Exception:
            logger.exception("Serbia presidential results refresh failed")
        await asyncio.sleep(interval.total_seconds())
