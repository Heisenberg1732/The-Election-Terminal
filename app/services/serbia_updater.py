"""Recurring refresh for app/static/data/serbia_election_results.json (see
ingestion/build_serbia_election_results.py) -- Serbia's October 25, 2026
parliamentary election. Hourly beforehand, every two minutes from the morning
of election day (polls open 07:00, close 20:00 Belgrade time) through the
next day, every ten minutes while the count is finalised, then hourly. One
refresh is up to ~190 requests to RIK, which is why election night is not
polled faster than every two minutes.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingestion.build_serbia_election_results import main as build_and_write

logger = logging.getLogger(__name__)

BELGRADE = ZoneInfo("Europe/Belgrade")
ELECTION_DAY = date(2026, 10, 25)


def refresh_interval(now: datetime) -> timedelta:
    day = now.astimezone(BELGRADE).date()
    if ELECTION_DAY <= day <= ELECTION_DAY + timedelta(days=1):
        return timedelta(minutes=2)
    if ELECTION_DAY + timedelta(days=1) < day <= ELECTION_DAY + timedelta(days=15):
        return timedelta(minutes=10)
    return timedelta(hours=1)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("Serbia results refresh failed")
        await asyncio.sleep(refresh_interval(datetime.now(BELGRADE)).total_seconds())
