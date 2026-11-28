"""Recurring daily refresh loop for real polling data (Poll/PollResponse),
mirroring the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py and app/services/voter_registration_updater.py.

The real source swept here is Wikipedia's own "Opinion polling" tables
(see ingestion/load_wikipedia_polls.py's own docstring) -- a free, no-key,
genuinely public API that itself aggregates real polls from dozens of
individual pollsters, across every eligible SENATE/GOVERNOR/HOUSE/
HOUSE_SPECIAL race in the DB at once, each run. This is deliberately the
ONLY automated source: it's the one real source that (a) has no paid key
requirement and (b) already covers every race uniformly, so it's the only
one that can be swept unattended without per-race judgment calls.

Other real sources (RealClearPolling, individual pollster releases, news
coverage of a single race) still matter but require exactly the kind of
per-race judgment ("is this genuinely a new poll Wikipedia hasn't picked
up yet, and is it from a real, citable release") that a rigid scraper
can't make safely -- those are covered by the LLM-agent-driven check in
scripts/daily_election_data_check.md instead (see its own "multi-source
polling" part), the same division of labor already established between
this module's sibling loops and boot_check.py.

Because app/services/polling_service.py's average_polling() is a pure,
uncached function that re-queries the DB fresh on every call (no caching
layer anywhere between the DB and the API route), a poll inserted by this
loop is reflected in the displayed aggregate the very next time any page
recomputes it -- nothing here needs to invalidate a cache or push an
update itself.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.models.election import PollingRefreshState
from ingestion import load_wikipedia_polls

logger = logging.getLogger(__name__)

# How often the full Wikipedia sweep actually runs. Deliberately coarse --
# real polling releases don't arrive fast enough within a single race to
# need anything tighter, and Wikipedia's own MediaWiki API deserves the
# same "don't hammer it" courtesy load_wikipedia_polls.main's own
# time.sleep(2.0)-per-race already extends to individual requests.
REFRESH_INTERVAL = timedelta(hours=24)

# How often this loop wakes up to check whether REFRESH_INTERVAL has
# elapsed -- much finer than REFRESH_INTERVAL itself so a server restart
# (which resets no persisted state) or a delayed first boot still starts
# the real sweep promptly rather than waiting up to a full day.
LOOP_WAKE_INTERVAL = timedelta(hours=1)

_SINGLETON_ID = 1


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite (unlike Postgres) doesn't preserve tzinfo on a
    DateTime(timezone=True) column -- see voter_registration_updater's
    identical helper/docstring for why this is needed here too."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _get_or_create_state(db) -> PollingRefreshState:
    state = db.get(PollingRefreshState, _SINGLETON_ID)
    if state is None:
        state = PollingRefreshState(id=_SINGLETON_ID, last_run_at=None, last_run_log_path=None)
        db.add(state)
        db.commit()
    return state


def is_due(state: PollingRefreshState, now: datetime) -> bool:
    last_run = _as_utc(state.last_run_at)
    return last_run is None or now - last_run >= REFRESH_INTERVAL


async def run_refresh_if_due(db, sweep=load_wikipedia_polls.main) -> dict | None:
    """Runs the real full Wikipedia polling sweep if REFRESH_INTERVAL has
    elapsed since the last real run, recording last_run_at either way it
    finishes. Returns the sweep's own summary dict, or None if not due
    yet. A sweep failure is logged, not fatal -- last_run_at is still
    recorded so a persistently-broken source doesn't retry every single
    LOOP_WAKE_INTERVAL tick, only at the next real REFRESH_INTERVAL."""
    now = datetime.now(timezone.utc)
    state = await asyncio.to_thread(_get_or_create_state, db)
    if not is_due(state, now):
        return None
    try:
        summary = await asyncio.to_thread(sweep, None, None, False)
    except Exception:
        logger.exception("polling refresh sweep failed")
        summary = None
    state.last_run_at = now
    await asyncio.to_thread(db.commit)
    return summary


async def run_forever(session_factory) -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever(...)) at startup."""
    while True:
        db = session_factory()
        try:
            summary = await run_refresh_if_due(db)
            if summary is not None:
                logger.info("polling refresh sweep completed: %s", summary)
        finally:
            db.close()
        await asyncio.sleep(LOOP_WAKE_INTERVAL.total_seconds())
