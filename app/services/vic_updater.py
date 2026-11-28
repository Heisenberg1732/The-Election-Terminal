"""Recurring refresh for app/static/data/australia_vic_election_results.json (see
ingestion/build_vic_live_results.py) -- the Victorian state election of Saturday
November 28, 2026. Hourly beforehand (it only looks for the VEC results page),
every minute on election day and the next day (votes are accepted only after 6 pm)
through the next day (up to 89 requests per pass), every ten minutes for two weeks
while the count is finalised, then hourly.
"""
from __future__ import annotations

import asyncio
import logging
import hashlib
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingestion.build_vic_live_results import refresh

logger = logging.getLogger(__name__)
MELBOURNE = ZoneInfo("Australia/Melbourne")
ELECTION_DAY = date(2026, 11, 28)


def refresh_interval(now: datetime) -> timedelta:
    day = now.astimezone(MELBOURNE).date()
    if ELECTION_DAY <= day <= ELECTION_DAY + timedelta(days=1):
        return timedelta(minutes=1)
    if ELECTION_DAY + timedelta(days=1) < day <= ELECTION_DAY + timedelta(days=15):
        return timedelta(minutes=10)
    return timedelta(hours=1)


async def run_forever(on_change=None) -> None:
    from app.services.job_registry import jobs
    def refresh_revision():
        if not refresh(): return None
        from ingestion.build_vic_live_results import OUT
        return hashlib.sha256(Path(OUT).read_bytes()).hexdigest()[:20]
    while True:
        error=None
        try:
            revision = await jobs.to_thread('vic',refresh_revision)
            if revision and on_change:
                await on_change({'type':'australia_results_update','code':'VIC','revision':revision})
        except Exception as exc:
            error=exc
            logger.exception("Victoria results refresh failed")
        seconds=refresh_interval(datetime.now(MELBOURNE)).total_seconds()
        jobs.beat('vic',error=error,next_in_seconds=seconds)
        await asyncio.sleep(seconds)
