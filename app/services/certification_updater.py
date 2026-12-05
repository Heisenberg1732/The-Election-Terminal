"""Looks for certified results (certification.py): wakes every hour, and each election is looked up 30 days after it was held and then once a day until
its certification is found. Restart-safe: when each was last looked up is kept in data/certification_status.json.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.services import certification

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=1)


def _pass(session_factory) -> list[str]:
    with session_factory() as db:
        return certification.check_pass(db)


async def run_forever(session_factory) -> None:
    while True:
        try:
            found = await asyncio.to_thread(_pass, session_factory)
            if found:
                logger.info("Newly certified: %s", ", ".join(found))
        except Exception:
            logger.exception("The certification check failed")
        await asyncio.sleep(INTERVAL.total_seconds())
