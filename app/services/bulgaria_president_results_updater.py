"""Recurring refresh of app/static/data/bulgaria_president_results.json (see ingestion/build_bulgaria_president_results.py): Bulgaria's presidential results from the Central Election Commission.

Cadence: every 2 minutes while a count is in progress (the build reports it), every 10 minutes through the days of the first round (25 October 2026) and the runoff (1 November), otherwise every
2 hours (to notice the runoff's results site appearing). The build reads public HTML in a worker thread, with Chrome as a fallback, not on the event loop; a failed
refresh keeps the last good file and is retried next cycle.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta

from ingestion import build_bulgaria_president_results

logger = logging.getLogger(__name__)

ELECTION_DAYS = (date(2026, 10, 25), date(2026, 11, 1))
ACTIVE = timedelta(days=2)
FAST = timedelta(minutes=2)
ELECTION_WINDOW = timedelta(minutes=10)
IDLE = timedelta(hours=2)


def next_interval(counting: bool, today: date) -> timedelta:
    if counting:
        return FAST
    if any(timedelta(0) <= today - day <= ACTIVE for day in ELECTION_DAYS):
        return ELECTION_WINDOW
    return IDLE


async def run_forever() -> None:
    counting = False
    while True:
        try:
            counting = await asyncio.to_thread(build_bulgaria_president_results.main)
        except Exception:
            logger.exception("Bulgaria presidential results refresh failed")
        await asyncio.sleep(next_interval(counting, date.today()).total_seconds())
