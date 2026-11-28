"""Recurring refresh for app/static/data/france_polls.json and france_candidates.json (see
ingestion/build_france_polls.py / build_france_candidates.py): new polls are published roughly daily
and Wikipedia's editors add them, so the polls rebuild every 4 hours; the declared field changes rarely (a
candidacy announcement, a withdrawal), so it rebuilds every 24 hours. A failed refresh keeps the last good
file (atomic writes) and is retried next cycle. Builds run in a worker thread, not on the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_france_candidates, build_france_polls

logger = logging.getLogger(__name__)

POLLS_INTERVAL = timedelta(hours=4)
CANDIDATES_EVERY_N_CYCLES = 6  # 6 x 4h = 24h


async def run_forever() -> None:
    cycle = 0
    while True:
        try:
            if cycle % CANDIDATES_EVERY_N_CYCLES == 0:
                await asyncio.to_thread(build_france_candidates.main)
            await asyncio.to_thread(build_france_polls.main)
        except Exception:
            logger.exception("France polls/candidates refresh failed")
        cycle += 1
        await asyncio.sleep(POLLS_INTERVAL.total_seconds())
