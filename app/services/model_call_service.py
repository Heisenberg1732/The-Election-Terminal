"""Calls U.S. Senate, House and governor general elections and runoffs with our own model (app/services/us_call_model.py), from the counts this site holds.

A background job beside the live updater. It reads only the database, and calls a race (CallBasis.MODEL_PROJECTION) when the model has pointed to the current vote leader,
update after update, for `us_call_model.HOLD_MINUTES`. A network's call and the arithmetic rule still apply on their own; whichever comes first stands.

Only where the model was tested or has a real estimate of the vote still out: feeds that report the share of the vote counted ("source_progress", replayed for November 2026),
and states that post early votes first (early_first_estimate). Never a first round that needs a majority, ranked-choice counts or multi-seat offices.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.models.election import CallBasis, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot
from app.services import early_first_estimate, race_calling_service, runoff_states, us_call_model
from app.services.local_places import LOCAL_PLACE_FIPS

LOG = logging.getLogger(__name__)
EVERY_SECONDS = 20
OFFICES = (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)
FIRST_ROUND_WITHIN_DAYS = 120


def eligible_races(db, today: date) -> list[Race]:
    races = (db.query(Race).join(Race.office).options(joinedload(Race.office).joinedload(Office.state), joinedload(Race.candidates))
             .filter(Race.election_type == ElectionType.GENERAL, Race.status != RaceStatus.CALLED, Office.type.in_(OFFICES), Office.state_fips.notin_(LOCAL_PLACE_FIPS),
                     Race.election_date >= today - timedelta(days=2), Race.election_date <= today).all())
    out = []
    for race in races:
        state = race.office.state.abbr if race.office.state is not None else None
        if (race.office.seats or 1) > 1 or race.is_rcv or runoff_states.general_uses_rcv(state, race.office.type, race.election_date):
            continue
        if not race.is_runoff and runoff_states.general_runoff_date(state, race.office.type, race.election_date) is not None:
            continue                                        # winning needs a majority there: not a plurality call
        if len([c for c in race.candidates if not c.withdrawn]) >= 2:
            out.append(race)
    return out


def first_round_by_candidate(db, race: Race) -> dict[str, dict[int, int]] | None:
    """{county: {runoff candidate: first-round votes of that candidate's party}}; None unless the two runoff candidates are of different parties."""
    if not race.is_runoff:
        return None
    active = [c for c in race.candidates if not c.withdrawn]
    by_party = {str(c.party).upper(): c.id for c in active}
    if len(active) != 2 or len(by_party) != 2:
        return None
    earlier = (db.query(Race).filter(Race.office_id == race.office_id, Race.election_type == race.election_type, Race.election_date < race.election_date,
                                     Race.election_date >= race.election_date - timedelta(days=FIRST_ROUND_WITHIN_DAYS)).order_by(Race.election_date.desc()).first())
    if earlier is None:
        return None
    parties = {c.id: str(c.party).upper() for c in earlier.candidates}
    out: dict[str, dict[int, int]] = {}
    for county, rows in race_calling_service.best_snapshots_by_county(db, earlier.id).items():
        for row in race_calling_service.best_snapshot_per_candidate(rows).values():
            target = by_party.get(parties.get(row.candidate_id))
            if target is not None:
                bucket = out.setdefault(county, {})
                bucket[target] = bucket.get(target, 0) + (row.votes or 0)
    return out or None


def assess_race(db, race: Race):
    """(assessment, current vote leader's candidate id) from what is stored now, or None."""
    latest = race_calling_service.statewide_latest_snapshots(db, race.id)
    totals = {row.candidate_id: row.votes for row in latest if row.votes is not None}
    if len(totals) < 2 or not sum(totals.values()):
        return None
    remaining = early_first_estimate.remaining_by_parish(db, race)
    bases = {row.reporting_basis for row in latest}
    if "counties_reporting" in bases or (remaining is None and bases != {"source_progress"}):
        return None                                        # no trustworthy measure of the vote still out (precincts reporting is not the share of the vote)
    counties = {}
    for county, rows in race_calling_service.best_snapshots_by_county(db, race.id).items():
        best = race_calling_service.best_snapshot_per_candidate(rows).values()
        counties[county] = ({row.candidate_id: row.votes or 0 for row in best}, next((row.pct_reporting for row in best), 0.0) or 0.0)
    expected = None
    if remaining is not None:
        first = first_round_by_candidate(db, race)
        if first:
            expected = us_call_model.expected_from_first_round(first, {k: v[0] for k, v in counties.items()})
    found = us_call_model.assess(counties, totals, next((row.pct_reporting for row in latest), None), remaining=remaining, expected=expected)
    if found is None:
        return None
    top = max(totals.values())
    leaders = [cid for cid, votes in totals.items() if votes == top]
    return (found, leaders[0]) if len(leaders) == 1 else None


class Caller:
    """Remembers, per race, what the model said at each update of its count (a restart only means the hold starts again)."""

    def __init__(self):
        self.steps: dict[int, list] = {}
        self.seen: dict[int, int] = {}
        self.leader: dict[int, int] = {}

    def cycle(self, db, now: datetime | None = None) -> list[Race]:
        from app.services.live_updater import _record_new_general_winner
        now = now or datetime.now(timezone.utc)
        races = eligible_races(db, now.date())
        if not races:
            return []
        newest = dict(db.query(ResultSnapshot.race_id, func.max(ResultSnapshot.id)).filter(ResultSnapshot.race_id.in_([r.id for r in races])).group_by(ResultSnapshot.race_id).all())
        called = []
        for race in races:
            if newest.get(race.id) is None:
                continue
            steps = self.steps.setdefault(race.id, [])
            if self.seen.get(race.id) != newest[race.id]:
                self.seen[race.id] = newest[race.id]
                found = assess_race(db, race)
                if found is None:
                    steps.clear()
                    continue
                self.leader[race.id] = found[1]
                if not steps or steps[-1][1] != found[0]:
                    steps.append((now, found[0]))
            if not steps:
                continue
            held = us_call_model.confirmed(steps + [(now, steps[-1][1])])
            if held is None or held[1] != self.leader.get(race.id):
                continue
            race.status, race.call_basis, race.called_at = RaceStatus.CALLED, CallBasis.MODEL_PROJECTION, now
            _record_new_general_winner(db, race)
            db.commit()
            LOG.warning("model call: race %s for candidate %s (%.0f%% of the expected vote in)", race.id, held[1], 100 * steps[-1][1]["share"])
            called.append(race)
        return called


async def run_forever(session_factory, broadcast) -> None:
    caller = Caller()

    def once():
        with session_factory() as db:
            return [(race.id, race.status.value, race.call_basis.value, bool(race.office.is_key_race)) for race in caller.cycle(db)]

    while True:
        try:
            for race_id, status, basis, key_race in await asyncio.to_thread(once):
                await broadcast({"type": "race_update", "race_id": race_id, "status": status, "call_basis": basis})
                if key_race:
                    await broadcast({"type": "ticker_interrupt", "race_id": race_id})
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("model call cycle failed")
        await asyncio.sleep(EVERY_SECONDS)
