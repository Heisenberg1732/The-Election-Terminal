"""Recurring refresh of app/static/data/angola_election_results.json (ingestion/build_angola_election_results.py).

Until the election has a date this only rebuilds the file once an hour, so a decreed date written into ingestion/angola_schedule.json takes effect by itself. Around poll close and while
the CNE is counting it looks every 30 seconds to a minute.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.services.job_registry import jobs
from ingestion.build_angola_election_results import load_schedule, main as build_and_write, polls_close

logger = logging.getLogger(__name__)


def refresh_interval(counting: bool, close: datetime | None, now: datetime) -> float:
    """Seconds until the next look."""
    if close is None:
        return 3600
    if close - timedelta(hours=2) <= now <= close + timedelta(days=2):
        return 30
    if counting:
        return 60
    if timedelta(0) < close - now <= timedelta(hours=3):
        return max(30.0, (close - now - timedelta(hours=2)).total_seconds())
    return 3600


async def run_forever(on_change=None) -> None:
    while True:
        error, counting, close = None, False, None
        try:
            counting = await jobs.to_thread("angola_results", build_and_write)
            close = polls_close(load_schedule())
            if counting and on_change:
                await on_change({"type": "angola_results_update"})
        except Exception as exc:
            error = exc
            logger.exception("Angola results refresh failed; retaining the last good file")
        interval = refresh_interval(counting, close, datetime.now(timezone.utc))
        jobs.beat("angola_results", error=error, next_in_seconds=interval)
        await asyncio.sleep(interval)
