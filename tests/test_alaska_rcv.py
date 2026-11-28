"""Alaska's RCV Detailed Report: parsing (against the real 2022 U.S. House report), name matching, and loading it onto a race."""
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.election import Base, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services import alaska_rcv_client as client
from ingestion import load_ak_rcv

FIXTURE = Path(__file__).parent / "fixtures" / "alaska_rcv_detailed_2022_us_rep.txt"


@pytest.fixture(scope="module")
def report():
    return client.parse_report(client.decode_report(FIXTURE.read_bytes()))


def test_parses_the_real_2022_report(report):
    assert report.official and report.contest == "U.S. Representative"
    assert sorted(report.rounds) == [1, 2, 3]
    first = {line.name: line.votes for line in report.rounds[1]}
    assert first == {"Begich, Nick": 62505, "Bye, Chris": 4999, "Palin, Sarah": 68330, "Peltola, Mary S.": 128755}   # blanks/overvotes/exhausted lines are not candidates
    assert [line.name for line in report.rounds[3]] == ["Palin, Sarah", "Peltola, Mary S."]
    assert report.winner().name == "Peltola, Mary S." and report.winner().votes == 137263
    assert report.generated_at.year == 2022


def test_no_majority_means_no_winner():
    unfinished = client.RcvReport(rounds={1: [client.RcvLine("A, A", 40), client.RcvLine("B, B", 35), client.RcvLine("C, C", 25)]})
    assert unfinished.winner() is None


def test_report_url_uses_the_divisions_file_names():
    assert client.report_url("HOUSE").endswith("/26GENR/US%20REP.txt")
    assert client.report_url("SENATE").endswith("/26GENR/US%20SEN.txt")


def test_name_matching_is_unambiguous_or_none():
    people = [SimpleNamespace(name="Nick Begich III"), SimpleNamespace(name="Bill Hill"), SimpleNamespace(name="Jim McDermott"), SimpleNamespace(name="Eric Hafner")]
    assert client.match_candidate("Begich, Nick", people).name == "Nick Begich III"
    assert client.match_candidate('McDermott, James C. "Jim"', people).name == "Jim McDermott"
    assert client.match_candidate("Nobody, Some", people) is None
    twins = people + [SimpleNamespace(name="Dave Begich")]
    assert client.match_candidate("Begich, Nick", twins).name == "Nick Begich III"          # surname shared: the given name decides
    assert client.match_candidate("Begich, Pat", twins) is None


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    office = Office(state_fips="02", type=OfficeType.HOUSE, district="at-large")
    session.add(office)
    session.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.LIVE)
    session.add(race)
    session.flush()
    for name in ("Nick Begich III", "Bill Hill", "Eric Hafner"):
        c = Candidate(race_id=race.id, name=name, party="REP")
        session.add(c)
        session.flush()
        session.add(ResultSnapshot(race_id=race.id, county_fips=None, candidate_id=c.id, votes=1, vote_pct=0.1, pct_reporting=0.97, is_final=False, timestamp=datetime(2026, 11, 14, 12, 0)))
    session.commit()
    yield session
    session.close()


def _report(official=True):
    return client.RcvReport(official=official, rounds={
        1: [client.RcvLine("Begich, Nick", 134), client.RcvLine("Hill, Bill", 117), client.RcvLine("Hafner, Eric", 22)],
        2: [client.RcvLine("Begich, Nick", 140), client.RcvLine("Hill, Bill", 120)],
    })


def test_loading_a_finished_tabulation_calls_the_race_with_round_rows(db):
    race = load_ak_rcv.find_race(db, "HOUSE")
    summary = load_ak_rcv.load_report(db, race, _report())
    assert summary["winner"] == "Begich, Nick" and summary["rounds"] == 2
    db.refresh(race)
    assert race.is_rcv and race.status == RaceStatus.CALLED
    rows = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    assert {r.round_number for r in rows} == {1, 2} and len(rows) == 5          # the earlier first-choice rows were replaced
    winners = [r for r in rows if r.winner]
    assert len(winners) == 1 and winners[0].round_number == 2 and winners[0].is_final


def test_unofficial_tabulation_is_called_but_not_marked_final(db):
    race = load_ak_rcv.find_race(db, "HOUSE")
    load_ak_rcv.load_report(db, race, _report(official=False))
    assert not any(r.is_final for r in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id))


def test_an_unmatched_name_changes_nothing(db):
    race = load_ak_rcv.find_race(db, "HOUSE")
    bad = client.RcvReport(rounds={1: [client.RcvLine("Begich, Nick", 5), client.RcvLine("Stranger, Pat", 4)]})
    with pytest.raises(load_ak_rcv.UnmatchedCandidate):
        load_ak_rcv.load_report(db, race, bad)
    db.refresh(race)
    assert not race.is_rcv and race.status == RaceStatus.LIVE
    assert {r.round_number for r in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id)} == {None}


def test_the_race_summary_shows_the_rounds_for_a_loaded_general(db):
    from app.api import routes_map
    race = load_ak_rcv.find_race(db, "HOUSE")
    load_ak_rcv.load_report(db, race, _report())
    snaps = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).all()
    summary = routes_map._rcv_summary(db, race, snaps)
    assert summary["is_rcv"] and [r["round"] for r in summary["rounds"]] == [1, 2]
    assert summary["rounds"][0]["eliminated"] == ["Eric Hafner"]


def test_updater_does_nothing_while_the_report_is_unposted(monkeypatch):
    import asyncio
    from app.services import ak_rcv_updater

    async def not_posted(office, **kwargs):
        return None
    sent = []

    async def broadcast(message):
        sent.append(message)
    monkeypatch.setattr(ak_rcv_updater, "_official_loaded", lambda office: False)
    monkeypatch.setattr(ak_rcv_updater.load_ak_rcv, "sync", not_posted)
    assert asyncio.run(ak_rcv_updater.check_once(broadcast)) == [] and sent == []
