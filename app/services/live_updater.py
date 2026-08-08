"""Background live-results polling.

Polls the configured ResultsProvider for every race whose polls have closed
and that isn't yet CALLED, writes new ResultSnapshot rows, and broadcasts
updates to connected WebSocket clients.

Per CLAUDE.md: poll less frequently for races far from close, more
frequently in the hours around poll close, and back off once called.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from sqlalchemy.orm import Session, joinedload

from app.models.election import Candidate, PollClose, Race, RaceStatus, ResultSnapshot
from app.services import calendar_service
from app.services.results_provider import ResultsProvider

logger = logging.getLogger(__name__)

FAR_FROM_CLOSE_INTERVAL = timedelta(minutes=15)
NEAR_CLOSE_WINDOW = timedelta(hours=2)
NEAR_CLOSE_INTERVAL = timedelta(seconds=30)
ALL_CALLED_INTERVAL = timedelta(hours=1)

BroadcastFn = Callable[[dict], Awaitable[None]]


def _poll_closes_by_state(db: Session) -> dict[str, list[PollClose]]:
    by_state: dict[str, list[PollClose]] = {}
    for pc in db.query(PollClose).all():
        by_state.setdefault(pc.state_fips, []).append(pc)
    return by_state


_MAX_CONCURRENT_FETCHES = 20


async def _fetch_one(provider: ResultsProvider, race: Race) -> tuple[Race, list | None]:
    try:
        return race, await provider.fetch_results(race)
    except NotImplementedError:
        return race, None  # provider not configured (e.g. no AP key) — stays "data unavailable"
    except Exception:
        logger.exception("results fetch failed for race %s", race.id)
        return race, None


async def poll_once(db: Session, provider: ResultsProvider, broadcast: BroadcastFn) -> None:
    """Runs on the same event loop that serves user HTTP requests (see
    run_forever's asyncio.create_task in app/main.py's lifespan), so every
    plain synchronous DB call here (query/commit/a lazy-loaded relationship)
    would otherwise block ALL other in-flight requests for its full
    duration — measured as multi-second stalls on /api/states.geojson etc.
    while a poll cycle was mid-flight, since a blocking call inside an
    `async def` doesn't yield control back to the loop the way `await` does.
    Every DB touch below is therefore either eager-loaded up front (killing
    the per-race Race.candidates lazy-load this loop used to trigger) or
    explicitly pushed to a worker thread via asyncio.to_thread — only
    `await provider.fetch_results(...)` and `await broadcast(...)` (both
    genuinely async I/O) run directly on the loop.

    The provider fetches themselves are also run concurrently (bounded by
    _MAX_CONCURRENT_FETCHES), not one race at a time — measured a single
    poll cycle at 66 SECONDS wall-clock with a real CompositeResultsProvider
    across a realistic number of non-CALLED (mostly already-past-primary)
    races, entirely from awaiting each race's external site sequentially.
    Fetching is pure read-only network I/O with no shared mutable state, so
    running many concurrently is safe; only the DB writes below (which
    aren't safe to parallelize on one Session) stay sequential."""
    now = datetime.now(timezone.utc)
    races = await asyncio.to_thread(
        lambda: db.query(Race)
        .options(joinedload(Race.office), joinedload(Race.candidates))
        .filter(Race.status != RaceStatus.CALLED)
        .all()
    )
    poll_closes_by_state = await asyncio.to_thread(_poll_closes_by_state, db)

    pollable = [
        race for race in races
        if calendar_service.any_polls_closed(
            race.election_date, poll_closes_by_state.get(race.office.state_fips, []), now
        )
    ]

    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_FETCHES)

    async def _bounded_fetch(race: Race) -> tuple[Race, list | None]:
        async with semaphore:
            return await _fetch_one(provider, race)

    fetched = await asyncio.gather(*[_bounded_fetch(race) for race in pollable])

    for race, records in fetched:
        if records is None:
            continue  # not configured, errored, or provider has no data — never fabricated

        candidates_by_name = {c.name: c for c in race.candidates}
        touched_final = True
        for rec in records:
            candidate = candidates_by_name.get(rec.candidate_external_id)
            if candidate is None:
                logger.warning(
                    "race %s: provider candidate %r has no matching Candidate row",
                    race.id, rec.candidate_external_id,
                )
                continue
            db.add(ResultSnapshot(
                race_id=race.id,
                county_fips=rec.county_fips,
                candidate_id=candidate.id,
                votes=rec.votes,
                vote_pct=rec.vote_pct,
                pct_reporting=rec.pct_reporting,
                timestamp=rec.timestamp,
                is_final=rec.is_final,
            ))
            touched_final = touched_final and rec.is_final

        new_status = RaceStatus.CALLED if (records and touched_final) else RaceStatus.LIVE
        if race.status != new_status:
            race.status = new_status

        await asyncio.to_thread(db.commit)

        await broadcast({
            "type": "race_update",
            "race_id": race.id,
            "status": race.status.value,
        })

        # Every race entering this loop is non-CALLED (see the outer filter
        # above), so this only fires on a fresh call — lets the ticker
        # immediately interrupt for a marquee (key) race instead of waiting
        # for its next ~25s poll (see app/static/js/ticker.js).
        if new_status == RaceStatus.CALLED and race.office.is_key_race:
            await broadcast({"type": "ticker_interrupt", "race_id": race.id})


def next_poll_interval(db: Session) -> timedelta:
    """Adaptive interval: tighter near poll-close/while races are live, looser otherwise."""
    now = datetime.now(timezone.utc)
    active_races = (
        db.query(Race)
        .options(joinedload(Race.office))
        .filter(Race.status != RaceStatus.CALLED)
        .all()
    )
    if not active_races:
        return ALL_CALLED_INTERVAL

    poll_closes_by_state = _poll_closes_by_state(db)
    for race in active_races:
        poll_closes = poll_closes_by_state.get(race.office.state_fips, [])
        closes = calendar_service.poll_close_datetimes(race.election_date, poll_closes)
        for close_dt in closes:
            if race.status == RaceStatus.LIVE:
                return NEAR_CLOSE_INTERVAL
            if abs(close_dt - now) <= NEAR_CLOSE_WINDOW:
                return NEAR_CLOSE_INTERVAL

    return FAR_FROM_CLOSE_INTERVAL


async def run_forever(session_factory, provider: ResultsProvider, broadcast: BroadcastFn) -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever(...)) at startup."""
    while True:
        db = session_factory()
        try:
            await poll_once(db, provider, broadcast)
            # next_poll_interval is plain synchronous DB access (see
            # poll_once's docstring for why that can't run directly on this
            # event loop) — same asyncio.to_thread treatment.
            interval = await asyncio.to_thread(next_poll_interval, db)
        finally:
            db.close()
        await asyncio.sleep(interval.total_seconds())
