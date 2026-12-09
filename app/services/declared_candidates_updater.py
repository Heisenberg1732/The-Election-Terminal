"""Looks at Wikipedia every few hours for people who have declared (or dropped out) and brings every upcoming candidate list up to date: the world
presidential lists, the upcoming U.S. Senate, governor and House races in the database, and the 2028 presidential lists. A failed read changes nothing and is
retried next time. Runs on the server, so its own database and data files stay current without a publish."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.services import declared_candidates_us, declared_candidates_world

logger = logging.getLogger(__name__)

INTERVAL = timedelta(hours=3)
JOBS = (("world lists", declared_candidates_world.sync),
        ("U.S. races", declared_candidates_us.sync_races),
        ("2028 presidential lists", declared_candidates_us.sync_president))


def run_once() -> None:
    for name, job in JOBS:
        try:
            changes = job()
        except Exception:
            logger.exception("Declared candidates: the %s were not refreshed", name)
            continue
        for change in changes:
            logger.info("Declared candidates (%s): %s", name, change)


async def run_forever() -> None:
    while True:
        await asyncio.to_thread(run_once)
        await asyncio.sleep(INTERVAL.total_seconds())
