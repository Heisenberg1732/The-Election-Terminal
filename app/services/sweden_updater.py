"""Recurring live-refresh loop for Sweden's real 2026 Riksdagsval data,
mirroring the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py/voter_registration_updater.py/polling_updater.py.

Unlike every other country this app covers (Denmark, Malta, Barbados,
etc. -- all real elections already decided by the time they were built,
so their own static data/*.json files are written once and never
revisited), Sweden's real 2026-09-13 election was still LIVE, on election
night itself, when this feature was built -- see
app/services/sweden_client.py's own module docstring. Without this loop,
every static Sweden data file only ever reflected whatever was live at
the moment someone last happened to run `python -m
ingestion.build_sweden_results` by hand; this loop keeps them
genuinely current on its own for as long as the server runs, the same
"live" guarantee every other real live source in this app already has.

Adaptive interval, same "tighter while still live, looser once settled"
shape as live_updater.next_poll_interval -- driven by Valmyndigheten's
own real rakningstillfalle field (returned by build_and_write_all):
"preliminar" (still counting) polls every LIVE_INTERVAL; "slutlig" (the
County Administrative Boards' own final, certified count has replaced
it) backs off to the much coarser FINAL_INTERVAL, since a certified
result essentially never changes afterward but is still worth an
occasional recheck (same reasoning as live_updater's own
ALL_CALLED_INTERVAL, never fully stopping).
"""
from __future__ import annotations

import asyncio
from app.services.job_registry import jobs
import logging
from datetime import timedelta

from ingestion.build_sweden_results import build_and_write_all

logger = logging.getLogger(__name__)

# How often to re-fetch while Valmyndigheten's own count is still
# "preliminar" (real election-night counting in progress). Deliberately
# not tighter than this: each real refresh re-downloads the full
# nationwide RD result zip, and precinct-level reporting in practice
# doesn't advance meaningfully faster than this on Valmyndigheten's own
# side (confirmed directly across this feature's own build/test runs --
# senasteUppdateringstid advanced by many minutes between real fetches).
LIVE_INTERVAL = timedelta(minutes=2)

# Once rakningstillfalle == "slutlig" (final, certified -- Valmyndigheten's
# own real timeline: expected the weekend after election day), a real
# correction is rare but not impossible, so this keeps checking rather
# than stopping outright -- same "never fully stop" reasoning as
# live_updater's own ALL_CALLED_INTERVAL, just coarser since a real
# certified national election result is far more settled than a single
# race being CALLED.
FINAL_INTERVAL = timedelta(hours=6)


async def refresh_once() -> timedelta:
    """Runs one real refresh and returns the interval to wait before the
    next one. A real fetch/network failure is logged, never fatal --
    this loop keeps retrying at the real LIVE_INTERVAL cadence rather
    than crashing the whole server over a transient Valmyndigheten
    outage."""
    try:
        national_meta = await jobs.run_async_builder("sweden_refresh", build_and_write_all)
    except Exception:
        logger.exception("Sweden live-refresh sweep failed")
        return LIVE_INTERVAL
    rakningstillfalle = national_meta.get("rakningstillfalle")
    if rakningstillfalle == "slutlig":
        return FINAL_INTERVAL
    return LIVE_INTERVAL


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    while True:
        interval = await refresh_once()
        await asyncio.sleep(interval.total_seconds())
