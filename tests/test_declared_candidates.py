"""Owner, 2026-12-08: every upcoming election lists everybody Wikipedia has as declared, kept current by the program. Fixtures only."""
import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services import declared_candidates as dc
from app.services import declared_candidates_us as us
from app.services import declared_candidates_world as world

ARTICLE = """
== Democratic primary ==
=== Candidates ===
==== Declared ====
* [[Ann Able]], U.S. representative<ref>x</ref>
* {{ill|Bo Beck|es}}, mayor
==== Filed paperwork ====
* [[Cal Cole]]
==== Potential ====
* [[Dee Dunn]]
== Republican primary ==
=== Candidates ===
==== Declared ====
*Ed "Eddie" Ellis Jr., farmer
* <s>[[Gone Person]]</s>
==== Declined ====
* [[Fay Ford]]
== Third parties ==
=== Constitution Party ===
==== Declared ====
{| class="wikitable"
|-
|'''[[Gil Gray]]'''
|}
==== Gil Gray ====
Prose about Gil Gray.
"""


def names(people):
    return [p.name for p in people]


def test_only_declared_people_are_read_with_the_party_above_them():
    people = dc.declared_people(ARTICLE)
    assert names(people) == ["Ann Able", "Bo Beck", 'Ed "Eddie" Ellis Jr.', "Gil Gray"]
    assert [us.party_of(p) for p in people] == ["DEM", "DEM", "REP", "OTHER"]


def test_a_list_split_by_party_and_a_party_bullet():
    text = "== Declared candidates ==\n=== Horizons ===\n* '''[[A Person]]''', PM\n=== Others ===\n* '''B Person''' ([[Some Party]]), x\n== Potential candidates ==\n* [[C Person]]\n"
    people = dc.declared_people(text)
    assert [(p.name, world.party_of(p)) for p in people] == [("A Person", "Horizons"), ("B Person", "Some Party")]
    sudan = dc.declared_people("== Presidential candidates ==\n=== Announced ===\n* '''[[Liberal Party]]'''\n** [[D Person]], doctor\n")
    assert [(p.name, p.group) for p in sudan] == [("D Person", "Liberal Party")]


def test_a_failed_read_is_not_an_empty_article(monkeypatch):
    def broken(*_a, **_k):
        raise dc.wikipedia_revisions.RevisionCheckError("HTTP 500")
    monkeypatch.setattr(dc.wikipedia_revisions, "_get", broken)
    with pytest.raises(dc.WikipediaUnavailable):
        dc.fetch_articles(["Anything"])


def test_the_client_name_sent_says_nothing_about_anybody():
    assert dc.USER_AGENT == "election-map-builder/1.0"


# ---------- U.S. races ----------

def database():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    make = sessionmaker(bind=engine, autoflush=False)
    db = make()
    db.add(State(fips="36", name="New York", abbr="NY", timezone_ids="America/New_York"))
    db.add(Office(id=1, type=OfficeType.SENATE, state_fips="36"))
    db.add(Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=date(2028, 6, 27)))
    db.add(Race(id=2, office_id=1, election_type=ElectionType.PRIMARY, party="REP", election_date=date(2028, 6, 27)))
    db.add(Race(id=3, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2028, 11, 7)))
    db.add(Candidate(race_id=1, name="Old Name", party="DEM"))
    db.commit()
    db.info["election_year"] = 2028
    return db


def listed(*people, complete=True):
    found = us.Listing(complete=complete)
    for name, party in people:
        found.add(name, party)
    return {("NY", OfficeType.SENATE, ""): found}


def on(db, race_id):
    return sorted(c.name for c in db.query(Candidate).filter(Candidate.race_id == race_id, Candidate.withdrawn.is_(False)))


def test_each_person_goes_on_their_partys_primary_and_others_on_the_general():
    db = database()
    us.write_races(db, 2028, listed(("Ann Able", "DEM"), ("Ed Ellis", "REP"), ("Gil Gray", "IND")), date(2026, 12, 8), {})
    db.commit()
    assert (on(db, 1), on(db, 2), on(db, 3)) == (["Ann Able"], ["Ed Ellis"], ["Gil Gray"])


def test_nobody_is_taken_off_unless_the_seat_article_was_read():
    db = database()
    us.write_races(db, 2028, listed(("Ann Able", "DEM"), complete=False), date(2026, 12, 8), {})
    db.commit()
    assert on(db, 1) == ["Ann Able", "Old Name"]


def test_a_general_is_left_alone_once_the_primaries_are_over():
    db = database()
    races = db.query(Race).all()
    assert 3 not in us.wanted_for(races, listed(("Gil Gray", "IND"))[("NY", OfficeType.SENATE, "")], date(2028, 7, 1))


def test_one_read_never_empties_a_filled_race():
    db = database()
    db.add_all([Candidate(race_id=1, name="Second Name", party="DEM"), Candidate(race_id=1, name="Third Name", party="DEM")])
    db.commit()
    us.write_races(db, 2028, listed(), date(2026, 12, 8), {})
    db.commit()
    assert len(on(db, 1)) == 3


def test_minnesotas_2027_senate_special_gets_its_declared_people_on_the_party_primaries(monkeypatch):
    """The special-election seat (OfficeType.SENATE_SPECIAL, shown as plain "Senate") is read from its own article and each declared person lands on their party's August primary."""
    article = ("Intro.\n== Democratic–Farmer–Labor Party ==\n=== Candidates ===\n==== Declared ====\n*[[Kelly Morrison]], U.S. representative\n"
               "====Announcement pending====\n*[[Jacob Frey]], mayor\n== Republican Party ==\n=== Candidates ===\n==== Declared ====\n*[[Ann Able]], businesswoman\n"
               "== Independents and third parties ==\n=== Candidates ===\n==== Potential ====\n*[[Jesse Ventura]], former governor\n")
    assert us.state_titles(2027, OfficeType.SENATE_SPECIAL, "Minnesota", "", False) == "2027 United States Senate special election in Minnesota"
    pages = {"2027 United States Senate special election in Minnesota": ("2027 United States Senate special election in Minnesota Minnesota", article)}
    seats = [("MN", "Minnesota", OfficeType.SENATE_SPECIAL, "")]
    found = us.collect(2027, seats, {"Minnesota": "MN"}, fetch=lambda titles: {t: pages[t] for t in titles if t in pages})
    listing = found[("MN", OfficeType.SENATE_SPECIAL, "")]
    assert sorted(n for n, _p in listing.people.values()) == ["Ann Able", "Kelly Morrison"]          # "announcement pending" and "potential" are never loaded

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    db.add(State(fips="27", name="Minnesota", abbr="MN", timezone_ids="America/Chicago"))
    db.add(Office(id=1, type=OfficeType.SENATE_SPECIAL, state_fips="27"))
    db.add_all([Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=date(2027, 8, 10), is_special=True),
                Race(id=2, office_id=1, election_type=ElectionType.PRIMARY, party="REP", election_date=date(2027, 8, 10), is_special=True),
                Race(id=3, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2027, 11, 2), is_special=True)])
    db.commit()
    db.info["election_year"] = 2027
    us.write_races(db, 2027, found, date(2026, 12, 22), {})
    db.commit()
    assert (on(db, 1), on(db, 2), on(db, 3)) == (["Kelly Morrison"], ["Ann Able"], [])


def test_an_owner_confirmed_person_stays_listed_and_becomes_the_incumbent_when_the_senate_roster_shows_her_sitting(tmp_path):
    """Owner, 2026-12-22: Kelly Morrison is listed on Minnesota's special primary before any article calls her declared; she is marked the incumbent once the Senate's own roster has her."""
    entries = [{"year": 2027, "state": "MN", "office": "SENATE_SPECIAL", "party": "DEM", "name": "Kelly Morrison", "source": "https://example.test/a", "quote": "plans to run",
                "incumbent_when": "senate_roster"}]
    nobody = "Intro.\n== Democratic–Farmer–Labor Party ==\n=== Candidates ===\n==== Announcement pending ====\n*[[Kelly Morrison]], U.S. representative\n"
    title = "2027 United States Senate special election in Minnesota"
    pages = {title: (title + " Minnesota", nobody)}
    seats = [("MN", "Minnesota", OfficeType.SENATE_SPECIAL, "")]
    fetch = lambda titles: {t: pages[t] for t in titles if t in pages}
    senators = {("MN", "klobuchar", "amy")} | {("XX", f"s{i}", "a") for i in range(95)}

    def found(roster):
        return us.collect(2027, seats, {"Minnesota": "MN"}, fetch=fetch, confirmed=entries, roster=lambda: roster)[("MN", OfficeType.SENATE_SPECIAL, "")]

    before = found(senators)
    assert [n for n, _p in before.people.values()] == ["Kelly Morrison"] and before.sitting is None
    assert found(senators | {("MN", "morrison", "kelly")}).sitting == "Kelly Morrison"
    assert found(set()).sitting is None                      # a roster that cannot be trusted marks nobody

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    db.add(State(fips="27", name="Minnesota", abbr="MN", timezone_ids="America/Chicago"))
    db.add(Office(id=1, type=OfficeType.SENATE_SPECIAL, state_fips="27"))
    db.add_all([Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=date(2027, 8, 10), is_special=True),
                Race(id=3, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2027, 11, 2), is_special=True)])
    db.commit()
    db.info["election_year"] = 2027
    us.write_races(db, 2027, {("MN", OfficeType.SENATE_SPECIAL, ""): before}, date(2026, 12, 22), {})
    db.commit()
    assert on(db, 1) == ["Kelly Morrison"] and db.query(Candidate).one().incumbent is False
    changes = us.write_races(db, 2027, {("MN", OfficeType.SENATE_SPECIAL, ""): found(senators | {("MN", "morrison", "kelly")})}, date(2027, 1, 5), {})
    db.commit()
    assert db.query(Candidate).one().incumbent is True and any("now holds the seat" in c for c in changes)
    us.write_races(db, 2027, {("MN", OfficeType.SENATE_SPECIAL, ""): before}, date(2027, 1, 6), {})      # one later read without the roster's word never takes it away
    db.commit()
    assert db.query(Candidate).one().incumbent is True


def test_a_confirmed_row_needs_a_source_and_a_quote(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"entries": [{"year": 2027, "state": "MN", "office": "SENATE_SPECIAL", "name": "A B", "source": "x"},
                                            {"year": 2027, "state": "MN", "office": "SENATE_SPECIAL", "name": "C D", "source": "x", "quote": "y"}]}), encoding="utf-8")
    assert [e["name"] for e in us.confirmed_entries(2027, path)] == ["C D"] and us.confirmed_entries(2028, path) == []
    assert [e["name"] for e in us.confirmed_entries(2027)] == ["Kelly Morrison"]          # the real file


def test_the_updater_records_what_each_run_found_and_which_job_failed(tmp_path):
    from datetime import datetime, timezone
    from app.services import declared_candidates_updater as updater
    path = tmp_path / "status.json"

    def broken():
        raise RuntimeError("Wikipedia is down")

    now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
    result = updater.run_once(jobs=(("good", lambda: ["x: +1"]), ("bad", broken)), status_path=path, now=now)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert result["good"]["ok"] and not result["bad"]["ok"] and "Wikipedia is down" in saved["jobs"]["bad"]["error"]
    assert saved["changes"] == [{"at": now.isoformat(), "job": "good", "change": "x: +1"}]
    later = updater.run_once(jobs=(("good", lambda: []), ("bad", lambda: [])), status_path=path, now=now.replace(day=23))
    assert later["bad"]["ok"] and json.loads(path.read_text(encoding="utf-8"))["changes"][0]["change"] == "x: +1"       # history kept for two weeks


def test_every_upcoming_presidential_election_has_a_list_the_daily_updater_reads():
    """Owner, 2026-12-22: no upcoming election may be left out of the daily check. A presidential or combined event in the manifests needs a row in WORLD."""
    data = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
    files = [e.file for e in world.WORLD]
    for manifest in ("presidential_manifest.json", "combined_manifest.json"):
        for event in json.loads((data / manifest).read_text(encoding="utf-8"))["events"]:
            assert any(event["key"] in f for f in files), f"{event['key']} has no row in declared_candidates_world.WORLD"


# ---------- the world lists ----------

def test_a_world_list_keeps_what_was_known_and_is_not_emptied_by_one_read(tmp_path):
    entry = world.WorldList("pres_x_candidates.json", "2027 X presidential election")
    path = tmp_path / entry.file
    path.write_text(json.dumps({"candidates": [{"name": "Only Interested", "affiliation": None}]}), encoding="utf-8")
    world.apply(entry, "== Candidates ==\n=== Potential ===\n* [[Only Interested]]\n", tmp_path)
    assert json.loads(path.read_text(encoding="utf-8"))["candidates"] == []              # a list from before this rule is replaced outright
    world.apply(entry, "== Candidates ==\n=== Declared ===\n* [[A Person]] (PX)\n* [[B Person]]\n", tmp_path)
    held = json.loads(path.read_text(encoding="utf-8"))
    held["candidates"][0]["photo"] = "/static/images/a.png"
    path.write_text(json.dumps(held), encoding="utf-8")
    world.apply(entry, "== Candidates ==\n=== Declared ===\n* [[A Person]] (PX)\n", tmp_path)
    after = json.loads(path.read_text(encoding="utf-8"))["candidates"]
    assert [(c["name"], c["affiliation"], c["photo"]) for c in after] == [("A Person", "PX", "/static/images/a.png")]
    world.apply(entry, "== Candidates ==\n=== Declared ===\n* [[A Person]]\n* [[B Person]]\n", tmp_path)
    assert world.apply(entry, "A page being rewritten.", tmp_path) is None
    assert len(json.loads(path.read_text(encoding="utf-8"))["candidates"]) == 2

def test_a_plain_candidates_list_counts_only_once_it_says_it_is_the_final_ballot(tmp_path):
    from app.services import declared_candidates as dc, declared_candidates_world as world
    listed = "==Candidates==\n{lead}\n* '''[[Sadyr Japarov]]''' \u2014 incumbent president.\n* '''Azamat Esenbekov''' \u2014 economist.\n==Polls==\n"
    final = listed.format(lead="Nine candidates made the final ballot:")
    assert [p.name for p in dc.declared_people(final)] == ["Sadyr Japarov", "Azamat Esenbekov"]
    other = listed.format(lead="These people have been mentioned:")
    assert dc.declared_people(other) == []
    # A single held name is not lost while the article still lists it.
    entry = world.WorldList("x.json", "2027 Kyrgyz presidential election")
    path = tmp_path / "x.json"
    path.write_text('{"basis": "declared", "candidates": [{"name": "Sadyr Japarov"}]}', encoding="utf-8")
    assert world.apply(entry, other, tmp_path) is None and "Japarov" in path.read_text(encoding="utf-8")
