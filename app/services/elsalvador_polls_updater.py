"""Recurring refresh for app/static/data/elsalvador_polls.json, elsalvador_parties.json and
elsalvador_candidates.json (see ingestion/build_elsalvador_polls.py, build_elsalvador_parties.py and
build_elsalvador_candidates.py): polls rebuild every 4 hours; the polled parties, their leaders and the nominated
presidential tickets change rarely, so they rebuild every 24 hours. A failed refresh keeps the last good file
(builders refuse to overwrite with empty/partial data) and is retried next cycle. Builds run in a worker thread,
not on the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion import build_elsalvador_candidates, build_elsalvador_parties, build_elsalvador_polls

logger = logging.getLogger(__name__)

POLLS_INTERVAL = timedelta(hours=4)
SLOW_EVERY_N_CYCLES = 6  # 6 x 4h = 24h


async def run_forever() -> None:
    cycle = 0
    while True:
        if cycle % SLOW_EVERY_N_CYCLES == 0:
            for name, job in (("parties", build_elsalvador_parties.main), ("candidates", build_elsalvador_candidates.main)):
                try:
                    await asyncio.to_thread(job)
                except Exception:
                    logger.exception("El Salvador %s refresh failed", name)
        try:
            await asyncio.to_thread(build_elsalvador_polls.main)
        except Exception:
            logger.exception("El Salvador polls refresh failed")
        cycle += 1
        await asyncio.sleep(POLLS_INTERVAL.total_seconds())
