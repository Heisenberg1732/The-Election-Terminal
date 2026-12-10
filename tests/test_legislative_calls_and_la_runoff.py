"""Why state legislative races sat uncalled at 100% (uncontested seats were never called; a feed's own "count complete" could not support a call) and Louisiana's 2026 U.S. House
majority-or-runoff rule. Real in-memory database, synthetic races only."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services import election_night_summary, live_updater, race_calling_service, runoff_states
from app.services.results_provider import RaceResultRecord

NOW = datetime(2026, 11, 4, 6, 0, tzinfo=timezone.utc)
ELECTION = date(2026, 11, 3)


def rec(name, votes, pct=1.0, basis="source_progress"):
    return RaceResultRecord(name, None, votes, 0.0, pct, False, NOW, reporting_basis=basis)


def test_a_feed_that_says_the_count_is_complete_supports_a_legislative_call():
    wide = [rec("a", 6000), rec("b", 4000)]
    assert race_calling_service.clinched_from_records(wide, complete_source_progress=True) is True


def test_the_civic_feeds_own_complete_figure_of_99_9_percent_counts_as_complete():
    assert race_calling_service.clinched_from_records([rec("a", 6000, 0.999), rec("b", 4000, 0.999)], complete_source_progress=True) is True


def test_without_the_legislative_opt_in_an_estimate_still_never_supports_a_call():
    assert race_calling_service.clinched_from_records([rec("a", 6000), rec("b", 4000)]) is False


def test_a_partial_estimate_never_supports_a_call():
    assert race_calling_service.clinched_from_records([rec("a", 6000, 0.97), rec("b", 4000, 0.97)], complete_source_progress=True) is False


def test_a_county_count_never_supports_a_call_even_at_100_percent():
    assert race_calling_service.clinched_from_records([rec("a", 6000, 1.0, "counties_reporting"), rec("b", 4000, 1.0, "counties_reporting")], complete_source_progress=True) is False


def test_a_complete_count_inside_the_safety_margin_stays_uncalled():
    assert race_calling_service.clinched_from_records([rec("a", 5010), rec("b", 4990)], complete_source_progress=True) is False


def test_runoff_rule_is_louisiana_house_2026_only():
    assert runoff_states.general_runoff_date("LA", OfficeType.HOUSE, ELECTION) == date(2026, 12, 12)
    assert runoff_states.general_runoff_date("LA", OfficeType.SENATE, ELECTION) is None
    assert runoff_states.general_runoff_date("LA", OfficeType.HOUSE, date(2028, 11, 7)) is None
    assert runoff_states.general_runoff_date("TX", OfficeType.HOUSE, ELECTION) is None


@pytest.mark.parametrize("votes,pct,final,expected", [
    ([40789, 39131, 33366, 32902, 28160], 0.99, False, True),     # LA-5: leader at 18% with the count nearly done
    ([159890, 89348, 9776, 4279], 0.99, False, False),            # LA-1: a majority is reachable (and reached)
    ([5000, 4900, 100], 0.40, False, False),                      # too little counted to say
    ([4900, 4800, 300], 1.0, True, True),                         # a final count with no majority
    ([5100, 4800, 100], 1.0, True, False),                        # a final count with a majority
])
def test_majority_unreachable(votes, pct, final, expected):
    assert race_calling_service.is_majority_unreachable(votes, pct, final) is expected


def make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="22", name="Louisiana", abbr="LA", timezone_ids="America/Chicago"))
    db.add(State(fips="25", name="Massachusetts", abbr="MA", timezone_ids="America/New_York"))
    db.commit()
    return db


def add_race(db, rid, office_type, fips, parties, seats=None, district="1"):
    db.add(Office(id=rid, type=office_type, state_fips=fips, district=district, seats=seats))
    db.flush()
    race = Race(id=rid, office_id=rid, election_type=ElectionType.GENERAL, election_date=ELECTION, status=RaceStatus.LIVE, is_runoff=False, is_rcv=False)
    db.add(race)
    db.flush()
    for i, party in enumerate(parties):
        db.add(Candidate(id=rid * 100 + i, race_id=rid, name=f"Cand {rid}-{i}", party=party, withdrawn=False))
    db.commit()
    return race


def test_uncontested_legislative_seats_are_called_and_their_rows_flag_the_winner():
    db = make_db()
    solo = add_race(db, 1, OfficeType.STATE_LEG_LOWER, "25", ["DEM"])
    db.add(ResultSnapshot(race_id=1, candidate_id=100, county_fips=None, votes=4000, vote_pct=1.0, pct_reporting=1.0, timestamp=NOW.replace(tzinfo=None), is_final=False))
    two = add_race(db, 2, OfficeType.STATE_LEG_LOWER, "25", ["DEM", "REP"], district="2")
    pair = add_race(db, 3, OfficeType.STATE_LEG_LOWER, "25", ["DEM", "REP"], seats=2, district="3")          # two seats, two candidates: both win
    db.commit()
    called = race_calling_service.call_uncontested_legislative_races(db)
    assert {r.id for r in called} == {1, 3}
    assert solo.status == RaceStatus.CALLED and pair.status == RaceStatus.CALLED and two.status == RaceStatus.LIVE
    assert [s.winner for s in race_calling_service.statewide_latest_snapshots(db, 1)] == [True]


def test_a_withdrawn_opponent_does_not_make_a_seat_uncontested_unless_nobody_else_remains():
    db = make_db()
    race = add_race(db, 4, OfficeType.STATE_LEG_UPPER, "25", ["DEM", "REP"])
    db.get(Candidate, 401).withdrawn = True
    db.commit()
    assert [r.id for r in race_calling_service.call_uncontested_legislative_races(db)] == [4]
    assert race.status == RaceStatus.CALLED


def test_louisiana_house_leader_without_a_majority_is_not_called_but_a_majority_is():
    db = make_db()
    race = add_race(db, 5, OfficeType.HOUSE, "22", ["REP", "REP", "DEM", "REP"])
    assert live_updater._requires_runoff_majority_for_call(race) is True
    plurality = [rec("a", 40000, 0.99), rec("b", 39000, 0.99), rec("c", 33000, 0.99), rec("d", 30000, 0.99)]
    assert live_updater._decide_call_from_records(race, plurality, False, True)[0] == RaceStatus.LIVE
    majority = [rec("a", 90000, 0.99, "precincts"), rec("b", 30000, 0.99, "precincts"), rec("c", 10000, 0.99, "precincts")]
    assert live_updater._decide_call_from_records(race, majority, False, True)[0] == RaceStatus.CALLED


def test_a_louisiana_house_race_nobody_can_win_outright_carries_its_runoff_date():
    db = make_db()
    race = add_race(db, 6, OfficeType.HOUSE, "22", ["REP", "REP", "DEM", "REP"])
    for i, v in enumerate([40789, 39131, 33366, 32902]):
        db.add(ResultSnapshot(race_id=6, candidate_id=600 + i, county_fips=None, votes=v, vote_pct=0.2, pct_reporting=0.99, reporting_basis="source_progress", timestamp=NOW.replace(tzinfo=None), is_final=False))
    db.commit()
    summary = election_night_summary.summarize_race(race, race_calling_service.statewide_latest_snapshots(db, 6), RaceStatus.LIVE, {})
    assert summary.runoff_date == "2026-12-12" and summary.phase == "live"
    other = add_race(db, 7, OfficeType.HOUSE, "25", ["REP", "DEM"], district="7")                 # another state: no runoff rule
    assert election_night_summary.summarize_race(other, [], RaceStatus.LIVE, {}).runoff_date is None


def _runoff_fixture(db, rid, votes, pcts=0.99, final=False):
    from app.models.election import PollClose
    from app.services import general_candidate_derivation as g
    race = add_race(db, rid, OfficeType.HOUSE, "22", ["REP", "DEM", "REP", "REP"], district=str(rid))
    race.status = RaceStatus.LIVE
    for i, v in enumerate(votes):
        db.add(ResultSnapshot(race_id=rid, candidate_id=rid * 100 + i, county_fips=None, votes=v, vote_pct=0.2, pct_reporting=pcts, reporting_basis="source_progress",
                              timestamp=NOW.replace(tzinfo=None), is_final=final))
    if not db.query(PollClose).filter_by(state_fips="22", election_date=date(2026, 12, 12)).first():
        db.add(PollClose(state_fips="22", election_date=date(2026, 12, 12), local_close_time=datetime(2026, 12, 12, 20).time(), timezone="America/Chicago",
                         notes="U.S. House runoff (general election) for Louisiana districts"))
    db.commit()
    return race, g


def test_the_runoff_election_is_built_once_the_top_two_are_locked():
    db = make_db()
    race, g = _runoff_fixture(db, 10, [40789, 39131, 33366, 20000])
    runoff_id = g.derive_open_primary_runoff(db, race.office, False)
    runoff = db.get(Race, runoff_id)
    assert runoff.is_runoff and runoff.election_date == date(2026, 12, 12) and runoff.election_type == ElectionType.GENERAL
    assert sorted(c.name for c in runoff.candidates) == ["Cand 10-0", "Cand 10-1"]
    assert g.derive_open_primary_runoff(db, race.office, False) == runoff_id and len(runoff.candidates) == 2       # idempotent


def test_no_runoff_election_while_the_second_place_fight_is_open():
    db = make_db()
    race, g = _runoff_fixture(db, 11, [50878, 50213, 49241, 33544])
    assert g.derive_open_primary_runoff(db, race.office, False) is None


def test_no_runoff_election_when_someone_won_a_majority():
    db = make_db()
    race, g = _runoff_fixture(db, 12, [160000, 89000, 9700, 4300])
    assert g.derive_open_primary_runoff(db, race.office, False) is None


@pytest.mark.parametrize("votes,flagged", [
    ([159890, 89348, 9776, 4279], True),        # LA-1 as the feed holds it: a majority, flagged as the winner
    ([159890, 89348, 9776, 4279], False),       # a majority nobody has flagged yet
])
def test_nobody_advances_to_a_runoff_in_a_race_won_outright(votes, flagged):
    from app.api import routes_map
    db = make_db()
    race, _ = _runoff_fixture(db, 14, votes)     # an estimated progress figure, which cannot prove the majority by itself
    snaps = race_calling_service.statewide_latest_snapshots(db, 14)
    next(s for s in snaps if s.candidate_id == 1400).winner = flagged or None
    result = routes_map._round_summary(db, race, snaps)
    assert not any(c["projected_runoff"] for c in result["candidates"])
    assert "runoff_expected" not in result


def test_a_race_without_a_majority_still_shows_who_advances():
    from app.api import routes_map
    db = make_db()
    race, _ = _runoff_fixture(db, 15, [40789, 39131, 20000, 10000])
    result = routes_map._round_summary(db, race, race_calling_service.statewide_latest_snapshots(db, 15))
    assert [c["name"] for c in result["candidates"] if c["projected_runoff"]] == ["Cand 15-0", "Cand 15-1"]


def test_the_first_round_stops_saying_heading_to_a_runoff_once_the_runoff_is_called():
    from app.api import routes_map
    db = make_db()
    race, g = _runoff_fixture(db, 16, [40789, 39131, 33366, 20000])
    runoff = db.get(Race, g.derive_open_primary_runoff(db, race.office, False))
    snaps = race_calling_service.statewide_latest_snapshots(db, 16)
    assert routes_map._round_summary(db, race, snaps)["runoff_expected"] == {"date": "2026-12-12"}
    runoff.status = RaceStatus.CALLED
    db.commit()
    assert "runoff_expected" not in routes_map._round_summary(db, race, snaps)


def test_no_runoff_election_without_a_calendar_date():
    from app.models.election import PollClose
    db = make_db()
    race, g = _runoff_fixture(db, 13, [40789, 39131, 33366, 20000])
    db.query(PollClose).delete()
    db.commit()
    assert g.derive_open_primary_runoff(db, race.office, False) is None


def test_ranked_choice_rule_is_alaska_senate_house_governor_2026_only():
    assert runoff_states.general_uses_rcv("AK", OfficeType.SENATE, ELECTION) and runoff_states.general_uses_rcv("AK", OfficeType.HOUSE, ELECTION)
    assert not runoff_states.general_uses_rcv("AK", OfficeType.ATTORNEY_GENERAL, ELECTION)
    assert not runoff_states.general_uses_rcv("AK", OfficeType.SENATE, date(2028, 11, 7))
    assert not runoff_states.general_uses_rcv("ME", OfficeType.SENATE, ELECTION)


def test_an_alaska_general_leader_without_a_majority_is_not_called_on_the_first_count():
    db = make_db()
    db.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    race = add_race(db, 20, OfficeType.SENATE, "02", ["DEM", "REP", "REP", "NON"], district=None)
    assert live_updater._requires_runoff_majority_for_call(race) is True
    plurality = [rec("a", 102701, 0.98, "precincts"), rec("b", 102075, 0.98, "precincts"), rec("c", 4821, 0.98, "precincts"), rec("d", 3583, 0.98, "precincts")]
    assert live_updater._decide_call_from_records(race, plurality, False, True)[0] == RaceStatus.LIVE
