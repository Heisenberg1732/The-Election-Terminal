"""Recurring refresh for app/static/data/france_polls.json (see ingestion/build_france_polls.py): new polls are published roughly daily and Wikipedia's editors
add them, so they rebuild every 4 hours. A failed refresh keeps the last good file (atomic writes) and is retried next cycle. Builds run in a worker thread,
not on the event loop. The declared candidates are kept by declared_candidates_updater.py.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_france_polls

logger = logging.getLogger(__name__)

POLLS_INTERVAL = timedelta(hours=4)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(build_france_polls.main)
        except Exception:
            logger.exception("France polls refresh failed")
        await asyncio.sleep(POLLS_INTERVAL.total_seconds())
