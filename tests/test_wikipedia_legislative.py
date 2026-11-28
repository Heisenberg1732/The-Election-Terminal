"""Parser for Wikipedia's 2026 state legislative election-box wikitext, and its database loader."""
from datetime import date

from app.services.wikipedia_legislative import norm_district_id, parse_chamber

PAGE = """
==Background==
==District 1==
===Republican primary===
====Results====
{{Election box begin no change |title = Republican primary results<ref name="x">{{cite web |title=Official results |url=https://example.org}}</ref>}}
{{Election box winning candidate with party link no change
| candidate = [[Mike McKay (politician)|Mike McKay]] (incumbent)
| party = Republican Party (US)
| votes = 10,986
| percentage = 100.00%
}}
{{Election box total no change
| votes = 10,986
| percentage = 100.00%
}}
{{Election box end}}

===Democratic primary===
====Results====
{{Election box begin no change |title = Democratic primary results}}
{{Election box winning candidate with party link no change
| candidate = Ann Lee
| party = Democratic Party (US)
| votes = 6,287
| percentage = 71.7
}}
{{Election box candidate with party link no change
| candidate = Bob Roe
| party = Democratic Party (US)
| votes = 2,483
| percentage = 28.3
}}
{{Election box end}}

===General election===
====Results====
{{Election box begin | title = 2026 Maryland Senate 1st District election}}
{{Election box candidate with party link
| candidate = [[Mike McKay (politician)|Mike McKay]] (incumbent)
| party = Republican Party (US)
| votes =
| percentage =
}}
{{Election box candidate with party link
| candidate = Ann Lee
| party = Democratic Party (US)
| votes =
| percentage =
}}
{{Election box write-in with party link
| votes =
| percentage =
}}
{{Election box end}}

==District 2==
===Republican runoff===
{{Election box begin | title = Republican primary runoff}}
{{Election box candidate no change
| candidate = Cy One
| party = Republican Party (US)
| votes = 100
| percentage = 55
}}
{{Election box end}}
===Special election===
{{Election box begin | title = 2026 special election}}
{{Election box candidate no change
| candidate = Special Person
| party = Republican Party (US)
| votes = 5
}}
{{Election box end}}

==District 3==
===Position 1===
{{Election box begin | title = General}}
{{Election box candidate no change
| candidate = Seat One
| party = Democratic Party (US)
}}
{{Election box end}}

==District 4==
{{Election box open primary begin no change
| title = 2026 California's 4th State Senate district election
}}
{{Election box candidate with party link no change
| party = California Democratic Party
| candidate = Dee Dem (incumbent)
| votes = 75,220
| percentage = 71.7
}}
{{Election box candidate with party link no change
| party = California Republican Party
| candidate = Rex Rep
| votes = 29,645
| percentage = 28.3
}}
{{Election box open primary general election no change}}
{{Election box candidate with party link no change
| party = California Democratic Party
| candidate = Dee Dem (incumbent)
| votes =
}}
{{Election box candidate with party link no change
| party = California Republican Party
| candidate = Rex Rep
| votes =
}}
{{Election box end}}
"""


def by(contests, district, kind, party=None):
    return next(c for c in contests if c.district == district and c.kind == kind and c.party == party)


def test_party_primaries_general_and_runoff_are_separate_contests():
    cs = parse_chamber(PAGE)
    rep = by(cs, "1", "PRIMARY", "REP")
    assert [(c.name, c.votes, c.winner, c.incumbent) for c in rep.candidates] == [("Mike McKay", 10986, True, True)]
    dem = by(cs, "1", "PRIMARY", "DEM")
    assert [(c.name, c.votes, round(c.pct, 3)) for c in dem.candidates] == [("Ann Lee", 6287, 0.717), ("Bob Roe", 2483, 0.283)]
    gen = by(cs, "1", "GENERAL")
    assert [(c.name, c.party, c.votes) for c in gen.candidates] == [("Mike McKay", "REP", None), ("Ann Lee", "DEM", None)]
    assert by(cs, "2", "RUNOFF", "REP").candidates[0].votes == 100


def test_blank_votes_stay_none_never_zero_and_write_ins_are_dropped():
    gen = by(parse_chamber(PAGE), "1", "GENERAL")
    assert all(c.votes is None and c.pct is None for c in gen.candidates)
    assert len(gen.candidates) == 2


def test_specials_and_numbered_positions_are_skipped():
    cs = parse_chamber(PAGE)
    assert not any(c.district == "3" for c in cs)
    assert not any(any(x.name == "Special Person" for x in c.candidates) for c in cs)


def test_combined_top_two_box_splits_into_primary_and_general():
    cs = parse_chamber(PAGE)
    prim = by(cs, "4", "PRIMARY", None)
    assert [c.votes for c in prim.candidates] == [75220, 29645]
    gen = by(cs, "4", "GENERAL")
    assert [c.name for c in gen.candidates] == ["Dee Dem", "Rex Rep"] and gen.candidates[0].votes is None


def test_district_id_normalization_matches_census_codes():
    assert norm_district_id("001") == norm_district_id("1") == "1"
    assert norm_district_id("03a") == norm_district_id("3A") == "3A"
    assert norm_district_id("ADD") == "ADD"


def test_loader_writes_real_rows_only(tmp_path):
    """Races/candidates always; results only for a past contest with real counts; winner only when flagged."""
    from app.db import Base
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.election import (
        Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State,
    )
    from ingestion.load_state_legislative_races import load_contest

    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="24", name="Maryland", abbr="MD", timezone_ids="America/New_York"))
    db.flush()
    office = Office(state_fips="24", type=OfficeType.STATE_LEG_UPPER, district="001")
    db.add(office)
    db.flush()
    cs = parse_chamber(PAGE)
    today = date(2026, 10, 16)

    has, called = load_contest(db, office, by(cs, "1", "PRIMARY", "DEM"), date(2026, 6, 23), False, today)
    assert has and called
    race = db.query(Race).filter(Race.election_type == ElectionType.PRIMARY, Race.party == "DEM").one()
    assert race.status == RaceStatus.CALLED
    snaps = {s.candidate_id: s for s in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id)}
    assert sorted(s.votes for s in snaps.values()) == [2483, 6287] and sum(1 for s in snaps.values() if s.winner) == 1

    # unopposed: certain winner
    has, called = load_contest(db, office, by(cs, "1", "PRIMARY", "REP"), date(2026, 6, 23), False, today)
    assert has and called

    # upcoming general: candidates only, no snapshot, not called
    has, called = load_contest(db, office, by(cs, "1", "GENERAL"), date(2026, 11, 3), False, today)
    assert not has and not called
    general = db.query(Race).filter(Race.election_type == ElectionType.GENERAL).one()
    assert general.status == RaceStatus.UPCOMING
    assert db.query(ResultSnapshot).filter(ResultSnapshot.race_id == general.id).count() == 0
    assert {c.name for c in db.query(Candidate).filter(Candidate.race_id == general.id)} == {"Mike McKay", "Ann Lee"}

    # top-two primary with two candidates: both advance and the general field is created from them
    office4 = Office(state_fips="24", type=OfficeType.STATE_LEG_UPPER, district="004")
    db.add(office4)
    db.flush()
    has, called = load_contest(db, office4, by(cs, "4", "PRIMARY"), date(2026, 6, 2), False, today)
    assert has and called
    prim = db.query(Race).filter(Race.office_id == office4.id, Race.election_type == ElectionType.PRIMARY).one()
    assert all(s.advanced for s in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == prim.id))
    # idempotent
    load_contest(db, office4, by(cs, "4", "PRIMARY"), date(2026, 6, 2), False, today)
    assert db.query(ResultSnapshot).filter(ResultSnapshot.race_id == prim.id).count() == 2


def test_multi_member_district_primary_advances_and_general_elects_all(tmp_path):
    """Maryland-style 3-seat district: the top 3 of a primary ADVANCE (none is "the winner"); in the general
    the top 3 finishers ALL win."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.models.election import ElectionType, Office, OfficeType, Race, ResultSnapshot, State
    from app.services.wikipedia_legislative import Candidate as Cand
    from app.services.wikipedia_legislative import Contest
    from ingestion.load_state_legislative_races import load_contest

    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="24", name="Maryland", abbr="MD", timezone_ids="America/New_York"))
    db.flush()
    office = Office(state_fips="24", type=OfficeType.STATE_LEG_LOWER, district="003", seats=3)
    db.add(office)
    db.flush()
    names = [("A", 10202, True), ("B", 10048, True), ("C", 9964, True), ("D", 4000, False)]
    primary = Contest("3", "PRIMARY", "DEM", "Democratic primary",
                      [Cand(n, "DEM", v, None, False, w) for n, v, w in names])
    has, called = load_contest(db, office, primary, date(2026, 6, 23), False, date(2026, 10, 16), seats=3)
    race = db.query(Race).filter(Race.election_type == ElectionType.PRIMARY).one()
    snaps = {s.candidate.name: s for s in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id)}
    assert has and called
    assert [n for n, s in snaps.items() if s.advanced] == ["A", "B", "C"]
    assert not any(s.winner for s in snaps.values())

    # a held general with no winners flagged on the page: the top 3 (one per seat) all win
    general = Contest("3", "GENERAL", None, "General",
                      [Cand(n, "DEM", v, None, False, False) for n, v in [("A", 50000), ("B", 49000), ("C", 48000), ("E", 30000)]])
    load_contest(db, office, general, date(2026, 11, 3), False, date(2026, 11, 20), seats=3)
    g = db.query(Race).filter(Race.election_type == ElectionType.GENERAL).one()
    wins = sorted(s.candidate.name for s in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == g.id) if s.winner)
    assert wins == ["A", "B", "C"]
