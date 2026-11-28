"""Massachusetts' called Senate race lost its WINNER label, and the D.C. delegate race had no results feed (2026-11-23).

* A race the database calls keeps the winner a source flagged when it called it, even when the newest feed carries no winner flags.
* The same person listed twice in one race (a fuller and a shorter spelling) is recognised, and merged by ingestion/merge_duplicate_candidates.py.
* The D.C. Board of Elections reader also parses the delegate contest, refusing anything it cannot match to the roster.
"""
import sqlite3
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services import dc_ballot_results as dc
from app.services.general_candidate_derivation import _same_person

T0 = datetime(2026, 11, 20, 23, 0, tzinfo=timezone.utc)


# ---- the same person under two spellings -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("a, b, same", [
    ("Tyler Macallister", "R. Tyler MacAllister", True), ("John Smith", "John Q. Smith", True), ("Robert White", "Robert White Jr.", True),
    ("Dan Sullivan", "Daniel J. Sullivan Jr.", False),        # two different people in Alaska's Senate race: a different first name is a different person
    ("Ed Markey", "Edward J. Markey", False),                 # nicknames are not guessed; that pair was merged by hand
    ("Chris Smith", "Pat Smith", False), ("Smith", "John Smith", False), ("", "John Smith", False),
])
def test_same_person(a, b, same):
    assert _same_person(a, b) is same


# ---- a called race keeps its called winner -----------------------------------------------------------------------------------------------------------------
@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(State(fips="25", name="Massachusetts", abbr="MA", timezone_ids="America/New_York"))
    session.add(Office(id=1, type=OfficeType.SENATE, state_fips="25"))
    session.add(Race(id=10, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.CALLED))
    session.add_all([Candidate(id=1, race_id=10, name="Ed Markey", party="DEM", incumbent=True), Candidate(id=2, race_id=10, name="John Deaton", party="REP", incumbent=False)])
    session.commit()
    yield session
    session.close()


def snap(db, candidate, votes, minutes, winner=None, provider="x"):
    db.add(ResultSnapshot(race_id=10, candidate_id=candidate, county_fips=None, votes=votes, pct_reporting=0.94, timestamp=T0 + timedelta(minutes=minutes),
                          is_final=False, winner=winner, source_provider=provider, reporting_basis="source_progress"))      # an estimate of progress never supports a math call
    db.commit()


def shown(db, race_id=10):
    from app.api.routes_map import _round_summary
    from app.services import race_calling_service as rc

    race = db.get(Race, race_id)
    return {c["name"]: bool(c["winner"]) for c in _round_summary(db, race, rc.statewide_latest_snapshots(db, race_id))["candidates"]}


def test_a_called_race_shows_the_winner_a_source_flagged_even_when_the_newest_feed_flags_none(db):
    snap(db, 1, 1_700_000, 0, winner=True, provider="nbc")
    snap(db, 2, 850_000, 0, winner=False, provider="nbc")
    snap(db, 1, 1_718_276, 60, provider="civicapi:1")          # a newer feed that makes no calls
    snap(db, 2, 855_969, 60, provider="civicapi:1")
    assert shown(db) == {"Ed Markey": True, "John Deaton": False}


def test_the_flag_is_not_used_when_that_candidate_is_no_longer_the_leader(db):
    snap(db, 1, 1_000_000, 0, winner=True, provider="nbc")
    snap(db, 2, 900_000, 0, winner=False, provider="nbc")
    snap(db, 1, 1_000_000, 60, provider="civicapi:1")
    snap(db, 2, 1_100_000, 60, provider="civicapi:1")          # the numbers shown now disagree with the old flag: nothing is claimed
    assert shown(db) == {"Ed Markey": False, "John Deaton": False}


def test_an_uncalled_race_never_gets_a_winner_from_an_old_flag(db):
    db.get(Race, 10).status = RaceStatus.LIVE
    db.commit()
    snap(db, 1, 1_700_000, 0, winner=True, provider="nbc")
    snap(db, 2, 850_000, 0, winner=False, provider="nbc")
    snap(db, 1, 1_718_276, 60, provider="civicapi:1")
    snap(db, 2, 855_969, 60, provider="civicapi:1")
    assert not any(shown(db).values())


# ---- merging a duplicate row ---------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("portrait_approved", [True, False])
def test_merging_moves_every_row_and_checks_the_two_belong_together(db, tmp_path, monkeypatch, portrait_approved):
    from ingestion import merge_duplicate_candidates as merge
    from app.services import us_portrait_policy
    monkeypatch.setattr(us_portrait_policy, 'approved_paths', lambda: frozenset({'/p.png'}) if portrait_approved else frozenset())

    db.add(Candidate(id=3, race_id=10, name="Edward J. Markey", party="DEM", incumbent=True, photo_url="/p.png"))
    db.add(Candidate(id=4, race_id=10, name="Someone Else", party="REP", incumbent=False))
    snap(db, 1, 10, 0, winner=True, provider="nbc")
    snap(db, 3, 12, 60, provider="civicapi:1")
    snap(db, 3, 13, 61, provider="civicapi:1")
    db.commit()
    con = sqlite3.connect(tmp_path / "t.db", isolation_level=None)
    with pytest.raises(SystemExit):
        merge.plan(con, 1, 4)                                  # different parties: not the same person
    summary = merge.plan(con, 1, 3)
    assert len(summary["snapshot_ids_moved"]) == 2
    merge.apply(con, 1, 3, "Edward J. Markey", "/p.png", summary)
    expected_photo = "/p.png" if portrait_approved else us_portrait_policy.PLACEHOLDER
    assert con.execute("select name, photo_url from candidates where id=1").fetchone() == ("Edward J. Markey", expected_photo)
    assert con.execute("select count(*) from candidates where id=3").fetchone()[0] == 0
    assert con.execute("select count(*) from result_snapshots where race_id=10 and candidate_id=1").fetchone()[0] == 3
    assert con.execute("select count(*) from result_snapshots where candidate_id=3").fetchone()[0] == 0


# ---- the D.C. delegate contest ---------------------------------------------------------------------------------------------------------------------------
def person(name, party, votes, winner=False, total=231_721):
    return {"Contestant": f"{party} {name}" if party else name, "Votes": votes, "TotalVotes": total, "IsWinner": winner, "PartyCode": party or "NPN"}


def contest(rows, ward=None):
    return [{"OfficeName": dc.DELEGATE_OFFICE, "ContestNumber": 4, "WardNumber": ward, "IsRCV": True,
             "ElectionData": rows + [{"Contestant": "OVER VOTES", "Votes": 863, "TotalVotes": 231_721, "IsWinner": False}, {"Contestant": "UNDER VOTES", "Votes": 4268, "TotalVotes": 231_721, "IsWinner": False}]}]


INFO = {"ElectionDate": "2026-11-03T00:00:00", "ElectionCode": "G", "ElectionName": "General Election", "LastUpdated": "2026-11-20T21:05:31.567Z",
        "PrecinctsCounted": 144, "TotalPrecincts": 144, "ElectionResultsTypeName": "Pre-certified Results"}
ROSTER = [SimpleNamespace(id=1, name="Denise Rosado", withdrawn=False), SimpleNamespace(id=2, name="Robert White", withdrawn=False),
          SimpleNamespace(id=3, name="Kymone Freeman", withdrawn=False), SimpleNamespace(id=4, name="Write-in", withdrawn=False), SimpleNamespace(id=5, name="Other", withdrawn=False)]
RACE = SimpleNamespace(candidates=ROSTER)
NOW = datetime(2026, 11, 23, tzinfo=timezone.utc)


def rows(white_won=True, white=201_900):
    return [person("Denise Rosado", "REP", 14_680), person("Robert White", "DEM", white, white_won), person("Kymone Freeman", "STG", 13_608), person("Write-in", None, 1_533)]


def wards_for(rows_):
    out = {}
    for ward in range(1, 9):
        ward_rows = [{**r, "Votes": r["Votes"] // 8, "TotalVotes": sum(x["Votes"] // 8 for x in rows_)} for r in rows_]
        out[str(ward)] = contest(ward_rows, ward)
    return out


def test_the_delegate_contest_is_read_with_the_boes_winner_flag_as_the_call():
    records = dc.parse_delegate(INFO, contest(rows()), wards_for(rows()), RACE, NOW)
    top = {r.candidate_external_id: r for r in records if r.county_fips is None}
    assert set(top) == {"Denise Rosado", "Robert White", "Kymone Freeman", "Write-in"}           # "Other" has no votes row: left out, not zero-filled
    assert top["Robert White"].votes == 201_900 and top["Robert White"].network_call and not top["Denise Rosado"].network_call
    assert top["Robert White"].candidate_id == 2 and top["Robert White"].source_provider == dc.SOURCE_DELEGATE
    assert all(not r.is_final for r in top.values())                                           # "Pre-certified Results" is not certification
    assert {r.county_fips for r in records if r.county_fips} == {f"110{i:02d}" for i in range(1, 9)}


def test_an_unmatched_name_or_a_count_that_does_not_reconcile_gives_no_data():
    bad_name = rows()
    bad_name[0] = person("Dennis Rosato", "REP", 14_680)
    with pytest.raises(ValueError, match="unmatched"):
        dc.parse_delegate(INFO, contest(bad_name), wards_for(rows()), RACE, NOW)
    off = rows(white=201_901)                                                                   # candidates no longer add up to the BOE's own total
    with pytest.raises(ValueError, match="reconcile"):
        dc.parse_delegate(INFO, contest(off), wards_for(rows()), RACE, NOW)


def test_a_flagged_winner_without_a_first_choice_majority_is_refused_not_shown_as_a_plurality():
    split = [person("Denise Rosado", "REP", 90_000, False, 200_000), person("Robert White", "DEM", 100_000, True, 200_000), person("Kymone Freeman", "STG", 10_000, False, 200_000)]
    with pytest.raises(ValueError, match="majority"):
        dc.parse_delegate(INFO, contest(split), wards_for(split), RACE, NOW)


def test_the_reader_answers_for_the_delegate_race_only_in_the_general():
    reader = dc.DCBallotResultsProvider()
    delegate = SimpleNamespace(id=567, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), office=SimpleNamespace(state_fips="11", type=OfficeType.HOUSE, district="98"))
    assert reader.covers_race(delegate)
    delegate.office.district = "01"
    assert not reader.covers_race(delegate)


def test_a_result_row_whose_candidate_was_removed_does_not_break_the_summary(db):
    snap(db, 1, 1_700_000, 0, winner=True, provider="nbc")
    snap(db, 2, 850_000, 0, provider="nbc")
    db.add(ResultSnapshot(race_id=10, candidate_id=999, county_fips=None, votes=5, pct_reporting=0.94, timestamp=T0, is_final=False, source_provider="nbc"))
    db.commit()
    assert shown(db) == {"Ed Markey": True, "John Deaton": False}                          # the orphan row is simply not listed


# ---- the national map and the seat count use the same rule -------------------------------------------------------------------------------------------------
def test_the_national_summary_and_seat_count_keep_a_called_races_winner(db):
    from app.services import election_night_summary as ens

    snap(db, 1, 1_700_000, 0, winner=True, provider="nbc")
    snap(db, 2, 850_000, 0, winner=False, provider="nbc")
    snap(db, 1, 1_718_276, 60, provider="civicapi:1")          # the newest feed carries no flags
    snap(db, 2, 855_969, 60, provider="civicapi:1")
    race = db.get(Race, 10)
    latest = ens.latest_statewide_by_race(db, [10])[10]
    assert ens.called_winner(latest) is None
    earlier = ens.source_called_winners(db, [10])
    assert earlier == {10: 1}
    parties = {1: "DEM", 2: "REP"}
    assert ens.summarize_race(race, latest, RaceStatus.CALLED, parties).phase == "live"                      # what the map showed before: "not called"
    called = ens.summarize_race(race, latest, RaceStatus.CALLED, parties, earlier[10])
    assert (called.phase, called.called_candidate_id, called.called_party) == ("called", 1, "DEM")
    assert ens.seat_accounting(db, OfficeType.SENATE).called_dem == 1                                              # the seat is counted, not left "unresolved"
    # An earlier flag never overrides numbers that now disagree with it.
    snap(db, 2, 2_000_000, 120, provider="civicapi:1")
    assert ens.called_winner(ens.latest_statewide_by_race(db, [10])[10], 1) is None
