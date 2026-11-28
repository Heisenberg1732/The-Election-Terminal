"""Recurring live-refresh loop for the 2026 Moroccan general election,
the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py / sweden_updater.py / russia_duma_updater.py.

Real voting is a single day, 23 September 2026, nationwide (unlike
Russia's own real three-day, eleven-time-zone rolling close -- see
russia_duma_updater.py's own module docstring for that real contrast).
Real Moroccan Interior Ministry precedent (per real news coverage found
while building this) publishes real results "the day after the
elections," with final certification only after the Constitutional
Court reviews any real appeals -- so this loop uses the same real
"upcoming / live / final" three-interval shape as Russia's own updater,
just around a single real polling day instead of a real multi-day
window:
  - UPCOMING_INTERVAL before 2026-09-23: the page's own real candidate/
    leader fields rarely change this close to a nominations-already-
    closed election.
  - LIVE_INTERVAL from 2026-09-23 through the real declaration grace
    window (see DECLARATION_GRACE_END): counting/declaration are
    actively happening or freshly finished.
  - FINAL_INTERVAL once that grace window has passed AND at least one
    real party actually has a declared total-seat count (never backed
    off on a real data outage that just looks like "nothing posted
    yet").
"""
from __future__ import annotations

import asyncio
from app.services.job_registry import jobs
import logging
from datetime import date, timedelta

from ingestion.build_morocco_election_results import build_and_write_all

logger = logging.getLogger(__name__)

VOTING_DAY = date(2026, 9, 23)
# A few real days of grace past the real single polling day for
# declaration to actually finish -- real Interior Ministry precedent is
# a real national result the day after polls close, full certification
# (post any real Constitutional Court appeals) taking longer.
DECLARATION_GRACE_END = date(2026, 9, 27)

UPCOMING_INTERVAL = timedelta(hours=6)
LIVE_INTERVAL = timedelta(minutes=10)
FINAL_INTERVAL = timedelta(hours=6)


def _any_real_seats_declared(parties) -> bool:
    return any(p.total_seats is not None for p in parties)


async def refresh_once() -> timedelta:
    """Runs one real refresh and returns the interval to wait before the
    next one. A real fetch/network failure is logged, never fatal -- this
    loop keeps retrying rather than crashing the whole server over a
    transient Wikipedia outage."""
    today = date.today()
    try:
        parties = await jobs.run_async_builder("morocco_refresh", build_and_write_all)
    except Exception:
        logger.exception("Morocco election live-refresh sweep failed")
        return LIVE_INTERVAL if VOTING_DAY <= today else UPCOMING_INTERVAL
    if today < VOTING_DAY:
        return UPCOMING_INTERVAL
    if today <= DECLARATION_GRACE_END or not _any_real_seats_declared(parties):
        return LIVE_INTERVAL
    return FINAL_INTERVAL


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    while True:
        interval = await refresh_once()
        await asyncio.sleep(interval.total_seconds())
