"""Recurring refresh for app/static/data/gambia_presidential_results.json (see ingestion/build_gambia_presidential_results.py): every minute while the count is
in progress (one small file), hourly otherwise -- but never sleeping past the moment polls close.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from ingestion.build_gambia_presidential_results import POLLS_CLOSE, main as build_and_write

logger = logging.getLogger(__name__)

IDLE_INTERVAL = timedelta(hours=1)
COUNTING_INTERVAL = timedelta(minutes=1)


def next_wait(counting: bool, now: datetime) -> timedelta:
    if counting:
        return COUNTING_INTERVAL
    until_close = POLLS_CLOSE - now
    if timedelta(0) < until_close < IDLE_INTERVAL:
        return until_close + timedelta(seconds=5)
    return IDLE_INTERVAL


async def run_forever() -> None:
    while True:
        counting = False
        try:
            counting = await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("Gambia presidential results refresh failed")
        await asyncio.sleep(next_wait(counting, datetime.now(timezone.utc)).total_seconds())
