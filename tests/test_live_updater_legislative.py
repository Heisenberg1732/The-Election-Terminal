"""State-legislative polling is enabled only where a provider has declared and verified support (ResultsProvider.state_legislative_states); everywhere else the updater
still leaves the thousands of legislative seats alone. Real in-memory database, frozen clock, stub providers."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from app.services import live_updater
from app.services.results_provider import CompositeResultsProvider, RaceResultRecord, ResultsProvider

NOW = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)                       # after every close on election night
ELECTION = datetime(2026, 11, 3, tzinfo=timezone.utc).date()


def make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for fips, abbr in (("37", "NC"), ("45", "SC")):
        db.add(State(fips=fips, name=abbr, abbr=abbr, timezone_ids="America/New_York"))
        db.add(PollClose(state_fips=fips, election_date=ELECTION, local_close_time=(NOW - timedelta(hours=6)).time(), timezone="UTC"))
    db.commit()
    return db


def add_race(db, race_id, office_type, state_fips, district=None, status=RaceStatus.LIVE):
    office = Office(id=race_id, type=office_type, state_fips=state_fips, district=district)
    db.add(office)
    db.flush()
    race = Race(id=race_id, office_id=office.id, election_type=ElectionType.GENERAL, party=None, election_date=ELECTION, status=status, is_runoff=False, is_rcv=False)
    db.add(race)
    db.flush()
    db.add(Candidate(id=race_id * 10 + 1, race_id=race.id, name="Rep Candidate", party="REP", withdrawn=False))
    db.add(Candidate(id=race_id * 10 + 2, race_id=race.id, name="Dem Candidate", party="DEM", withdrawn=False))
    db.commit()
    return race


class Records(ResultsProvider):
    """Returns the same two-candidate result for any race it is asked about, and remembers which races it was asked about."""

    def __init__(self, legislative=frozenset()):
        self._legislative = frozenset(legislative)
        self.asked = []

    def state_legislative_states(self):
        return self._legislative

    async def fetch_results(self, race):
        self.asked.append(race.id)
        return [RaceResultRecord("Rep Candidate", None, 600, 0.6, 0.5, False, NOW), RaceResultRecord("Dem Candidate", None, 400, 0.4, 0.5, False, NOW)]


async def nothing(_message):
    return None


def seed_all(db):
    add_race(db, 1, OfficeType.SENATE, "37")                                  # federal: always polled
    add_race(db, 2, OfficeType.STATE_LEG_LOWER, "37", "001")                  # NC House
    add_race(db, 3, OfficeType.STATE_LEG_UPPER, "37", "01")                   # NC Senate
    add_race(db, 4, OfficeType.STATE_LEG_LOWER, "45", "001")                  # SC House: no provider declares it


@pytest.mark.asyncio
async def test_by_default_no_legislative_race_is_polled():
    db = make_db()
    seed_all(db)
    provider = Records()
    await live_updater.poll_once(db, provider, nothing, now=NOW)
    assert sorted(provider.asked) == [1]


@pytest.mark.asyncio
async def test_a_declared_state_polls_its_legislative_races_and_only_its_own():
    db = make_db()
    seed_all(db)
    provider = Records({"37"})
    await live_updater.poll_once(db, provider, nothing, now=NOW)
    assert sorted(provider.asked) == [1, 2, 3]                                # NC House and Senate join; SC's House seat stays out
    stored = {row.race_id for row in db.query(ResultSnapshot).all()}
    assert stored == {1, 2, 3}                                                # real snapshots for the legislative seats (the district map shades from them)


@pytest.mark.asyncio
async def test_the_composite_declares_the_union_of_its_providers():
    composite = CompositeResultsProvider([Records({"37"}), Records({"49"}), Records()])
    assert composite.state_legislative_states() == frozenset({"37", "49"})
    assert ResultsProvider.state_legislative_states(Records()) == frozenset()


def test_the_north_carolina_provider_declares_north_carolina_only():
    from app.services.ncsbe_client import NcsbeResultsProvider

    assert NcsbeResultsProvider().state_legislative_states() == frozenset({"37"})
    assert Records().state_legislative_states() == frozenset()


def test_the_poll_interval_and_backfill_scopes_follow_the_same_declaration():
    db = make_db()
    add_race(db, 2, OfficeType.STATE_LEG_LOWER, "37", "001")
    assert live_updater.next_poll_interval(db) == live_updater.ALL_CALLED_INTERVAL                       # nothing but a legislative seat: nothing to poll
    assert live_updater.next_poll_interval(db, frozenset({"37"})) != live_updater.ALL_CALLED_INTERVAL    # declared: it is an active race
    assert live_updater._races_due_for_final_check(db, NOW + timedelta(days=60)) == []
    assert [r.id for r in live_updater._races_due_for_final_check(db, NOW + timedelta(days=60), frozenset({"37"}))] == [2]


@pytest.mark.asyncio
async def test_a_provider_without_the_method_still_works():
    class Legacy:
        async def fetch_results(self, race):
            return None

    assert live_updater._legislative_states(Legacy()) == frozenset()
    db = make_db()
    seed_all(db)
    await live_updater.poll_once(db, Legacy(), nothing, now=NOW)            # must not raise
