"""Recurring refresh of app/static/data/nigeria_election_results.json (ingestion/build_nigeria_results.py).

Nigeria's figures are official declarations entered in ingestion/nigeria_declarations.json (there is no feed to ask): this only rebuilds the file from it, so a new
declaration shows without a restart. Every 20 seconds while results are being declared (polls close and the week after), otherwise every ten minutes.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.services.job_registry import jobs
from ingestion import nigeria_common as ng
from ingestion.build_nigeria_results import main as build_and_write

logger = logging.getLogger(__name__)


def refresh_interval(now: datetime) -> float:
    """Seconds until the next look."""
    close = datetime.fromisoformat(ng.POLLS_CLOSE)
    if close - timedelta(minutes=10) <= now <= close + timedelta(days=7):
        return 20
    return 600


async def run_forever(on_change=None) -> None:
    while True:
        error = None
        try:
            counting = await jobs.to_thread("nigeria_results", build_and_write)
            if counting and on_change:
                await on_change({"type": "nigeria_results_update"})
        except Exception as exc:
            error = exc
            logger.exception("Nigeria results refresh failed; retaining the last good file")
        interval = refresh_interval(datetime.now(timezone.utc))
        jobs.beat("nigeria_results", error=error, next_in_seconds=interval)
        await asyncio.sleep(interval)
