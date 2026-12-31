"""Looks for certified results (certification.py): wakes every hour, and each election is looked up once a day from the date its official results are
expected until its certification is found. Restart-safe: when each was last looked up is kept in data/certification_status.json. Each pass also stores the certified
figures of any state that has published them (certified_results).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.services import certification, certified_results

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=1)


def _pass(session_factory) -> list[str]:
    with session_factory() as db:
        found = certification.check_pass(db)
    with session_factory() as db:                      # then the certified figures themselves, state by state
        certified_results.run_pass(db)
    return found


async def run_forever(session_factory) -> None:
    while True:
        try:
            found = await asyncio.to_thread(_pass, session_factory)
            if found:
                logger.info("Newly certified: %s", ", ".join(found))
        except Exception:
            logger.exception("The certification check failed")
        await asyncio.sleep(INTERVAL.total_seconds())
