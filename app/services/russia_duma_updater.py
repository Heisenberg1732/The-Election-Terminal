"""Recurring live-refresh loop for the 2026 Russian State Duma election,
the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py / sweden_updater.py / uk_holborn_stpancras_updater.py.

Real voting itself runs three days, 2026-09-18 through 09-20 (not a single
election night) -- Russia spans 11 time zones, so polls close on a
rolling basis (the Far East first, Kaliningrad/Moscow last) rather than
all at once, and the source page (see russia_duma_client's own module
docstring) doesn't expose a single "still counting" flag the way
Valmyndigheten's own feed does for Sweden. Rather than model that real
rolling-close schedule precisely, this loop uses simple, coarser real
calendar/data-shape signals instead:
  - UPCOMING_INTERVAL before 2026-09-18: candidates rarely change this
    close to a nominations-already-closed election, so no need to poll
    often.
  - LIVE_INTERVAL from 2026-09-18 through the real declaration grace
    window (see DECLARATION_GRACE_END): voting/counting/declaration are
    all happening somewhere in the country.
  - FINAL_INTERVAL once that grace window has passed AND at least one
    real constituency actually has a declared vote count (never
    backed off on a real data outage that just looks like "nothing
    posted yet") -- a real, certified Duma result essentially never
    changes afterward, but still worth an occasional recheck (same
    "never fully stop" reasoning as live_updater's own ALL_CALLED_INTERVAL).
"""
from __future__ import annotations

import asyncio
from app.services.job_registry import jobs
import logging
from datetime import date, timedelta

from ingestion.build_russia_duma_results import build_and_write_all

logger = logging.getLogger(__name__)

VOTING_START = date(2026, 9, 18)
# A few real days of grace past the last real voting day (2026-09-20) for
# declaration/certification to actually finish -- Russian CEC precedent
# (2021 cycle) is a preliminary national result within ~24-48h of polls
# closing, full certification taking a few days longer.
DECLARATION_GRACE_END = date(2026, 9, 24)

UPCOMING_INTERVAL = timedelta(hours=6)
LIVE_INTERVAL = timedelta(minutes=10)
FINAL_INTERVAL = timedelta(hours=6)


def _any_real_votes_declared(constituencies) -> bool:
    return any(cand.votes is not None for c in constituencies for cand in c.candidates)


async def refresh_once() -> timedelta:
    """Runs one real refresh and returns the interval to wait before the
    next one. A real fetch/network failure is logged, never fatal -- this
    loop keeps retrying rather than crashing the whole server over a
    transient Wikipedia outage."""
    today = date.today()
    try:
        constituencies = await jobs.run_async_builder("russia_duma_refresh", build_and_write_all)
    except Exception:
        logger.exception("Russia Duma live-refresh sweep failed")
        return LIVE_INTERVAL if VOTING_START <= today else UPCOMING_INTERVAL
    if today < VOTING_START:
        return UPCOMING_INTERVAL
    if today <= DECLARATION_GRACE_END or not _any_real_votes_declared(constituencies):
        return LIVE_INTERVAL
    return FINAL_INTERVAL


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    while True:
        interval = await refresh_once()
        await asyncio.sleep(interval.total_seconds())
