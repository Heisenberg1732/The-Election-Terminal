"""Recurring refresh for app/static/data/serbia_polls.json (see
ingestion/build_serbia_polls.py) -- same 2h cadence as spain_polls_updater.py.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_serbia_polls import main as build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=2)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("Serbia polls refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
