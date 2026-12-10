"""Watches for new governments (government_formation.py): wakes every hour, and each election still without one is looked up once a day until it has
one. Restart-safe: when each was last looked up is kept in data/government_status.json.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.services import government_formation

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=1)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(government_formation.check_pass)
        except Exception:
            logger.exception("The government formation check failed")
        await asyncio.sleep(INTERVAL.total_seconds())
