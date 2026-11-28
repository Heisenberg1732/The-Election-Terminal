"""Recurring refresh for app/static/data/israel_polls.json (see
ingestion/build_israel_polls.py's own module docstring) -- same real 2h
cadence and reasoning as brazil_polls_updater.py's own.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_israel_polls import main as build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=2)


async def run_forever() -> None:
    while True:
        try:
            build_and_write()
        except Exception:
            logger.exception("Israel polls refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
