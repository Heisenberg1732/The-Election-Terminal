"""Recurring refresh for the results in app/static/data/alberta_referendum.json
(see ingestion/build_alberta_referendum_results.py) -- Alberta's October 19,
2026 referendum. Hourly beforehand (the results pages do not exist yet), every
minute from the start of voting day through the next day, every ten minutes
until the official results are due (October 29), then hourly.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingestion.build_alberta_referendum_results import main as build_and_write

logger = logging.getLogger(__name__)

MOUNTAIN = ZoneInfo("America/Edmonton")
VOTE_DAY = date(2026, 10, 19)


def refresh_interval(now: datetime) -> timedelta:
    day = now.astimezone(MOUNTAIN).date()
    if VOTE_DAY <= day <= VOTE_DAY + timedelta(days=1):
        return timedelta(seconds=60)
    if VOTE_DAY + timedelta(days=1) < day <= VOTE_DAY + timedelta(days=12):
        return timedelta(minutes=10)
    return timedelta(hours=1)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("Alberta referendum results refresh failed")
        await asyncio.sleep(refresh_interval(datetime.now(MOUNTAIN)).total_seconds())
