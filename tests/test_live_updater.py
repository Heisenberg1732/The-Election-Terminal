"""Tests for live_updater's post-call county-backfill mechanism.

Unlike most of this test suite (which fakes Session with a model-keyed stub —
see test_routes_map.py's _MultiModelSession), the logic under test here IS
real query/filter behavior (which CALLED races fall inside the backfill
window, which counties are already covered), so these use a real in-memory
SQLite session via the app's actual models/Base instead of re-implementing
SQL filtering by hand.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import (
    AlaskaHouseDistrict,
    CallBasis,
    Candidate,
    County,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)
from app.services import live_updater
from app.services.results_provider import MockResultsProvider, RaceResultRecord

NOW = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)


def _make_db():
    # poll_once pushes plain DB calls to worker threads via asyncio.to_thread
    # (see its docstring), so the in-memory SQLite connection needs to be
    # usable across threads -- StaticPool keeps it as one shared connection
    # instead of a fresh (empty) :memory: db per thread.
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_florida(db, num_counties=3):
    db.add(State(fips="12", name="Florida", abbr="FL", timezone_ids="America/New_York"))
    for i in range(num_counties):
        db.add(County(fips=f"120{i}", state_fips="12", name=f"County {i}"))
    db.commit()


def _seed_alaska(db, num_districts=4):
    db.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    for i in range(num_districts):
        db.add(AlaskaHouseDistrict(district_number=f"{i+1:02d}", name=f"State House District {i+1}"))
    # AK's own County rows are real too (boroughs), independent of district count.
    db.add(County(fips="02013", state_fips="02", name="Aleutians East Borough"))
    db.commit()


def _make_race(db, race_id, office_type, state_fips, status, called_at=None, is_key_race=False, election_date=None):
    office = Office(id=race_id, type=office_type, state_fips=state_fips, is_key_race=is_key_race)
    db.add(office)
    db.flush()
    race = Race(
        id=race_id, office_id=office.id, election_type=ElectionType.GENERAL, party=None,
        election_date=election_date or NOW.date(), status=status,
        call_basis=CallBasis.MATH_CLINCHED if status == RaceStatus.CALLED else None,
        called_at=called_at, is_runoff=False, is_rcv=False,
    )
    db.add(race)
    db.flush()
    db.add(Candidate(id=race_id * 10 + 1, race_id=race.id, name="Rep Candidate", party="REP", withdrawn=False))
    db.add(Candidate(id=race_id * 10 + 2, race_id=race.id, name="Dem Candidate", party="DEM", withdrawn=False))
    db.commit()
    return race


def _make_primary_race(db, race_id, office_type, state_fips, status, party="REP"):
    office = Office(id=race_id, type=office_type, state_fips=state_fips, is_key_race=False)
    db.add(office)
    db.flush()
    race = Race(
        id=race_id, office_id=office.id, election_type=ElectionType.PRIMARY, party=party,
        election_date=NOW.date(), status=status, call_basis=None, called_at=None,
        is_runoff=False, is_rcv=False,
    )
    db.add(race)
    db.flush()
    db.add(Candidate(id=race_id * 10 + 1, race_id=race.id, name="Leader", party=party, withdrawn=False))
    db.add(Candidate(id=race_id * 10 + 2, race_id=race.id, name="Trailer", party=party, withdrawn=False))
    db.commit()
    return race


def _snap(db, race_id, county_fips, candidate_id, votes=100, pct_reporting=1.0, is_final=False, timestamp=None):
    db.add(ResultSnapshot(
        race_id=race_id, county_fips=county_fips, candidate_id=candidate_id, votes=votes,
        vote_pct=0.5, pct_reporting=pct_reporting, timestamp=timestamp or NOW, is_final=is_final,
    ))
    db.commit()


async def _noop_broadcast(msg):
    pass


class _RecordingBroadcast:
    def __init__(self):
        self.messages = []

    async def __call__(self, msg):
        self.messages.append(msg)


# ---------- _expected_county_unit_count ----------

def test_expected_county_unit_count_uses_alaska_house_districts_for_ak_senate_race():
    db = _make_db()
    _seed_alaska(db, num_districts=4)
    race = _make_race(db, 1, OfficeType.SENATE, "02", RaceStatus.CALLED, called_at=NOW)
    assert live_updater._expected_county_unit_count(db, race) == 4


def test_expected_county_unit_count_uses_county_table_for_ak_hypothetical_margin_race():
    db = _make_db()
    _seed_alaska(db, num_districts=4)
    race = _make_race(db, 1, OfficeType.HYPOTHETICAL_MARGIN, "02", RaceStatus.CALLED, called_at=NOW)
    assert live_updater._expected_county_unit_count(db, race) == 1  # the one real AK County (borough) row seeded


def test_expected_county_unit_count_uses_county_table_for_non_ak_race():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    assert live_updater._expected_county_unit_count(db, race) == 3


def test_expected_county_unit_count_none_for_district_scoped_house_race():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.HOUSE, "12", RaceStatus.CALLED, called_at=NOW)
    assert live_updater._expected_county_unit_count(db, race) is None


def test_called_races_needing_county_backfill_excludes_house_race_with_partial_coverage():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.HOUSE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=5))
    _snap(db, race.id, None, race.candidates[0].id, is_final=True)  # certified statewide total
    _snap(db, race.id, "1200", race.candidates[0].id)  # 1 of the state's 3 counties -- but district-scoped, so unbounded
    assert live_updater._called_races_needing_county_backfill(db, NOW) == []


# ---------- _covered_county_fips ----------

def test_covered_county_fips_dedupes_and_excludes_null():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id)
    _snap(db, race.id, "1200", race.candidates[1].id)  # same county, other candidate -- must not double-count
    _snap(db, race.id, None, race.candidates[0].id)  # statewide total -- must be excluded
    assert live_updater._covered_county_fips(db, race.id) == {"1200"}


def test_covered_county_fips_excludes_a_county_whose_latest_row_is_still_incomplete():
    # Real regression this guards (2026-08-20, Florida): a county's ONLY
    # recorded row can be a stale 0%-reporting placeholder from primary
    # night -- "has a row at all" must not be mistaken for "done", or a
    # county's real, later-complete data (Washington County, FL had real
    # 100%-reporting data sitting in Florida's own live feed) never gets
    # re-fetched once the race is CALLED.
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.GOVERNOR, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id, votes=0, pct_reporting=0.0)
    assert live_updater._covered_county_fips(db, race.id) == set()


def test_covered_county_fips_treats_the_latest_row_as_authoritative_over_an_older_complete_one():
    # A county that WAS complete earlier but has a newer, still-partial row
    # (e.g. a late recount reopened reporting) must not be considered done
    # just because an older row happened to show 100%.
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.GOVERNOR, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id, pct_reporting=1.0, timestamp=NOW - timedelta(hours=1))
    _snap(db, race.id, "1200", race.candidates[0].id, pct_reporting=0.5, timestamp=NOW)
    assert live_updater._covered_county_fips(db, race.id) == set()


def test_covered_county_fips_includes_a_county_marked_final_even_at_zero_pct_reporting():
    # A provider's own real is_final flag (e.g. Wyoming's per-county PbP
    # certification) is authoritative on its own -- pct_reporting is only
    # the fallback signal for providers that never set is_final at all.
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.GOVERNOR, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id, pct_reporting=0.0, is_final=True)
    assert live_updater._covered_county_fips(db, race.id) == {"1200"}


# ---------- _statewide_snapshot_complete / _race_needs_continued_polling ----------

def test_statewide_snapshot_complete_false_with_no_statewide_row_at_all():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id)  # county row only, no county_fips=None row
    assert live_updater._statewide_snapshot_complete(db, race.id) is False


def test_statewide_snapshot_complete_false_at_full_pct_without_certification():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=1.0)
    assert live_updater._statewide_snapshot_complete(db, race.id) is False


def test_statewide_snapshot_complete_uses_only_the_latest_statewide_row():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=1.0, timestamp=NOW - timedelta(hours=1))
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=0.8, timestamp=NOW)
    assert live_updater._statewide_snapshot_complete(db, race.id) is False


def test_race_needs_continued_polling_true_when_statewide_incomplete_even_with_full_county_coverage():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, "1200", race.candidates[0].id)  # the state's only county, complete
    assert live_updater._race_needs_continued_polling(db, race) is True  # no statewide row at all yet


def test_race_needs_continued_polling_false_once_statewide_and_every_county_are_both_complete():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, None, race.candidates[0].id, is_final=True)
    _snap(db, race.id, "1200", race.candidates[0].id)
    assert live_updater._race_needs_continued_polling(db, race) is False


# ---------- _called_races_needing_county_backfill ----------

def test_called_races_needing_county_backfill_throttles_uncertified_race_outside_window():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    too_old = NOW - live_updater.CALLED_COUNTY_BACKFILL_WINDOW - timedelta(days=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=too_old, election_date=too_old.date())
    live_updater._late_certification_checks.pop(race.id, None)
    assert live_updater._called_races_needing_county_backfill(db, NOW) == [race]
    assert live_updater._called_races_needing_county_backfill(db, NOW) == []
    live_updater._late_certification_checks.pop(race.id, None)


def test_called_races_needing_county_backfill_excludes_race_with_full_coverage():
    db = _make_db()
    _seed_florida(db, num_counties=2)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW)
    _snap(db, race.id, None, race.candidates[0].id, is_final=True)  # certified statewide total
    _snap(db, race.id, "1200", race.candidates[0].id)
    _snap(db, race.id, "1201", race.candidates[0].id)
    assert live_updater._called_races_needing_county_backfill(db, NOW) == []


def test_called_races_needing_county_backfill_excludes_non_called_race():
    db = _make_db()
    _seed_florida(db, num_counties=2)
    _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE, called_at=None)
    assert live_updater._called_races_needing_county_backfill(db, NOW) == []


def test_called_races_needing_county_backfill_includes_race_with_partial_coverage():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=5))
    _snap(db, race.id, "1200", race.candidates[0].id)  # only 1 of 3 real counties covered
    found = live_updater._called_races_needing_county_backfill(db, NOW)
    assert [r.id for r in found] == [race.id]


# ---------- _races_due_for_final_check ----------

def test_races_due_for_final_check_includes_a_called_race_whose_data_already_looks_complete():
    # The real gap this closes (see FINAL_CHECK_DELAY's own docstring):
    # _called_races_needing_county_backfill would already exclude this race
    # (pct_reporting reads 100%, so _race_needs_continued_polling is False)
    # even though it was never actually is_final=True -- the final-check
    # pass is deliberately NOT gated on "still looks incomplete".
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (NOW - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(
        db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED,
        called_at=NOW - timedelta(days=40), election_date=old_election,
    )
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=1.0)
    found = live_updater._races_due_for_final_check(db, NOW)
    assert [r.id for r in found] == [race.id]


def test_races_due_for_final_check_excludes_race_within_the_delay_window():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    recent_election = (NOW - live_updater.FINAL_CHECK_DELAY + timedelta(days=1)).date()
    _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, election_date=recent_election)
    assert live_updater._races_due_for_final_check(db, NOW) == []


def test_races_due_for_final_check_excludes_race_already_checked():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (NOW - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, election_date=old_election)
    race.final_check_completed_at = NOW - timedelta(days=1)
    db.commit()
    assert live_updater._races_due_for_final_check(db, NOW) == []


def test_races_due_for_final_check_includes_a_never_called_race():
    # Any status, not just CALLED -- a race with no live provider at all
    # (or one that never crossed this app's own clinch threshold) still
    # gets its one real final look.
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (NOW - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE, election_date=old_election)
    found = live_updater._races_due_for_final_check(db, NOW)
    assert [r.id for r in found] == [race.id]


# ---------- poll_once: backfill integration ----------

@pytest.mark.asyncio
async def test_poll_once_keeps_refreshing_outstanding_counties_without_touching_status_or_call_basis():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=5))
    _snap(db, race.id, "1200", race.candidates[0].id)  # county 1200 already covered; 1201 still outstanding

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", "1200", 999, 0.5, 1.0, False, NOW),  # already-covered county -- refreshed anyway
            RaceResultRecord("Rep Candidate", "1201", 500, 0.6, 1.0, False, NOW),  # outstanding county
            RaceResultRecord("Dem Candidate", "1201", 300, 0.4, 1.0, False, NOW),
        ]
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=NOW)

    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    covered = {s.county_fips for s in snaps}
    assert covered == {"1200", "1201"}
    # The whole state hasn't finished reporting yet (county 1202 is still
    # missing entirely, and there's no statewide total at all), so this
    # race stays in the continued-polling pass and every record the
    # provider returns gets written fresh -- same as ordinary LIVE polling
    # -- rather than only ever adding brand-new counties.
    assert len([s for s in snaps if s.county_fips == "1200"]) == 2
    assert len([s for s in snaps if s.county_fips == "1201"]) == 2

    db.refresh(race)
    assert race.status == RaceStatus.CALLED
    assert race.call_basis == CallBasis.MATH_CLINCHED  # untouched by continued polling
    assert race.called_at == (NOW - timedelta(days=5)).replace(tzinfo=None)  # untouched by continued polling

    continued_msgs = [m for m in broadcast.messages if m["race_id"] == race.id]
    assert len(continued_msgs) == 1
    assert continued_msgs[0]["status"] == "CALLED"


@pytest.mark.asyncio
async def test_poll_once_refreshes_a_county_stuck_at_a_stale_incomplete_snapshot():
    # Real regression this guards (2026-08-20, Florida): county 1200's
    # only existing row is a stale 0%-reporting placeholder from primary
    # night. Florida's real live feed already has complete, 100%-reporting
    # data for it -- this must get picked up and added as a fresh row,
    # not skipped as "already covered".
    db = _make_db()
    _seed_florida(db, num_counties=2)
    race = _make_race(db, 1, OfficeType.GOVERNOR, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=1))
    _snap(db, race.id, "1200", race.candidates[0].id, votes=0, pct_reporting=0.0, timestamp=NOW - timedelta(hours=1))

    fresh = NOW + timedelta(hours=1)
    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", "1200", 452, 0.53, 1.0, False, fresh),
            RaceResultRecord("Dem Candidate", "1200", 401, 0.47, 1.0, False, fresh),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=NOW)

    snaps = (
        db.query(ResultSnapshot)
        .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips == "1200")
        .order_by(ResultSnapshot.timestamp.desc())
        .all()
    )
    assert snaps[0].votes == 452  # the fresh, complete row is now latest
    assert snaps[0].pct_reporting == 1.0
    assert any(s.votes == 0 for s in snaps)  # the old stale row is kept, not deleted -- just superseded


@pytest.mark.asyncio
async def test_poll_once_refreshes_the_statewide_total_of_an_already_called_race():
    # Direct test of the user-facing behavior this was built for: a CALLED
    # race's own statewide tally keeps updating with real incoming votes,
    # not just its per-county detail, until the state is fully reported.
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=1))
    _snap(db, race.id, None, race.candidates[0].id, votes=1000, pct_reporting=0.9, timestamp=NOW - timedelta(hours=1))

    fresh = NOW
    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 1100, 0.6, 0.97, False, fresh),
            RaceResultRecord("Dem Candidate", None, 700, 0.4, 0.97, False, fresh),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=NOW)

    latest = (
        db.query(ResultSnapshot)
        .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None))
        .order_by(ResultSnapshot.timestamp.desc())
        .first()
    )
    assert latest.votes == 1100
    assert latest.pct_reporting == 0.97

    db.refresh(race)
    assert race.status == RaceStatus.CALLED  # a fresher statewide count never un-calls a real call


@pytest.mark.asyncio
async def test_poll_once_stops_polling_once_the_whole_state_has_finished_reporting():
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=5))
    _snap(db, race.id, None, race.candidates[0].id, is_final=True)  # certified statewide total
    _snap(db, race.id, "1200", race.candidates[0].id)  # the state's only county, already complete

    provider = MockResultsProvider({
        # If this race were still polled, the provider would answer -- its
        # presence here proves the race was correctly left out of the
        # continued-polling pass, not that the provider had nothing to say.
        race.id: [RaceResultRecord("Rep Candidate", "1200", 999, 0.5, 1.0, False, NOW)],
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=NOW)

    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    assert len(snaps) == 2  # nothing new written -- fully reported, so no longer polled at all
    assert broadcast.messages == []


@pytest.mark.asyncio
async def test_poll_once_keeps_checking_uncertified_race_outside_backfill_window():
    db = _make_db()
    _seed_florida(db, num_counties=2)
    too_old = NOW - live_updater.CALLED_COUNTY_BACKFILL_WINDOW - timedelta(days=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=too_old)
    _snap(db, race.id, "1200", race.candidates[0].id)

    provider = MockResultsProvider({
        race.id: [RaceResultRecord("Rep Candidate", "1201", 500, 0.6, 1.0, False, NOW)],
    })
    broadcast = _RecordingBroadcast()
    live_updater._late_certification_checks.pop(race.id, None)
    await live_updater.poll_once(db, provider, broadcast, now=NOW)

    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    assert len(snaps) == 2  # certification is still unknown: retain the late real count
    assert any(m.get('type') == 'race_update' for m in broadcast.messages)
    live_updater._late_certification_checks.pop(race.id, None)


@pytest.mark.asyncio
async def test_poll_once_sets_called_at_on_fresh_call():
    # Uses a real current timestamp for the fixtures and passes that SAME
    # clock into poll_once(now=...) -- the fixed NOW fixture would work just
    # as well; what matters is that fixture time and poll_once's clock agree
    # (they didn't, when poll_once still read the real clock itself -- see
    # its own docstring on the test rot that caused).
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=2)
    close_dt = real_now - timedelta(hours=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE)
    race.election_date = close_dt.date()
    db.add(PollClose(
        state_fips="12", election_date=close_dt.date(),
        local_close_time=close_dt.time(), timezone="UTC",
    ))
    db.commit()

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 900, 0.7, 1.0, True, real_now),
            RaceResultRecord("Dem Candidate", None, 300, 0.3, 1.0, True, real_now),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=real_now)

    db.refresh(race)
    assert race.status == RaceStatus.CALLED
    assert race.called_at is not None


@pytest.mark.asyncio
async def test_poll_once_never_calls_a_race_when_every_provider_record_is_unmatched():
    # Real regression this guards (2026-08-20, South Carolina): a provider
    # can return records for the WRONG contest entirely -- e.g. a shared
    # per-state config keyed only by office type, not party, returning a
    # REP-only contest's data for a DEM-party race. Every record is then
    # unmatched against race.candidates, and touched_final defaulting to
    # True (or clinched_from_records running on the wrong contest's raw
    # numbers) could previously mark the race CALLED off zero real data.
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=2)
    close_dt = real_now - timedelta(hours=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE)
    race.election_date = close_dt.date()
    db.add(PollClose(
        state_fips="12", election_date=close_dt.date(),
        local_close_time=close_dt.time(), timezone="UTC",
    ))
    db.commit()

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Totally Unrelated Person A", None, 900000, 0.75, 1.0, True, real_now),
            RaceResultRecord("Totally Unrelated Person B", None, 300000, 0.25, 1.0, True, real_now),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=real_now)

    db.refresh(race)
    assert race.status == RaceStatus.LIVE  # never CALLED off zero real matched candidates
    assert race.call_basis is None
    assert race.called_at is None
    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    assert snaps == []  # nothing written for either unmatched candidate


# ---------- poll_once: one-time final-check pass ----------

@pytest.mark.asyncio
async def test_poll_once_final_check_upgrades_call_basis_for_a_race_that_looks_done_but_isnt_final():
    # The real gap this closes: a statewide snapshot already at
    # pct_reporting=1.0 (but never actually is_final=True, e.g. real vote
    # counts entered by hand before this state had a live feed) drops out
    # of the county-backfill mechanism immediately (see
    # _race_needs_continued_polling) and would otherwise never get a real
    # check against the source again.
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (real_now - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(
        db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED,
        called_at=real_now - timedelta(days=60), election_date=old_election,
    )
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=1.0, timestamp=real_now - timedelta(days=60))

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 1100, 0.6, 1.0, True, real_now),
            RaceResultRecord("Dem Candidate", None, 700, 0.4, 1.0, True, real_now),
        ]
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=real_now)

    db.refresh(race)
    assert race.status == RaceStatus.CALLED
    assert race.call_basis == CallBasis.PROVIDER_FINAL  # upgraded by the real, certified-looking final check
    assert race.final_check_completed_at is not None

    latest = (
        db.query(ResultSnapshot)
        .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None))
        .order_by(ResultSnapshot.timestamp.desc())
        .first()
    )
    assert latest.votes == 1100  # the fresh final-check row, not the old hand-entered one

    final_check_msgs = [m for m in broadcast.messages if m["race_id"] == race.id]
    assert len(final_check_msgs) == 1


@pytest.mark.asyncio
async def test_poll_once_final_check_calls_a_race_that_was_never_called_before():
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (real_now - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE, election_date=old_election)

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 900, 0.9, 1.0, True, real_now),
            RaceResultRecord("Dem Candidate", None, 100, 0.1, 1.0, True, real_now),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=real_now)

    db.refresh(race)
    assert race.status == RaceStatus.CALLED
    assert race.call_basis == CallBasis.PROVIDER_FINAL
    assert race.final_check_completed_at is not None


@pytest.mark.asyncio
async def test_poll_once_final_check_does_not_double_fetch_a_race_already_polled_this_cycle():
    # A CALLED race that's both within the ordinary 45-day county-backfill
    # window AND due for its one-time final check must only be fetched
    # once per cycle -- the backfill pass's own fetch already IS this
    # race's final check.
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (real_now - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(
        db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED,
        called_at=real_now - timedelta(days=1), election_date=old_election,
    )
    # No statewide snapshot at all yet -- keeps this race inside the
    # ordinary county-backfill pass (_race_needs_continued_polling is True).

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 900, 0.9, 1.0, True, real_now),
            RaceResultRecord("Dem Candidate", None, 100, 0.1, 1.0, True, real_now),
        ]
    })

    await live_updater.poll_once(db, provider, _noop_broadcast, now=real_now)

    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    assert len(snaps) == 2  # one fetch's worth of records, not two
    db.refresh(race)
    assert race.final_check_completed_at is not None  # still marked done, even though not re-fetched


@pytest.mark.asyncio
async def test_poll_once_final_check_marks_completed_even_when_provider_has_nothing():
    # A "final check" is a one-time real attempt, not a retry-forever loop
    # -- a race with no live provider at all (or one that errors/returns
    # nothing) must still get final_check_completed_at set, or this pass
    # would keep re-querying it forever.
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)
    old_election = (real_now - live_updater.FINAL_CHECK_DELAY - timedelta(days=1)).date()
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, election_date=old_election)
    _snap(db, race.id, None, race.candidates[0].id, pct_reporting=1.0)

    provider = MockResultsProvider({})  # provider has no data for this race at all

    await live_updater.poll_once(db, provider, _noop_broadcast, now=real_now)

    db.refresh(race)
    assert race.final_check_completed_at is not None


# ---------- poll_once: general-candidate-derivation hook ----------

@pytest.mark.asyncio
async def test_poll_once_adds_a_math_clinched_primary_winner_to_the_general_race_and_broadcasts_it():
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)  # FL is not a majority-runoff state
    close_dt = real_now - timedelta(hours=1)
    race = _make_primary_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE)
    race.election_date = close_dt.date()
    db.add(PollClose(
        state_fips="12", election_date=close_dt.date(),
        local_close_time=close_dt.time(), timezone="UTC",
    ))
    db.commit()

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Leader", None, 800, 0.8, 0.9, False, real_now),
            RaceResultRecord("Trailer", None, 100, 0.1, 0.9, False, real_now),
        ]
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=real_now)

    db.refresh(race)
    assert race.status == RaceStatus.CALLED
    assert race.call_basis == CallBasis.MATH_CLINCHED

    general = (
        db.query(Race)
        .filter(Race.office_id == race.office_id, Race.election_type == ElectionType.GENERAL)
        .first()
    )
    assert general is not None
    assert [c.name for c in general.candidates] == ["Leader"]

    general_msgs = [m for m in broadcast.messages if m["race_id"] == general.id]
    assert len(general_msgs) == 1


@pytest.mark.asyncio
async def test_poll_once_never_derives_general_candidates_from_a_general_race():
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=2)
    close_dt = real_now - timedelta(hours=1)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.LIVE)
    race.election_date = close_dt.date()
    db.add(PollClose(
        state_fips="12", election_date=close_dt.date(),
        local_close_time=close_dt.time(), timezone="UTC",
    ))
    db.commit()

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Rep Candidate", None, 800, 0.8, 0.9, False, real_now),
            RaceResultRecord("Dem Candidate", None, 100, 0.1, 0.9, False, real_now),
        ]
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=real_now)

    # A GENERAL race never feeds a further stage -- no second GENERAL race
    # should ever get created off of it.
    generals = db.query(Race).filter(Race.office_id == race.office_id, Race.election_type == ElectionType.GENERAL).all()
    assert [r.id for r in generals] == [race.id]
    assert [m for m in broadcast.messages if m["race_id"] != race.id] == []


@pytest.mark.asyncio
async def test_poll_once_derivation_hook_runs_on_continued_backfill_polling_too():
    # A blanket primary's individual candidates can clinch their own top-N
    # spot well after the race's own coarse CALLED flag flips (see
    # race_calling_service.top_n_clinched_indices's own docstring) -- the
    # derivation hook must keep re-checking during the post-call
    # county-backfill pass, not just at the moment of the initial call.
    real_now = datetime.now(timezone.utc)
    db = _make_db()
    _seed_florida(db, num_counties=1)
    race = _make_primary_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED)
    race.called_at = real_now - timedelta(days=1)
    db.commit()

    provider = MockResultsProvider({
        race.id: [
            RaceResultRecord("Leader", None, 900, 0.9, 1.0, False, real_now),
            RaceResultRecord("Trailer", None, 100, 0.1, 1.0, False, real_now),
        ]
    })
    broadcast = _RecordingBroadcast()

    await live_updater.poll_once(db, provider, broadcast, now=real_now)

    general = (
        db.query(Race)
        .filter(Race.office_id == race.office_id, Race.election_type == ElectionType.GENERAL)
        .first()
    )
    assert general is not None
    assert [c.name for c in general.candidates] == ["Leader"]


# ---------- B02: run_forever must survive an unexpected poll-cycle failure ----------

class _FakeSession:
    def __init__(self):
        self.closed = False
        self.rolled_back = False

    def close(self):
        self.closed = True

    def rollback(self):
        self.rolled_back = True


async def test_run_forever_survives_a_poll_once_failure_and_retries(monkeypatch):
    # Confirmed-live bug this is a regression test for (B02): a previous
    # version of run_forever had no except clause at all, so a real
    # unexpected poll_once failure (a DB commit/derivation/broadcast
    # error -- never a provider fetch error, which poll_once already
    # handles itself) propagated straight out of this fire-and-forget
    # task and silently killed live-results refreshing for good.
    sessions: list[_FakeSession] = []

    def fake_session_factory():
        s = _FakeSession()
        sessions.append(s)
        return s

    call_count = 0

    async def fake_poll_once(db, provider, broadcast):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise RuntimeError("simulated DB commit failure")
        # Second call succeeds -- raise CancelledError-friendly stop by
        # cancelling the task from outside once we've proven the loop
        # survived the first failure and reached a second real cycle.

    monkeypatch.setattr(live_updater, "poll_once", fake_poll_once)
    monkeypatch.setattr(live_updater, "next_poll_interval", lambda db: timedelta(seconds=0))
    # FAILURE_RETRY_INTERVAL would otherwise make this test wait a real
    # minute between the simulated failure and the next cycle.
    monkeypatch.setattr(live_updater, "FAILURE_RETRY_INTERVAL", timedelta(seconds=0))

    task = asyncio.create_task(live_updater.run_forever(fake_session_factory, object(), None))
    for _ in range(200):
        if call_count >= 2:
            break
        await asyncio.sleep(0.01)
    assert call_count >= 2, "run_forever never reached a second poll cycle after the first one failed"

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Every session this loop created (including the one from the
    # failed first cycle) must have been closed, and the failed cycle's
    # own session must have been rolled back.
    assert all(s.closed for s in sessions)
    # (sessions[0] is now the short-lived probe that reads which election years are live; the poll session of the failed cycle is the next one.)
    assert any(s.rolled_back for s in sessions)


def test_a_race_called_before_its_election_day_is_still_polled_for_county_detail_on_that_day():
    db = _make_db()
    _seed_florida(db, num_counties=3)
    race = _make_race(db, 1, OfficeType.SENATE, "12", RaceStatus.CALLED, called_at=NOW - timedelta(days=60))     # an uncontested seat called months ahead, election today
    live_updater._late_certification_checks.pop(race.id, None)
    assert live_updater._called_races_needing_county_backfill(db, NOW) == [race]
    assert live_updater._called_races_needing_county_backfill(db, NOW) == [race]                                   # not throttled: election night is inside the window
