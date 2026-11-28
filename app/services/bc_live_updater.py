"""Recurring refresh for app/static/data/bc_election_2026.json (see
ingestion/build_bc_live_results.py) -- British Columbia's October 24, 2026
general election. Polls hourly beforehand (the results page does not exist
yet), every minute from the start of election day through the next day, every
ten minutes during the final count, then hourly.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingestion.build_bc_live_results import main as build_and_write

logger = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Vancouver")
ELECTION_DAY = date(2026, 10, 24)


def refresh_interval(now: datetime) -> timedelta:
    """How long to wait before the next fetch, from the election calendar."""
    day = now.astimezone(PACIFIC).date()
    if ELECTION_DAY <= day <= ELECTION_DAY + timedelta(days=1):
        return timedelta(seconds=60)
    if ELECTION_DAY + timedelta(days=1) < day <= ELECTION_DAY + timedelta(days=21):
        return timedelta(minutes=10)
    return timedelta(hours=1)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("BC live results refresh failed")
        await asyncio.sleep(refresh_interval(datetime.now(PACIFIC)).total_seconds())
