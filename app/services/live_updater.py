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


async def poll_once(db: Session, provider: ResultsProvider, broadcast: BroadcastFn) -> None:
    now = datetime.now(timezone.utc)
    races = (
        db.query(Race)
        .options(joinedload(Race.office))
        .filter(Race.status != RaceStatus.CALLED)
        .all()
    )
    poll_closes_by_state = _poll_closes_by_state(db)

    for race in races:
        poll_closes = poll_closes_by_state.get(race.office.state_fips, [])

        if not calendar_service.any_polls_closed(race.election_date, poll_closes, now):
            continue  # still UPCOMING, nothing to poll yet

        try:
            records = await provider.fetch_results(race)
        except NotImplementedError:
            continue  # provider not configured (e.g. no AP key) — stays "data unavailable"
        except Exception:
            logger.exception("results fetch failed for race %s", race.id)
            continue

        if records is None:
            continue  # provider explicitly has no data — do not fabricate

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

        db.commit()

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
            interval = next_poll_interval(db)
        finally:
            db.close()
        await asyncio.sleep(interval.total_seconds())
