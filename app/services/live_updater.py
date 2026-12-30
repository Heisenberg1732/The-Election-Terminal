"""Background live-results polling.

Polls the configured ResultsProvider for every race whose polls have closed,
writes new ResultSnapshot rows, and broadcasts updates to connected
WebSocket clients. A CALLED race keeps being polled too -- see
_called_races_needing_county_backfill -- until its own statewide total and
every real county/district have themselves reached a genuine completion
signal (certified final statewide votes and completed local returns), not just until the moment it
was called.

Per CLAUDE.md: poll less frequently for races far from close, more
frequently in the hours around poll close, and back off once every real
region has finished reporting.
"""
from __future__ import annotations

import asyncio
import logging
import time as monotonic_time
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from sqlalchemy import or_, and_, event, func, true
from sqlalchemy.orm import Session, joinedload

from app.models.election import (
    STATE_LEGISLATIVE_OFFICE_TYPES,
    AlaskaHouseDistrict,
    CallBasis,
    County,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
)
from app.services import (
    city_elections,
    blanket_primary_states,
    calendar_service,
    certification_windows,
    certified_results,
    general_candidate_derivation,
    live_ops_metrics,
    race_calling_service,
    runoff_states,
)
from app.db import DEFAULT_ELECTION_YEAR
from app.services.job_registry import jobs
from app.services.results_provider import ResultsProvider

logger = logging.getLogger(__name__)

FAR_FROM_CLOSE_INTERVAL = timedelta(minutes=15)
NEAR_CLOSE_WINDOW = timedelta(hours=2)
NEAR_CLOSE_INTERVAL = timedelta(seconds=30)
FAST_LIVE_INTERVAL = timedelta(seconds=5)
_lane_metrics: dict[str, dict] = {}


def lane_snapshot():
    return {key: dict(value) for key, value in _lane_metrics.items()}


def _polling_lane_scope(db, now):
    """Disjoint writers: current general totals cannot wait on old primaries."""
    lane = db.info.get('poll_lane')
    if lane is None:
        return true()
    current = and_(Race.election_type == ElectionType.GENERAL,
        Race.election_date >= (now-timedelta(days=7)).date(), Race.election_date <= now.date(),
        # Alaska's 40 State House districts are one cached feed (AlaskaResultsProvider), so they ride the fast lane with the other general results; the other legislatures stay in the background lane.
        ~Race.office.has(Office.type.in_(tuple(STATE_LEGISLATIVE_OFFICE_TYPES))))
    legislative = and_(Race.election_type == ElectionType.GENERAL,
        Race.election_date >= (now-timedelta(days=7)).date(), Race.election_date <= now.date(),
        Race.office.has(Office.type.in_(tuple(STATE_LEGISLATIVE_OFFICE_TYPES))))
    if lane == 'fast': return current
    if lane == 'legislative': return legislative
    return ~(current | legislative)
ALL_CALLED_INTERVAL = timedelta(hours=1)

# How long after a race is CALLED we keep frequent checks of its provider for real
# per-county data that wasn't available yet at call time (e.g. Wyoming's
# precinct-by-precinct PDFs, which its Secretary of State doesn't publish
# until weeks after election night -- see CLAUDE.md's per-county-coverage
# rule and the real gap this closes). Bounded so this doesn't mean polling
# every CALLED race forever; 45 days comfortably covers real disclosed
# county-canvass/certification timelines. Afterward, uncertified races are
# checked hourly, in small batches, until actual final data is published.
CALLED_COUNTY_BACKFILL_WINDOW = timedelta(days=45)
# After the normal election-night/canvass window, keep looking for actual
# certification hourly. A source that only says "100% reporting" never ends
# tracking. These clocks throttle requests only; all vote history stays in DB.
_late_certification_checks: dict[int, float] = {}

# One real, unconditional re-check of a race's votes ~30 days after its own
# election_date -- user-directed standing rule (2026-08-22). Distinct from
# CALLED_COUNTY_BACKFILL_WINDOW above: that mechanism only keeps polling
# while a race's data still LOOKS incomplete (pct_reporting < 100% or a real
# county missing) and stops the moment it doesn't, which is exactly the gap
# this closes -- a statewide snapshot that already reads pct_reporting=1.0
# but was never actually is_final=True (e.g. real vote counts sourced and
# entered by hand before this app had a live feed for that state) drops out
# of the backfill mechanism immediately and would otherwise never get a real
# check against the source again, even though the source may have since
# published a corrected/certified count (late military-and-overseas or
# provisional ballots, a canvass correction, a recount). Applies to every
# race regardless of current status -- see _races_due_for_final_check --
# and runs exactly ONCE per race (Race.final_check_completed_at), never a
# recurring re-poll.
FINAL_CHECK_DELAY = timedelta(days=30)

BroadcastFn = Callable[[dict], Awaitable[None]]


def _poll_closes_by_state(db: Session) -> dict[str, list[PollClose]]:
    by_state: dict[str, list[PollClose]] = {}
    for pc in db.query(PollClose).all():
        by_state.setdefault(pc.state_fips, []).append(pc)
    return by_state


_DISTRICT_SCOPED_OFFICE_TYPES = frozenset({OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL, *STATE_LEGISLATIVE_OFFICE_TYPES})


# States whose House districts are polled on their own district's close time (owner decision 2026-11-03: Indiana -- most of the state closes at 6 PM ET, the
# Central-time counties an hour later). Other split states keep the state-wide rule until they are added here.
DISTRICT_POLL_CLOSE_STATES = None  # every split-timezone state now (owner decision 2026-11-03, after Indiana: calls must come as fast as the networks make them)


def _race_poll_closes(db: Session, race: Race, poll_closes_by_state: dict[str, list[PollClose]]) -> list[PollClose]:
    """The poll-close rows that decide when THIS race may be polled. A U.S. House race in a split-timezone state uses its own district's close times
    (calendar_service.poll_closes_for_district, the same rule the district map's status already uses): a district entirely in one zone can be polled
    when that zone closes, while a statewide race and a district the timezone line runs through still wait for the state's own rule (the last region's
    close unless the state reports progressively). Every other race, and any state with one close time, gets the whole state's rows exactly as before."""
    state_closes = poll_closes_by_state.get(race.office.state_fips, [])
    if race.office.type != OfficeType.HOUSE or not race.office.district or len({pc.timezone for pc in state_closes}) < 2:
        return state_closes
    try:
        return calendar_service.poll_closes_for_district(db, race.office.state_fips, f"{race.office.state_fips}{race.office.district}", state_closes)
    except Exception:                       # an unknown district/geometry problem must never delay a race: fall back to the state's own rows
        logger.exception("district poll-close lookup failed for race %s; using the state's rows", race.id)
        return state_closes


def _expected_county_unit_count(db: Session, race: Race, memo: dict | None = None) -> int | None:
    """Real total count of geographic units ResultSnapshot.county_fips should
    eventually cover for this race, so "is county coverage complete yet?" has
    a real denominator instead of a guess. Returns None when there's no cheap,
    accurate denominator to compare against (see HOUSE note below) -- callers
    must treat that as "can't tell, don't backfill this one," never as zero.

    Alaska's real Senate/House/Governor races key county_fips by
    AlaskaHouseDistrict.district_number (40 real districts), not County.fips
    -- see that model's own docstring. Every other statewide race (including
    AK's own HYPOTHETICAL_MARGIN scenario race) keys it by real County.fips.

    HOUSE/HOUSE_SPECIAL races are scoped to a single congressional district —
    a real subset of the state's counties, not all of them — so the state's
    full County count would almost always look "incomplete" even at 100% real
    coverage. The real per-district county set exists (counties_clipped_to_
    district, the same geometry the House map itself draws), but a district
    can genuinely clip through the sliver of a county with no real precincts
    in it, which would make a race that's actually fully reported look
    permanently short by one -- rather than risk that false-forever signal,
    district-scoped races are simply left out of the backfill check (real
    Wyoming/statewide-style delayed county certification, this feature's
    actual motivating case, is unaffected).
    """
    if race.office.type in _DISTRICT_SCOPED_OFFICE_TYPES:
        return None
    alaska_districts = race.office.state_fips == "02" and race.office.type != OfficeType.HYPOTHETICAL_MARGIN
    key = ("districts",) if alaska_districts else ("counties", race.office.state_fips)
    if memo is not None and key in memo:
        return memo[key]
    if alaska_districts:
        count = db.query(AlaskaHouseDistrict).count()
    else:
        count = db.query(County).filter(County.state_fips == race.office.state_fips).count()
    if memo is not None:
        memo[key] = count          # one COUNT per state per pass, not one per race (hundreds of races share ~51 states)
    return count


def _covered_county_fips(db: Session, race_id: int) -> set[str]:
    """Real county_fips values this race can be considered DONE for --
    not just "has at least one row ever" (a county whose only row is a
    stale 0%-reporting placeholder from primary night doesn't count),
    but "its own LATEST row is genuinely complete" (real is_final=True,
    or real pct_reporting >= 1.0 -- whichever signal this race's provider
    actually sets; most never set is_final at all, per every
    *ResultsProvider's own is_final docstring, so pct_reporting is the
    signal that actually matters day to day).

    Real, confirmed gap this closes (2026-08-20): Florida's own live feed
    had genuine, complete, 100%-reporting Washington County data available
    well after this app's Governor DEM primary (race 86) was CALLED --
    but the county's only recorded snapshot was a stale 0%-reporting
    placeholder from primary night, so the old "has any row at all" check
    already counted it "covered" and this app never re-fetched the real
    number that was sitting there the whole time.
    """
    local = (ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.isnot(None))
    newest = (db.query(ResultSnapshot.county_fips.label("fips"), func.max(ResultSnapshot.timestamp).label("at"))
              .filter(*local).group_by(ResultSnapshot.county_fips).subquery())
    # Only each county's newest rows are read: a long count keeps hundreds of thousands of older ones.
    rows = (db.query(ResultSnapshot.county_fips, ResultSnapshot.is_final, ResultSnapshot.pct_reporting, ResultSnapshot.reporting_basis)
            .join(newest, (ResultSnapshot.county_fips == newest.c.fips) & (ResultSnapshot.timestamp == newest.c.at))
            .filter(*local).order_by(ResultSnapshot.id).all())
    latest_by_county = {row.county_fips: row for row in rows}
    return {
        fips for fips, row in latest_by_county.items()
        if row.is_final or ((row.pct_reporting or 0.0) >= 1.0 and row.reporting_basis not in {"counties_reporting", "source_progress"})
    }


def _statewide_snapshot_complete(db: Session, race_id: int) -> bool:
    """True once this race's own LATEST statewide (county_fips IS NULL)
    snapshots have known vote totals, real final flags and complete reporting.
    A percentage alone never implies certification."""
    from app.services.vote_history import certified_complete
    return certified_complete(race_calling_service.statewide_latest_snapshots(db, race_id))


def _race_needs_continued_polling(db: Session, race: Race) -> bool:
    """True while a CALLED race still has real, expected data that hasn't
    reached its own real completion signal yet -- either the statewide
    total itself, or (for a race with a real, known expected county count)
    any individual real county. Drives keeping a race in the normal
    polling pass even after it's been called, so the statewide tally and
    per-county detail both keep refreshing until the whole state is
    genuinely done reporting -- not just until a call was made."""
    if not _statewide_snapshot_complete(db, race.id):
        return True
    expected = _expected_county_unit_count(db, race)
    if expected and len(_covered_county_fips(db, race.id)) < expected:
        return True
    return False


def _in_polling_scope(legislative_states: frozenset[str]):
    """SQL condition for the races the updater may touch: every non-legislative race, plus state-legislative races ONLY in states where a provider has declared support
    for them (ResultsProvider.state_legislative_states). Legislative seats number in the thousands, so they stay out of the sweeps everywhere else."""
    legislative = Race.office.has(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES))
    from app.services.ballot_measure_calls import registry as ballot_registry
    reviewed = ballot_registry()
    retired = [int(rid) for rid in {*reviewed.get('aliases', {}), *reviewed.get('excluded', {})}]
    active = ~Race.id.in_(retired)
    if not legislative_states:
        return active & ~legislative
    return active & or_(~legislative, Race.office.has(Office.state_fips.in_(sorted(legislative_states))))


def _legislative_states(provider) -> frozenset[str]:
    declared = getattr(provider, "state_legislative_states", None)
    return frozenset(declared()) if callable(declared) else frozenset()


def _called_races_needing_county_backfill(db: Session, now: datetime, legislative_states: frozenset[str] = frozenset()) -> list[Race]:
    """Called races with outstanding certification or local returns.

    Recent calls retain frequent checks. Older uncertified races use an
    hourly clock and at most eight background fetches per cycle.
    """
    recently_called = (
        db.query(Race)
        .options(joinedload(Race.office), joinedload(Race.candidates))
        .filter(
            Race.status == RaceStatus.CALLED,
            Race.called_at.isnot(None),
            _in_polling_scope(legislative_states),
            _polling_lane_scope(db, now),
        )
        .all()
    )
    selected = []
    clock = monotonic_time.monotonic()
    due = []
    for race in recently_called:
        called_at = race.called_at.replace(tzinfo=timezone.utc) if race.called_at.tzinfo is None else race.called_at
        # The window runs from the later of the call and the election itself: a seat called months ahead (an uncontested race) is still counted on election night.
        anchor = called_at
        if race.election_date is not None:
            election_start = datetime(race.election_date.year, race.election_date.month, race.election_date.day, tzinfo=timezone.utc)
            if election_start <= now:
                anchor = max(called_at, election_start)
        recent = anchor >= now - CALLED_COUNTY_BACKFILL_WINDOW
        if not recent and clock - _late_certification_checks.get(race.id, float('-inf')) < 3600:
            continue
        due.append((race, recent))
    # One bounded batch query rather than thousands of per-race history reads
    # for old primaries. Current election-night races retain first priority.
    from app.services.election_night_summary import latest_statewide_by_race
    from app.services.vote_history import certified_complete
    latest = latest_statewide_by_race(db, [race.id for race, _ in due])
    late_added = 0
    unit_counts: dict = {}
    for race, recent in due:
        certified = certified_complete(latest.get(race.id, []))
        if not recent and not certified and late_added >= 8:
            continue
        expected = _expected_county_unit_count(db, race, unit_counts) if recent and certified else None
        needs_local = bool(expected and len(_covered_county_fips(db, race.id)) < expected)
        if not certified or needs_local:
            selected.append(race)
            late_added += not recent
        if not recent:
            _late_certification_checks[race.id] = clock
    selected.sort(key=lambda race: (race.election_date != now.date(), race.election_type != ElectionType.GENERAL))
    return selected


def _races_due_for_final_check(db: Session, now: datetime, legislative_states: frozenset[str] = frozenset()) -> list[Race]:
    """Every race (any status -- CALLED or not) whose own election_date is
    at least FINAL_CHECK_DELAY in the past and hasn't had its one-time final
    check yet. Not scoped to "still looks incomplete" the way
    _called_races_needing_county_backfill is -- the whole point here is to
    check even a race whose data already looks done, since "looks done" and
    "is actually the source's final certified count" aren't the same real
    fact (see FINAL_CHECK_DELAY's own docstring)."""
    cutoff_date = (now - FINAL_CHECK_DELAY).date()
    # A race with a known legal certification deadline (see
    # certification_windows -- the Nov 3, 2026 general, per state) is due
    # just after THAT deadline instead of a flat 30 days, so a state that
    # certifies early is checked early and one that certifies late isn't
    # checked before its count can be final. Everything else keeps the
    # flat FINAL_CHECK_DELAY.
    candidates = (
        db.query(Race)
        .options(joinedload(Race.office).joinedload(Office.state), joinedload(Race.candidates))
        .filter(Race.final_check_completed_at.is_(None), Race.election_date <= now.date(), _in_polling_scope(legislative_states), _polling_lane_scope(db, now))
        .all()
    )
    due = []
    for race in candidates:
        state_abbr = race.office.state.abbr if race.office.state is not None else None
        certified_at = certification_windows.final_check_due_at(state_abbr, race.election_date)
        if certified_at is not None:
            if now >= certified_at:
                due.append(race)
        elif race.election_date <= cutoff_date:
            due.append(race)
    return due


def _requires_runoff_majority_for_call(race: Race) -> bool:
    """True only for an ordinary party primary's first round in a real
    majority-runoff state (see runoff_states.py) -- being unbeatable for
    1st place (plain plurality) isn't the same as being DECIDED there; a
    real outright majority is required. Never applies to a blanket/
    nonpartisan primary (race.party is None -- a fundamentally different
    top-N rule) or to a runoff race itself (always ~2 real candidates by
    construction, where plurality and majority are mathematically
    identical -- see is_majority_clinched's own docstring). Extracted so
    poll_once's main pass and the final-check pass (see
    _races_due_for_final_check) share the exact same real decision instead
    of two independently-maintained copies -- see the real regression
    _decide_call_from_records's own docstring cites for why this matters."""
    if race.office.state is not None and runoff_states.general_runoff_date(race.office.state.abbr, race.office.type, race.election_date) and not race.is_runoff:
        return True                                  # Louisiana's 2026 U.S. House open primary: a plurality leader is not a winner, a majority is
    if race.office.state is not None and not race.is_rcv and runoff_states.general_uses_rcv(race.office.state.abbr, race.office.type, race.election_date):
        return True                                  # Alaska's ranked-choice generals: a first-choice plurality is not a winner, a majority is (otherwise the tabulation decides)
    return (
        race.election_type == ElectionType.PRIMARY
        and not race.is_runoff
        and race.party is not None
        and race.office.state is not None
        and runoff_states.requires_runoff_majority(race.office.state.abbr)
    )


def _georgia_general_requires_runoff(race: Race, records: list) -> bool:
    """A complete candidate batch cannot award a Georgia seat by plurality."""
    if race.office.state_fips!='13' or race.election_type!=ElectionType.GENERAL or race.is_runoff or not runoff_states.general_runoff_date('GA',race.office.type,race.election_date):
        return False
    votes=[row.votes for row in records if row.county_fips is None and row.votes is not None]
    return bool(votes and sum(votes)>0 and max(votes)<=sum(votes)/2)


# A count watched by two sources: comparing only with the row currently shown re-inserted the other source's unchanged figures on every poll, for ever (one
# Connecticut race passed a million rows and its results took half a minute to load). So each source's last committed figures are remembered as well.
AGGREGATOR_SOURCES = ("nbc_general", "fox_general", "npr_general", "civicapi")
SENT_MEMORY_LIMIT = 400_000
_sent_by_source: dict[tuple, tuple] = {}


@event.listens_for(Session, "after_commit")
def _remember_sent(session) -> None:
    sent = session.info.pop("sent_by_source", None)
    if sent:
        if len(_sent_by_source) > SENT_MEMORY_LIMIT:
            _sent_by_source.clear()          # forgetting only costs one extra row per source
        _sent_by_source.update(sent)


@event.listens_for(Session, "after_rollback")
def _forget_sent(session) -> None:
    session.info.pop("sent_by_source", None)


def _authority(row) -> tuple:
    """How much of snapshot_selection.authority_order comes before the timestamp."""
    counted = row.pct_reporting if row.pct_reporting is not None and row.reporting_basis != "source_progress" else -1.0
    return (row.votes is not None, bool(row.is_final), counted)


def _figures(row) -> tuple:
    return (row.votes, row.vote_pct, row.pct_reporting, bool(row.is_final), row.reporting_basis)


def _adds_nothing(prior, rec, source: str | None, already_sent: bool) -> bool:
    """True when this source has already sent exactly these figures and another source's row is the one shown: writing them again is not news. The one
    repeat that is written: an official source taking the display back from a news-feed aggregator that disagrees with it at the same completeness."""
    if not already_sent or _authority(rec) > _authority(prior):
        return False
    if _authority(rec) < _authority(prior) or _figures(rec) == _figures(prior):
        return True
    aggregator = lambda name: (name or "").startswith(AGGREGATOR_SOURCES)
    return not (aggregator(prior.source_provider) and not aggregator(source))


def _write_matched_snapshots(
    db: Session, race: Race, records: list, log_context: str
) -> tuple[list, bool]:
    """Writes a fresh ResultSnapshot row for every provider record that
    actually matches one of this race's real Candidate rows, and reports
    back which records matched plus whether every one of them was itself
    is_final. Shared by every polling pass (the initial not-yet-CALLED
    pass, the post-call county-backfill pass, and the one-time final-check
    pass) so this exact matching rule -- and the real regression it guards,
    see the module-level `matched_records` discussion in poll_once's own
    history -- never drifts into independently-maintained copies. A
    provider can legitimately return records for the wrong contest
    entirely (e.g. a shared-state config keyed only by office type, not
    party -- confirmed live 2026-08-20: South Carolina's Clarity feed
    returned a REP-only Senate contest for a DEM-party race); an unmatched
    record is logged and otherwise ignored, never treated as real data for
    this race.

    A record identical to the current most authoritative stored row for
    its own (county_fips, candidate_id) -- same votes, vote_pct,
    pct_reporting, is_final -- is matched (still counted for touched_final)
    but NOT written again. Real, confirmed gap this closes (2026-08-27): an
    unconditional insert every poll cycle, forever, for a long-running live
    race is unbounded growth -- Alaska's 2026 Senate primary alone (still
    uncertified 9 days after its own election day, still being re-polled
    this whole time) had accumulated 1.27M+ real rows across its 40 House
    districts, slow enough that state_counties_geojson (the map's own
    per-district results fetch) took ~25s and read as "results aren't
    loading" even though the data itself was fine. A truly unchanged record
    adds nothing a reader could ever observe -- only more rows future
    queries have to sift through to find the one that matters.
    """
    candidates_by_name = {c.name: c for c in race.candidates}
    candidates_by_id = {c.id: c for c in race.candidates if not c.withdrawn}
    # A partially mapped cumulative batch corrupts denominators. Quarantine the
    # whole batch; the verified fallback can supply a complete coherent roster.
    if race.election_type == ElectionType.GENERAL and any((rec.candidate_id not in candidates_by_id if getattr(rec, "candidate_id", None) is not None
            else rec.candidate_external_id not in candidates_by_name) for rec in records):
        for rec in records:
            if rec.candidate_external_id not in candidates_by_name:
                live_ops_metrics.record_unmatched_candidate(race.office.state_fips, rec.candidate_external_id)
        logger.warning("quarantined incompletely mapped results batch for race %s", race.id)
        return [], False
    existing = race_calling_service.latest_snapshot_map(db, race.id)
    if certified_results.is_certified(existing.values()):
        return [], False                             # certified totals are held: a feed's election-night figures never replace them
    retained_winner_id = None
    winner_ids = set()
    if race.election_type == ElectionType.GENERAL and race.status == RaceStatus.CALLED:
        accepted = race_calling_service.statewide_latest_snapshots(db, race.id)
        winner_ids = {row.candidate_id for row in accepted if row.winner}
        statewide = [row for row in records if row.county_fips is None and row.votes is not None]
        top_votes = max((row.votes for row in statewide), default=0)
        leaders = [row for row in statewide if row.votes == top_votes]
        if len(winner_ids) == 1 and top_votes > 0 and len(leaders) == 1:
            leader = candidates_by_id.get(getattr(leaders[0], "candidate_id", None)) or candidates_by_name.get(leaders[0].candidate_external_id)
            if leader is not None and leader.id in winner_ids:
                retained_winner_id = leader.id
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import decide
        old_winner = next(iter(winner_ids)) if race.status == RaceStatus.CALLED and len(winner_ids) == 1 else None
        decision = decide(race, records, accepted_winner=old_winner)
        retained_winner_id = decision.candidate_id if decision else None
        for (county, _candidate), prior in existing.items():
            if county is None:
                desired = (prior.candidate_id == retained_winner_id) if decision else None
                if prior.winner != desired:
                    prior.winner = desired
    if _georgia_general_requires_runoff(race,records):
        retained_winner_id = None
        # Clear a superseded outright call even when the vote batch is otherwise
        # unchanged and the deduplication below correctly inserts no new rows.
        for (county,_candidate),prior in existing.items():
            if county is None:
                prior.winner=None
    state_fips = race.office.state_fips
    matched_records = []
    touched_final = True
    wrote_any = False
    for rec in records:
        candidate = candidates_by_id.get(rec.candidate_id) if getattr(rec, "candidate_id", None) is not None else candidates_by_name.get(rec.candidate_external_id)
        if candidate is None:
            logger.warning(
                "race %s %s: provider candidate %r has no matching Candidate row",
                race.id, log_context, rec.candidate_external_id,
            )
            live_ops_metrics.record_unmatched_candidate(state_fips, rec.candidate_external_id)
            continue
        matched_records.append(rec)
        touched_final = touched_final and rec.is_final
        prior = existing.get((rec.county_fips, candidate.id))
        if (
            prior is not None
            and prior.votes == rec.votes
            and prior.vote_pct == rec.vote_pct
            and prior.pct_reporting == rec.pct_reporting
            and prior.is_final == rec.is_final
            and prior.reporting_basis == rec.reporting_basis
            and getattr(prior, "source_provider", None) == getattr(rec, "source_provider", None)
        ):
            continue
        source = getattr(rec, "source_provider", None)
        winner = (candidate.id == retained_winner_id) if retained_winner_id is not None and rec.county_fips is None else None
        key = (id(db.get_bind()), race.id, source, rec.county_fips, candidate.id)
        sending = (*_figures(rec), winner)
        if prior is not None and _adds_nothing(prior, rec, source, _sent_by_source.get(key) == sending):
            continue
        db.info.setdefault("sent_by_source", {})[key] = sending
        # Monotonicity guard (see improvements.txt plan section 5e): a real
        # count can legitimately go DOWN (a county re-tabulates, a batch is
        # pulled back), so a decrease is still written -- but it's loud:
        # logged and recorded for the ops page, never silently accepted.
        if prior is not None and prior.votes is not None and rec.votes is not None and rec.votes < prior.votes:
            logger.warning(
                "race %s %s: %s votes went DOWN %s -> %s (county %s)",
                race.id, log_context, candidate.name, prior.votes, rec.votes, rec.county_fips,
            )
            live_ops_metrics.record_vote_regression(
                state_fips, race.id, candidate.name, rec.county_fips, prior.votes, rec.votes
            )
        db.add(ResultSnapshot(
            race_id=race.id,
            county_fips=rec.county_fips,
            candidate_id=candidate.id,
            votes=rec.votes,
            vote_pct=rec.vote_pct,
            pct_reporting=rec.pct_reporting,
            timestamp=rec.timestamp,
            is_final=rec.is_final,
            reporting_basis=rec.reporting_basis,
            source_published_at=rec.source_published_at,
            source_provider=source,
            # A call is an accepted decision, independent of the next batch's
            # counting progress. Don't lose its winner when unchanged totals
            # are replaced by a fresher snapshot.
            winner=winner,
        ))
        wrote_any = True
    if wrote_any:
        live_ops_metrics.record_change(state_fips)
    return matched_records, touched_final


def _record_new_general_winner(db: Session, race: Race) -> bool:
    """Persist the winner of a call already made by the existing call policy.

    This does not call a race. Seat bars require a stored winner, which the
    normal live ingestion path previously omitted. Multi-seat, primary and RCV
    contests retain their separate advancement/tabulation rules.
    """
    if race.status != RaceStatus.CALLED or race.election_type != ElectionType.GENERAL or race.is_rcv or (race.office.seats or 1) > 1:
        return False
    pending_winner_changes = any(isinstance(row, ResultSnapshot) and row.race_id == race.id and db.is_modified(row)
                                 for row in db.dirty)
    db.flush()
    rows = race_calling_service.statewide_latest_snapshots(db, race.id)
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import decide
        decision = decide(race, rows)
        if decision is None:
            return False
        changed = any(row.winner != (row.candidate_id == decision.candidate_id) for row in rows)
        for row in rows:
            row.winner = row.candidate_id == decision.candidate_id
        return changed or pending_winner_changes
    numeric = [r for r in rows if r.votes is not None]
    if not numeric or max(r.votes for r in numeric) <= 0:
        return False
    top = max(r.votes for r in numeric)
    leaders = [r.candidate_id for r in numeric if r.votes == top]
    changed = False
    if len(leaders) == 1 and not _georgia_general_requires_runoff(race, rows):
        for row in rows:
            is_winner = row.candidate_id == leaders[0]
            changed = changed or row.winner != is_winner
            row.winner = is_winner
    return changed


def _blanket_primary_advance_count(race: Race) -> int | None:
    """See race_calling_service.reconcile_status_from_sourced_results's own
    identical check -- a genuine nonpartisan blanket/jungle primary
    (Race.party is None, same detection routes_map._is_blanket_primary
    uses) has no single clinched-leader concept at all, only a top-N group
    that advances regardless of vote share."""
    if not (race.election_type == ElectionType.PRIMARY and race.party is None and len(race.candidates) > 1):
        return None
    if race.office.state is None:
        return None
    return blanket_primary_states.advance_count(race.office.state.abbr)


def _decide_call_from_records(
    race: Race, matched_records: list, touched_final: bool, requires_majority: bool
) -> tuple[RaceStatus, CallBasis | None]:
    """A provider's own certification always wins when it's there. Most of
    this app's scrapers never emit is_final=True at all though (see
    race_calling_service's module docstring) -- for those, fall back to
    this app's own real-arithmetic "mathematically impossible to catch up"
    check rather than leaving the race LIVE forever.

    requires_majority: a real, confirmed regression this guards
    (2026-08-22, South Carolina's real Aug 11 2026 US Senate special
    Republican primary): a leader sitting at ~33% with no majority (Darline
    Graham's real standing here) got wrongly marked CALLED the moment
    reporting crossed the clinch threshold, even though the race was
    genuinely still heading to its own real, already-scheduled runoff --
    see _requires_runoff_majority_for_call.

    A blanket primary (see _blanket_primary_advance_count) is checked via
    the real top-N-simultaneously-clinched rule instead of the single-
    winner one below -- real, confirmed gap this guards against recurring
    (2026-08-26): the offline reconciliation sweep
    (race_calling_service.reconcile_status_from_sourced_results) needed the
    exact same top-N branch added after nine of California's real 2026
    House primaries got stuck at LIVE for months once their own live
    provider stopped updating before ever reaching this exact check.
    """
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import decide
        decision = decide(race, matched_records)
        return (RaceStatus.CALLED, decision.basis) if decision else (RaceStatus.LIVE, None)
    if city_elections.is_city_race(race):
        # A city's mayoral race is called only on its feed's marks, as far as the city's own rule supports them (city_elections.decide): never by arithmetic.
        data = city_elections.city_file(race)
        race.city_verdict = city_elections.decide(race, data, matched_records) if data else {}
        return (RaceStatus.CALLED, CallBasis.NETWORK_PROJECTION) if race.city_verdict else (RaceStatus.LIVE, None)
    if _georgia_general_requires_runoff(race,matched_records):
        # Certification of first-round totals is not an outright seat award
        # when the legal majority threshold was not reached.
        return RaceStatus.LIVE,None
    if matched_records and touched_final:
        return RaceStatus.CALLED, CallBasis.PROVIDER_FINAL
    if race.election_type == ElectionType.GENERAL and ((getattr(race.office, "seats", None) or 1) > 1 or getattr(race, "is_rcv", False)):
        return RaceStatus.LIVE, None  # multi-seat/RCV totals require their own winner semantics
    if race.election_type == ElectionType.GENERAL:
        projected = [r for r in matched_records if getattr(r, "network_call", False) and r.county_fips is None]
        statewide = [r for r in matched_records if r.county_fips is None and r.votes is not None]
        if len(projected) == 1 and statewide:
            top = max(r.votes for r in statewide)
            leaders = [r for r in statewide if r.votes == top]
            if top > 0 and len(leaders) == 1 and leaders[0].candidate_id == projected[0].candidate_id:
                return RaceStatus.CALLED, CallBasis.NETWORK_PROJECTION       # the desk's call, backed by the vote leader
    advance_n = _blanket_primary_advance_count(race)
    if advance_n is not None:
        if matched_records and race_calling_service.is_top_n_clinched_from_records(matched_records, advance_n):
            return RaceStatus.CALLED, CallBasis.MATH_CLINCHED
        return RaceStatus.LIVE, None
    if matched_records and race_calling_service.clinched_from_records(
        matched_records, require_majority=requires_majority,
        complete_source_progress=race.office.type in STATE_LEGISLATIVE_OFFICE_TYPES,      # a legislative feed's own "count complete" supports a call (see _clinch_pct_reporting)
    ):
        return RaceStatus.CALLED, CallBasis.MATH_CLINCHED
    return RaceStatus.LIVE, None


async def _derive_general_candidates_if_primary(db: Session, race: Race, broadcast: BroadcastFn) -> None:
    """After fresh real snapshot data lands for a PRIMARY (first-round or
    runoff) race, check whether this app's own real-arithmetic clinch (or a
    provider's own sourced final result) now decides a winner/advancer with
    no sourced final data captured yet -- see
    general_candidate_derivation.derive_for_office -- and if so, upsert them
    onto the office's GENERAL race and push a live update for it (reusing
    the plain "race_update" message shape the frontend already refetches
    results on, just keyed to the GENERAL race's id instead of the PRIMARY
    race that triggered this). The same check also covers a
    majority-runoff-state primary whose top two just became simultaneously,
    mathematically locked in with no sourced final data yet -- a real
    runoff Race gets created/populated the same way (see
    general_candidate_derivation._runoff_eligible/_create_or_update_runoff)
    and gets the same live push, keyed to its own id.

    Deliberately NOT gated on this race's own CALLED transition: a blanket
    primary's individual candidates can clinch their own top-N spot well
    before the race's own coarse CALLED flag flips (see
    race_calling_service.top_n_clinched_indices's own docstring on exactly
    this point), so this needs to run on every poll that touches a PRIMARY
    race, not just a fresh call. GENERAL races (and a GENERAL runoff, which
    is terminal -- its winner just wins the seat, feeding nothing further)
    never reach this at all.
    """
    if city_elections.is_city_race(race):
        # The city's own rule says who goes on; the statewide derivation knows nothing of it.
        changed = await asyncio.to_thread(city_elections.apply_outcome, db, race, getattr(race, "city_verdict", {}))
        for race_id in changed:
            await broadcast({"type": "race_update", "race_id": race_id})
        return
    if race.election_type == ElectionType.GENERAL and not race.is_runoff and race.office.state is not None and runoff_states.general_runoff_date(race.office.state.abbr, race.office.type, race.election_date):
        # Louisiana's 2026 U.S. House open primary: once nobody can win outright and the top two are locked, the December runoff election is built (general_candidate_derivation.derive_open_primary_runoff).
        runoff_race_id = await asyncio.to_thread(general_candidate_derivation.derive_open_primary_runoff, db, race.office, False)
        if runoff_race_id is not None:
            await broadcast({"type": "race_update", "race_id": runoff_race_id})
        return
    if race.election_type != ElectionType.PRIMARY:
        return
    stats = await asyncio.to_thread(general_candidate_derivation.derive_for_office, db, race.office, False)
    if stats["general_race_id"] is not None and stats["candidates_added"] > 0:
        await broadcast({
            "type": "race_update",
            "race_id": stats["general_race_id"],
            "status": stats["general_race_status"],
            "call_basis": stats["general_race_call_basis"],
        })
    for runoff_race_id in stats["runoff_race_ids"]:
        await broadcast({"type": "race_update", "race_id": runoff_race_id})


def _race_context(race) -> dict:
    """What an open page needs to decide whether a race update concerns what it is showing (an additive part of the race_update message): the office, election type and state, so a primary or
    another office's update does not redraw an unrelated national map or district overview."""
    office = race.office
    return {"office_type": office.type.value, "election_type": race.election_type.value, "state_fips": office.state_fips, "district": office.district, "is_runoff": bool(race.is_runoff)}


_MAX_CONCURRENT_FETCHES = 20


async def _completed_fetches(fetch, races):
    """Publish ready races immediately; retain at most one bounded wave of tasks."""
    iterator = iter(races)
    pending = set()
    def fill():
        while len(pending) < _MAX_CONCURRENT_FETCHES:
            race = next(iterator, None)
            if race is None:
                break
            pending.add(asyncio.create_task(fetch(race)))
    fill()
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                try:
                    yield task.result()
                finally:
                    fill()
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def _fetch_one(provider: ResultsProvider, race: Race) -> tuple[Race, list | None]:
    state_fips = race.office.state_fips
    try:
        records = await provider.fetch_results(race)
    except NotImplementedError:
        return race, None  # provider not configured (e.g. no AP key) — stays "data unavailable"
    except Exception as exc:
        logger.exception("results fetch failed for race %s", race.id)
        live_ops_metrics.record_fetch_error(state_fips, f"race {race.id}: {exc.__class__.__name__}: {exc}")
        return race, None
    live_ops_metrics.record_fetch(state_fips, got_data=bool(records))
    return race, records


async def poll_once(
    db: Session, provider: ResultsProvider, broadcast: BroadcastFn, now: datetime | None = None
) -> None:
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
    aren't safe to parallelize on one Session) stay sequential.

    `now` is injectable so every time-gated pass below (poll-close
    gating, the CALLED_COUNTY_BACKFILL_WINDOW, FINAL_CHECK_DELAY) can be
    tested against a frozen clock -- confirmed-live test rot (2026-10-09):
    tests that seeded fixtures against a fixed date but let this read the
    real clock started failing on their own ~30 days later, once real time
    carried their seeded races into the one-time final-check window."""
    if now is None:
        now = datetime.now(timezone.utc)
    legislative_states = _legislative_states(provider)
    races = await asyncio.to_thread(
        lambda: db.query(Race)
        .options(joinedload(Race.office).joinedload(Office.state), joinedload(Race.candidates))
        .filter(Race.status != RaceStatus.CALLED, _in_polling_scope(legislative_states), _polling_lane_scope(db, now))
        .all()
    )
    poll_closes_by_state = await asyncio.to_thread(_poll_closes_by_state, db)

    # Uses the same effective-close rule as effective_status -- the FIRST
    # region's close for a state confirmed to report progressively (e.g.
    # Kentucky), otherwise (the default) the LAST region's close, since a
    # state that withholds results until fully closed genuinely has
    # nothing to fetch before then. See calendar_service's module
    # docstring / PollClose.reports_progressively.
    # Coverage checks read provider registries/configuration. Thousands of
    # synchronous checks must not stall HTTP/WebSocket handling on this loop.
    covered = await asyncio.to_thread(lambda: [race for race in races
        if race.office.type not in STATE_LEGISLATIVE_OFFICE_TYPES
        or getattr(provider, 'covers_race', lambda r: True)(race)])
    pollable = []
    for race in covered:
        race_closes = await asyncio.to_thread(_race_poll_closes, db, race, poll_closes_by_state)
        effective_close = calendar_service.effective_poll_close_dt(race.election_date, race_closes)
        if effective_close is not None and now >= effective_close:
            pollable.append(race)

    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_FETCHES)

    async def _bounded_fetch(race: Race) -> tuple[Race, list | None]:
        async with semaphore:
            return await _fetch_one(provider, race)

    pollable.sort(key=lambda race: (race.election_date != now.date(), race.election_type != ElectionType.GENERAL,
                                   race.office.type in STATE_LEGISLATIVE_OFFICE_TYPES))
    already_fetched_ids = set()
    async for race, records in _completed_fetches(_bounded_fetch, pollable):
        already_fetched_ids.add(race.id)
        if records is None:
            continue  # not configured, errored, or provider has no data — never fabricated

        previous_status, previous_basis = race.status, race.call_basis
        matched_records, touched_final = await asyncio.to_thread(_write_matched_snapshots, db, race, records, "poll")
        # Rows added for this race and not yet flushed: _write_matched_snapshots writes nothing for a record identical to what is stored, so none means nothing changed.
        wrote_snapshots = any(isinstance(pending, ResultSnapshot) and pending.race_id == race.id for pending in db.new)

        # Never runs at all once already CALLED (see the outer query's
        # `Race.status != RaceStatus.CALLED` filter), so a math-clinched
        # call can never later get silently relabeled.
        new_status, call_basis = _decide_call_from_records(
            race, matched_records, touched_final, _requires_runoff_majority_for_call(race)
        )
        if race.status != new_status:
            race.status = new_status
            race.call_basis = call_basis
            if new_status == RaceStatus.CALLED:
                race.called_at = now
                await asyncio.to_thread(_record_new_general_winner, db, race)

        await asyncio.to_thread(db.commit)

        # Clients re-read a race's results when told it changed, so an unchanged poll (identical numbers, same status and call basis) sends nothing (identical data must
        # not cost every open page a refetch).
        if wrote_snapshots or race.status != previous_status or race.call_basis != previous_basis:
            await broadcast({
                "type": "race_update",
                "race_id": race.id,
                "status": race.status.value,
                "call_basis": race.call_basis.value if race.call_basis else None,
                **_race_context(race),
            })

        # Every race entering this loop is non-CALLED (see the outer filter
        # above), so this only fires on a fresh call — lets the ticker
        # immediately interrupt for a marquee (key) race instead of waiting
        # for its next ~25s poll (see app/static/js/ticker.js).
        if new_status == RaceStatus.CALLED and race.office.is_key_race:
            await broadcast({"type": "ticker_interrupt", "race_id": race.id})

        if matched_records:
            await _derive_general_candidates_if_primary(db, race, broadcast)

    # A race being CALLED doesn't mean the whole state is done reporting --
    # the statewide total itself can still be short of 100% (e.g. late
    # mail/provisional ballots), and real per-county/per-district detail
    # can still be outstanding (e.g. Wyoming's precinct-by-precinct PDFs,
    # published weeks after election night). Keep polling those races
    # within a bounded window so BOTH the statewide tally and per-county
    # detail keep refreshing until the whole state is genuinely done
    # reporting, not just until the moment a call was made. This never
    # regresses race.status (every race entering this loop is already
    # CALLED, and stays that way) -- the one thing it CAN still update is
    # call_basis, and only to upgrade it to PROVIDER_FINAL once the
    # provider itself certifies (its own certification always wins, same
    # rule as a fresh call above); the arithmetic clinch check never
    # re-runs here, so a real call can never be silently un-called by a
    # later data blip.
    continued_races = await asyncio.to_thread(_called_races_needing_county_backfill, db, now, legislative_states)
    async for race, records in _completed_fetches(_bounded_fetch, continued_races):
        already_fetched_ids.add(race.id)
        if not records:
            continue  # not configured, errored, or provider has no data — never fabricated

        previous_basis = race.call_basis
        matched_records, touched_final = await asyncio.to_thread(_write_matched_snapshots, db, race, records, "continued poll")
        wrote_snapshots = any(isinstance(pending, ResultSnapshot) and pending.race_id == race.id for pending in db.new)
        if not matched_records:
            continue  # provider answered, but for a different contest entirely -- see the matching guard above

        if touched_final and race.call_basis != CallBasis.PROVIDER_FINAL:
            race.call_basis = CallBasis.PROVIDER_FINAL

        supported_status, _ = _decide_call_from_records(
            race, matched_records, touched_final, _requires_runoff_majority_for_call(race)
        )
        winner_changed = False
        if supported_status == RaceStatus.CALLED:
            winner_changed = await asyncio.to_thread(_record_new_general_winner, db, race)

        await asyncio.to_thread(db.commit)
        if wrote_snapshots or winner_changed or race.call_basis != previous_basis:
            await broadcast({
                "type": "race_update",
                "race_id": race.id,
                "status": race.status.value,
                "call_basis": race.call_basis.value if race.call_basis else None,
                **_race_context(race),
            })

        await _derive_general_candidates_if_primary(db, race, broadcast)

    # One real, unconditional final check per race, ~30 days after its own
    # election_date, regardless of current status or how complete its data
    # already looks (see FINAL_CHECK_DELAY's own docstring for the real gap
    # this closes). A race already fetched earlier in THIS same cycle
    # (either pass above) already got its real look just now -- no need to
    # hit the provider for it twice in one cycle, just record that its
    # final check happened via this cycle's own fetch.
    due_for_final_check = await asyncio.to_thread(_races_due_for_final_check, db, now, legislative_states)
    to_fetch = [race for race in due_for_final_check if race.id not in already_fetched_ids]
    async for race, records in _completed_fetches(_bounded_fetch, to_fetch):
        if records is None:
            continue  # not configured, errored, or provider has no data — never fabricated

        matched_records, touched_final = await asyncio.to_thread(_write_matched_snapshots, db, race, records, "final check")
        if not matched_records:
            continue  # provider answered, but for a different contest entirely -- see the matching guard above

        if race.status == RaceStatus.CALLED:
            # Never regress an already-CALLED race's status -- same
            # one-way-upgrade-only rule the county-backfill pass above
            # uses, just reached here instead of the backfill window/
            # coverage-completeness gate that pass is scoped by.
            if touched_final and race.call_basis != CallBasis.PROVIDER_FINAL:
                race.call_basis = CallBasis.PROVIDER_FINAL
            supported_status, _ = _decide_call_from_records(
                race, matched_records, touched_final, _requires_runoff_majority_for_call(race)
            )
            if supported_status == RaceStatus.CALLED:
                await asyncio.to_thread(_record_new_general_winner, db, race)
        else:
            # A race that somehow never got called by the normal polling
            # pass (no provider configured until now, or ran out of real
            # signal) gets the exact same real call decision here that it
            # would have gotten from an ordinary poll.
            new_status, call_basis = _decide_call_from_records(
                race, matched_records, touched_final, _requires_runoff_majority_for_call(race)
            )
            if race.status != new_status:
                race.status = new_status
                race.call_basis = call_basis
                if new_status == RaceStatus.CALLED:
                    race.called_at = now
                    await asyncio.to_thread(_record_new_general_winner, db, race)

        await asyncio.to_thread(db.commit)
        await broadcast({
            "type": "race_update",
            "race_id": race.id,
            "status": race.status.value,
            "call_basis": race.call_basis.value if race.call_basis else None,
            **_race_context(race),
        })
        await _derive_general_candidates_if_primary(db, race, broadcast)

    # Marks the check as done for EVERY due race, including one skipped
    # above because this same cycle's earlier passes already fetched it,
    # and one the provider had nothing real to say about -- a "final check"
    # is a one-time real attempt, not a retry-until-something-happens loop;
    # a race with no live provider at all still needs this marked so this
    # pass doesn't keep re-querying it forever.
    if due_for_final_check:
        for race in due_for_final_check:
            race.final_check_completed_at = now
        await asyncio.to_thread(db.commit)


def next_poll_interval(db: Session, legislative_states: frozenset[str] = frozenset()) -> timedelta:
    """Adaptive interval: tighter near poll-close/while races are live, looser otherwise."""
    now = datetime.now(timezone.utc)
    active_races = (
        db.query(Race)
        .options(joinedload(Race.office))
        .filter(Race.status != RaceStatus.CALLED, _in_polling_scope(legislative_states), _polling_lane_scope(db, now))
        .all()
    )
    if not active_races:
        return ALL_CALLED_INTERVAL

    poll_closes_by_state = _poll_closes_by_state(db)
    for race in active_races:
        poll_closes = _race_poll_closes(db, race, poll_closes_by_state)
        closes = calendar_service.poll_close_datetimes(race.election_date, poll_closes)
        for close_dt in closes:
            if race.status == RaceStatus.LIVE:
                return NEAR_CLOSE_INTERVAL
            if abs(close_dt - now) <= NEAR_CLOSE_WINDOW:
                return NEAR_CLOSE_INTERVAL

    return FAR_FROM_CLOSE_INTERVAL


# Real backoff before retrying after an unexpected poll-cycle failure
# (DB write/derivation/broadcast error -- provider FETCH errors are
# already handled inside poll_once itself and never reach here) -- short
# enough that live results resume quickly once the underlying problem
# clears, long enough not to hammer a genuinely struggling DB/provider
# in a tight loop.
FAILURE_RETRY_INTERVAL = timedelta(minutes=1)


# A later election cycle joins the poller this long before its first race (primaries and conventions can be called the same night they are held).
CYCLE_LOOKAHEAD = timedelta(days=45)


def cycle_years(db: Session, now: datetime) -> list[int]:
    """The election years the poller must look at right now: the default (2026-and-earlier) scope always, plus each later year that has a race not yet CALLED
    whose date is on or before now + CYCLE_LOOKAHEAD. The ordinary session scope (app/db.py) hides every other year from a query, which is why a 2027 race
    was never polled; the statement here opts out of that scope only to read the dates, never to read results. Far-future years and called races add nothing."""
    dates = [d for (d,) in db.query(Race.election_date).filter(Race.status != RaceStatus.CALLED).distinct().execution_options(all_election_years=True)]
    horizon = (now + CYCLE_LOOKAHEAD).date()
    years = {DEFAULT_ELECTION_YEAR}
    years.update(d.year for d in dates if d.year > DEFAULT_ELECTION_YEAR and d <= horizon)
    return sorted(years)


async def poll_cycle(session_factory, provider: ResultsProvider, broadcast: BroadcastFn, now: datetime | None = None, *, lane: str | None = None) -> timedelta:
    """One full poll cycle across every live election year, each in its own session scoped to that year. Returns the wait before the next cycle: the
    tightest cadence any year needs, or the failure retry interval if any year failed (one year failing never skips the others)."""
    given_now = now
    now = now or datetime.now(timezone.utc)
    probe = session_factory()
    try:
        years = await asyncio.to_thread(cycle_years, probe, now)
    except Exception:
        # Not knowing which later years are live must never stop the default cycle from being polled.
        logger.exception("Could not determine the live election years; polling the default cycle only")
        years = [DEFAULT_ELECTION_YEAR]
    finally:
        probe.close()
    intervals: list[timedelta] = []
    for year in years:
        db = session_factory()
        # Fetch tasks and queued enrichment use the already-loaded race data.
        # Expiring every race after each commit otherwise triggers lazy loads
        # on the event loop and can race the next worker-thread transaction.
        db.expire_on_commit = False
        if lane is not None:
            db.info['poll_lane'] = lane
        if year != DEFAULT_ELECTION_YEAR:
            db.info["election_year"] = year
        try:
            await (poll_once(db, provider, broadcast, given_now) if given_now is not None else poll_once(db, provider, broadcast))
            if lane in (None, 'legislative'):
                await _call_uncontested_legislative(db, broadcast)
            legislative_states = _legislative_states(provider)
            # The extra argument is only passed when a provider declared legislative states (the common case calls next_poll_interval(db) exactly as before).
            intervals.append(await asyncio.to_thread(next_poll_interval, db, legislative_states) if legislative_states else await asyncio.to_thread(next_poll_interval, db))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Live-results poll for election year %s failed -- retrying in %s", year, FAILURE_RETRY_INTERVAL)
            intervals.append(FAILURE_RETRY_INTERVAL)
            try:
                await asyncio.to_thread(db.rollback)
            except Exception:
                logger.exception("Rollback itself failed during live-results error recovery")
        finally:
            db.close()
    if lane == 'fast':
        return FAST_LIVE_INTERVAL
    if lane == 'legislative':
        return timedelta(seconds=30)
    return min(intervals)


async def _call_uncontested_legislative(db: Session, broadcast: BroadcastFn) -> None:
    """Calls state legislative seats nobody is running against (see race_calling_service.call_uncontested_legislative_races) and tells open pages, like any other call."""
    called = await asyncio.to_thread(race_calling_service.call_uncontested_legislative_races, db)
    # Plainly decided contests whose feed has gone quiet (race_calling_service.call_clear_legislative_races; it throttles itself).
    called = [*called, *await asyncio.to_thread(race_calling_service.call_clear_legislative_races, db)]
    for race in called:
        await broadcast({"type": "race_update", "race_id": race.id, "status": race.status.value,
                         "call_basis": race.call_basis.value if race.call_basis else None, **_race_context(race)})


async def run_forever(session_factory, provider: ResultsProvider, broadcast: BroadcastFn) -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever(...)) at startup.

    Confirmed-live bug this fixes (code-bug review, 2026-10-05, B02): a
    previous version of this loop had no except clause at all around
    poll_once/next_poll_interval -- any unexpected failure there (a DB
    commit error, a derivation bug, a broadcast failure; provider fetch
    errors are already handled inside poll_once itself) propagated
    straight out of this fire-and-forget asyncio.create_task'd coroutine
    and silently killed it for good, with nothing in app/main.py ever
    restarting it -- live results would stop refreshing for the rest of
    that server process's life while the rest of the app kept running
    normally, giving no visible sign anything had broken.
    """
    if getattr(provider,'supports_fast_lane',False):
        await asyncio.gather(_run_lane(session_factory,provider,broadcast,'fast'),
                             _run_lane(session_factory,provider,broadcast,'legislative'),
                             _run_lane(session_factory,provider,broadcast,'background'))
        return
    await _run_lane(session_factory,provider,broadcast)


async def _run_lane(session_factory, provider, broadcast, lane=None):
    while True:
        started = monotonic_time.monotonic()
        interval = FAILURE_RETRY_INTERVAL
        try:
            interval = await poll_cycle(session_factory, provider, broadcast, lane=lane) if lane else await poll_cycle(session_factory,provider,broadcast)
            if lane in (None,'fast'): jobs.beat("live_results", next_in_seconds=interval.total_seconds())
            if lane: _lane_metrics[lane] = dict(last_success=datetime.now(timezone.utc).isoformat(),
                cycle_seconds=round(monotonic_time.monotonic()-started,3),target_interval_seconds=interval.total_seconds())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Live-results poll cycle failed -- retrying in %s", FAILURE_RETRY_INTERVAL)
            if lane in (None,'fast'): jobs.beat("live_results", error=exc, next_in_seconds=interval.total_seconds())
            if lane: _lane_metrics[lane] = dict(error=type(exc).__name__,cycle_seconds=round(monotonic_time.monotonic()-started,3))
        # The cycle duration is part of the cadence, not an extra hidden delay.
        delay = max(.1,interval.total_seconds()-(monotonic_time.monotonic()-started)) if lane in ('fast','legislative') else interval.total_seconds()
        await asyncio.sleep(delay)
