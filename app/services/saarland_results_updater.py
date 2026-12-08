"""Recurring refresh of app/static/data/germany_saarland_results.json (ingestion/build_saarland_results.py).

Quiet until election day (the source is not asked before polls close), then every 30 seconds on election night, a minute while the count goes on, and every
quarter hour once it is final. A refusal or an error backs off.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.services.job_registry import jobs
from ingestion.build_saarland_results import POLLS_CLOSE, main as build_and_write

logger = logging.getLogger(__name__)
REFUSAL_PAUSE = 15 * 60


def refresh_interval(counting: bool, now: datetime, close: datetime = POLLS_CLOSE) -> float:
    """Seconds until the next look."""
    if now < close:
        return max(30.0, min(3600.0, (close - now).total_seconds()))
    if now <= close + timedelta(hours=12):
        return 30
    if counting and now <= close + timedelta(days=21):
        return 60 if now <= close + timedelta(days=2) else 900
    return 6 * 3600


async def run_forever(on_change=None) -> None:
    while True:
        error, counting = None, False
        try:
            counting = await jobs.to_thread("germany_saarland", build_and_write)
            if counting and on_change:
                await on_change({"type": "germany_saarland_results_update"})
        except Exception as exc:
            error = exc
            logger.exception("Saarland results refresh failed; retaining the last good file")
        interval = refresh_interval(counting, datetime.now(timezone.utc))
        status = getattr(getattr(error, "response", None), "status_code", None)
        if status in (403, 429):
            interval = REFUSAL_PAUSE
        jobs.beat("germany_saarland", error=error, next_in_seconds=interval)
        await asyncio.sleep(interval)
