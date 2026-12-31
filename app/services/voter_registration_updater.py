"""Recurring refresh loop for voter-registration data (see
CountyVoterRegistration). Each state's real board-of-elections source
publishes updated numbers on its own real cadence -- never a single fixed
interval invented for every state alike (see VoterRegistrationSource's own
docstring for why check_interval_days is per-state, hand-researched
reference data, not a constant here).

Same architectural pattern as app/services/live_updater.py's own
run_forever: a self-rescheduling asyncio.create_task loop, started once
from app/main.py's lifespan.

FETCHERS maps a state's real fips to the real async loader function that
knows how to fetch/parse/upsert that state's own source (see
ingestion/load_nh_voter_registration.py for the first, currently only,
real one -- New Hampshire's Secretary of State "Party Registration
History" report). A state with a VoterRegistrationSource row but no entry
here is tracked for cadence purposes (so its real "how often does this
source update" research isn't lost) but can't be auto-refreshed yet --
adding a new state's automation is exactly one new (fips -> async loader)
entry plus that state's own real, researched VoterRegistrationSource CSV
row (see ingestion/voter_registration_sources.csv); nothing else in this
module changes.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Awaitable, Callable

from sqlalchemy.orm import Session

from app.models.election import VoterRegistrationSource
from app.services import registration_updater
from ingestion import load_nh_voter_registration

logger = logging.getLogger(__name__)

# How often this loop itself wakes up to check whether ANY state is due --
# every real cadence (NH: 7 days; the other states daily, see
# registration_updater) is far coarser than this; this interval only controls
# how promptly a just-passed due date gets noticed, not how often any real
# network fetch happens.
# Ten minutes, so the new year's first check (registration_updater.due) runs within minutes of midnight Eastern.
LOOP_WAKE_INTERVAL = timedelta(minutes=10)

# state_fips -> async (db) -> (n_loaded, n_unmatched, as_of_date_iso | None)
FETCHERS: dict[str, Callable[[Session], Awaitable[tuple[int, int, str | None]]]] = {
    "33": load_nh_voter_registration.load_latest,  # New Hampshire
}


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite (unlike Postgres) doesn't preserve tzinfo on a
    DateTime(timezone=True) column -- a value round-tripped through it
    comes back naive. Every write site in this module stores a real
    datetime.now(timezone.utc), so a naive value read back is always
    really UTC; this makes that explicit before comparing it against
    another real UTC-aware datetime, rather than letting Python's "can't
    subtract offset-naive and offset-aware datetimes" TypeError surface."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _due_sources(db: Session, now: datetime) -> list[VoterRegistrationSource]:
    due = []
    for source in db.query(VoterRegistrationSource).all():
        if source.state_fips not in FETCHERS:
            continue
        last_checked = _as_utc(source.last_checked_at)
        if last_checked is None or now - last_checked >= timedelta(days=source.check_interval_days):
            due.append(source)
    return due


async def check_all_due(db: Session) -> list[tuple[str, int, int, str | None]]:
    """Runs the real registered fetcher for every VoterRegistrationSource
    whose own real check_interval_days has elapsed since it was last
    checked. Returns (state_fips, n_loaded, n_unmatched, as_of_date_iso)
    for every state actually checked this pass -- as_of_date_iso is None
    if that state's source was unreachable this time (logged, never
    treated as fatal; simply retried at the next scheduled check, same
    as-of-nothing-fabricated convention every fetcher in FETCHERS follows).
    """
    now = datetime.now(timezone.utc)
    due = await asyncio.to_thread(_due_sources, db, now)
    results: list[tuple[str, int, int, str | None]] = []
    for source in due:
        fetcher = FETCHERS[source.state_fips]
        try:
            n_loaded, n_unmatched, as_of = await fetcher(db)
        except Exception:
            logger.exception("voter registration refresh failed for state_fips=%s", source.state_fips)
            n_loaded, n_unmatched, as_of = 0, 0, None
        source.last_checked_at = now
        if as_of is not None:
            source.last_known_as_of = date.fromisoformat(as_of)
        results.append((source.state_fips, n_loaded, n_unmatched, as_of))
    if due:
        await asyncio.to_thread(db.commit)
    return results


async def run_forever(session_factory) -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever(...)) at startup."""
    while True:
        db = session_factory()
        try:
            await check_all_due(db)
        except Exception:
            logger.exception("voter registration refresh pass failed")
        finally:
            db.close()
        try:
            await asyncio.to_thread(registration_updater.run_pass, session_factory)     # every other state with a reader
        except Exception:
            logger.exception("state registration readers failed")
        await asyncio.sleep(LOOP_WAKE_INTERVAL.total_seconds())
