"""Owner, 2026-12-08: every upcoming election lists everybody Wikipedia has as declared, kept current by the program. Fixtures only."""
import json
from datetime import date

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
