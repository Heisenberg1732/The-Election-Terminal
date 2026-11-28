"""Recurring live-refresh loop for the 2026 Holborn and St Pancras
by-election, the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py / sweden_updater.py / voter_registration_updater.py.

Unlike every other UK by-election this app tracks (see UK_BYELECTIONS in
map_app.js -- all five already decided, written once by hand from each
one's own Wikipedia article after the fact), this one was genuinely
upcoming when this loop was built (2026-09-14): nominations aren't even
locked yet (see uk_holborn_stpancras_client's own module docstring),
polling day is 2026-10-08, and no result is declared. Without this loop,
uk_holborn_stpancras.json would only ever reflect whatever was live at the
moment someone last happened to run
`python -m ingestion.build_uk_holborn_stpancras_result` by hand -- this
loop keeps it genuinely current on its own for as long as the server
runs, the same "live" guarantee every other real live source in this app
already has.

Adaptive interval, same "tighter closer to/around poll close, looser
otherwise" shape as live_updater.next_poll_interval / sweden_updater's own
LIVE_INTERVAL/FINAL_INTERVAL:
  - UPCOMING_INTERVAL while polls haven't closed yet -- candidates rarely
    change this far out (and are legally fixed after nominations close on
    2026-09-15), so there's no real need to poll often.
  - LIVE_INTERVAL once polls have closed (2026-10-08 22:00 BST / 21:00
    UTC) but no result is declared yet -- same tight election-night
    cadence as sweden_updater's own LIVE_INTERVAL.
  - FINAL_INTERVAL once declared -- a real, certified by-election result
    essentially never changes afterward, but still worth an occasional
    recheck (same "never fully stop" reasoning as live_updater's own
    ALL_CALLED_INTERVAL).
"""
from __future__ import annotations

import asyncio
from app.services.job_registry import jobs
import logging
from datetime import datetime, timedelta, timezone

from ingestion.build_uk_holborn_stpancras_result import build_and_write_all

logger = logging.getLogger(__name__)

# Real UK poll close time for this by-election: 22:00 BST. British Summer
# Time is still in effect on 2026-10-08 (BST doesn't end until the last
# Sunday in October, 2026-10-25), so that's 21:00 UTC.
POLL_CLOSE_UTC = datetime(2026, 10, 8, 21, 0, tzinfo=timezone.utc)

UPCOMING_INTERVAL = timedelta(hours=6)
LIVE_INTERVAL = timedelta(minutes=2)
FINAL_INTERVAL = timedelta(hours=6)


def _pre_close_interval(now: datetime) -> timedelta:
    """UPCOMING_INTERVAL (6 hours), clamped to never sleep past real poll
    close -- confirmed-live bug (2026-10-08, see improvements.txt's own
    "HOLBORN AND ST PANCRAS" plan): a plain 6-hour sleep begun shortly
    before 22:00 BST close would skip straight over close AND the tight
    post-close declaration-watch window entirely, not waking again until
    the early hours of the next day. Clamping to the real remaining time
    until POLL_CLOSE_UTC means the next wake always lands AT OR AFTER
    close, so refresh_once's own `now >= POLL_CLOSE_UTC` check on that
    next call correctly switches to LIVE_INTERVAL instead of being missed
    by a wake that never happens until long after it mattered."""
    remaining = POLL_CLOSE_UTC - now
    if remaining <= timedelta(0):
        return timedelta(0)
    return min(UPCOMING_INTERVAL, remaining)


async def refresh_once() -> timedelta:
    """Runs one real refresh and returns the interval to wait before the
    next one. A real fetch/network failure is logged, never fatal -- this
    loop keeps retrying rather than crashing the whole server over a
    transient Democracy Club outage. The interval is always computed
    against a fresh, timezone-aware `now` taken right here (never a cached
    value from a much earlier call), so a long-running pre-close sleep
    always resolves against real elapsed time, not a stale snapshot."""
    now = datetime.now(timezone.utc)
    try:
        ballot = await jobs.run_async_builder("uk_holborn_stpancras_refresh", build_and_write_all)
    except Exception:
        logger.exception("Holborn and St Pancras live-refresh sweep failed")
        return LIVE_INTERVAL if now >= POLL_CLOSE_UTC else _pre_close_interval(now)
    if ballot.declared:
        return FINAL_INTERVAL
    if now >= POLL_CLOSE_UTC:
        return LIVE_INTERVAL
    return _pre_close_interval(now)


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    while True:
        interval = await refresh_once()
        await asyncio.sleep(interval.total_seconds())
