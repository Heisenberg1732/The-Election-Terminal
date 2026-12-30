"""Recurring refresh for app/static/data/serbia_presidential_results.json (see
ingestion/build_serbia_presidential_results.py). Hourly while no presidential
count exists (it checks whether RIK has added the election to its results
service and what it has decided about the ballot); every two minutes from
midnight on election day (27 December 2026; polls open 07:00 and close 20:00
Belgrade time) through the next day, and while a count is in progress -- one
refresh is up to ~190 requests to RIK, so not faster. A failed refresh does
not lengthen the wait on election day: the first station can post at any
minute after 20:00.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from ingestion.build_serbia_presidential_results import BELGRADE, election_day_start, main as build_and_write

logger = logging.getLogger(__name__)

IDLE_INTERVAL = timedelta(hours=1)
COUNTING_INTERVAL = timedelta(minutes=2)
ELECTION_WINDOW = timedelta(days=2)


def refresh_interval(now: datetime, in_progress: bool = False) -> timedelta:
    start = election_day_start()
    if in_progress or start <= now.astimezone(BELGRADE) < start + ELECTION_WINDOW:
        return COUNTING_INTERVAL
    return IDLE_INTERVAL


async def run_forever() -> None:
    while True:
        in_progress = False
        try:
            in_progress = await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("Serbia presidential results refresh failed")
        await asyncio.sleep(refresh_interval(datetime.now(BELGRADE), in_progress).total_seconds())
