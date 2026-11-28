"""A provider written against one event (a primary results page) must not be asked about a November GENERAL race until its general feed has been verified."""
import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.models.election import ElectionType
from app.services import ncsbe_client, results_provider as rp
from app.services.results_provider import CompositeResultsProvider, RaceResultRecord, ResultsProvider

NOW = datetime(2026, 11, 4, tzinfo=timezone.utc)


class Stub(ResultsProvider):
    def __init__(self, ready):
        self.GENERAL_ELECTION_READY = ready
        self.calls = 0

    async def fetch_results(self, race):
        self.calls += 1
        return [RaceResultRecord("X", None, 1, 1.0, 1.0, False, NOW)]


def race(stage):
    return SimpleNamespace(office=SimpleNamespace(state_fips="20"), election_type=stage, election_date=date(2026, 11, 3))


def test_general_races_skip_unverified_providers_but_primaries_do_not():
    unverified, verified = Stub(False), Stub(True)
    composite = CompositeResultsProvider([unverified, verified])
    asyncio.run(composite.fetch_results(race(ElectionType.GENERAL)))
    assert unverified.calls == 0 and verified.calls == 1
    asyncio.run(composite.fetch_results(race(ElectionType.PRIMARY)))
    assert unverified.calls == 1                                              # a primary still reaches the primary-era providers


def test_a_general_with_only_unverified_providers_is_unavailable_not_wrong():
    only = Stub(False)
    assert asyncio.run(CompositeResultsProvider([only]).fetch_results(race(ElectionType.GENERAL))) is None and only.calls == 0


def test_the_providers_switched_on_for_generals_are_exactly_the_verified_ones():
    ready = {cls.__name__ for cls in vars(rp).values() if isinstance(cls, type) and issubclass(cls, ResultsProvider) and cls.GENERAL_ELECTION_READY}
    assert ready == {"APResultsProvider", "MockResultsProvider", "EnhancedVotingResultsProvider", "GeorgiaResultsProvider", "RhodeIslandV2ResultsProvider",
                     "ConnecticutResultsProvider", "OklahomaResultsProvider"}
    assert ncsbe_client.NcsbeResultsProvider.GENERAL_ELECTION_READY is True
    for name in ("KansasResultsProvider", "AlaskaResultsProvider", "FloridaResultsProvider", "CaliforniaResultsProvider", "WyomingResultsProvider", "ClarityResultsProvider",
                 "MichiganCountyResultsProvider", "DelawareResultsProvider", "NewHampshireResultsProvider", "MassachusettsResultsProvider", "RhodeIslandResultsProvider"):
        assert getattr(rp, name).GENERAL_ELECTION_READY is False, name


def test_coverage_for_a_general_counts_only_providers_that_will_actually_be_asked(monkeypatch):
    from datetime import date as d

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.db import Base
    from app.models.election import ClarityElection, EnhancedVotingElection, State
    from app.services import state_results_coverage as cov

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    for fips, abbr in (("19", "IA"), ("51", "VA")):
        db.add(State(fips=fips, name=abbr, abbr=abbr, timezone_ids="America/New_York"))
    db.add(ClarityElection(state_fips="19", election_id="1", site_code="IA", last_verified=d(2026, 8, 20), source_url="https://x"))
    db.add(EnhancedVotingElection(state_fips="51", base_url="https://x/api/elections/virginia", election_id="g", last_verified=d(2026, 10, 22), source_url="https://x"))
    db.commit()
    monkeypatch.setattr(cov, "_BESPOKE_COVERAGE", None)
    monkeypatch.setattr(cov, "_BESPOKE_GENERAL_COVERAGE", None)

    general = cov.covered_state_fips(db, general=True)
    primary = cov.covered_state_fips(db)
    assert {"37", "13", "44", "09", "40", "51"} <= general                     # NC, GA, RI, CT, OK and the configured Enhanced Voting state
    assert general.isdisjoint({"20", "02", "12", "06", "56", "10", "33", "25", "19"})   # primary-era providers and Iowa's Clarity primary are not "covered" for a general
    assert {"20", "02", "12", "06", "19"} <= primary                           # for primaries nothing changed
