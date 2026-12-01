"""The 2028 U.S. elections (Senate, House, governors): same tables as 2026, kept apart by the election-year scoping, with the United States the one country
open on the 2028 world map."""
import csv
import json
from collections import Counter
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes_map import _key_race, _senate_cycle, senate_info
from app.db import Base
from app.models.election import Office, OfficeType, State
from ingestion.build_us_2028 import declared, same_person, sortname, table_candidates

ROOT = Path(__file__).resolve().parents[1]


def rows():
    with open(ROOT / "ingestion" / "races_candidates_2028.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_the_2028_files_cover_each_chamber_once_with_sources():
    races = {(r["state_abbr"], r["office_type"], r["district"], r["is_special"]) for r in rows()}
    senate = [r for r in races if r[1] == "SENATE"]
    assert len([r for r in senate if r[3] == "false"]) == 34 and len({r[0] for r in senate}) == len(senate)
    assert len([r for r in races if r[1] == "GOVERNOR"]) == 11
    house = [r for r in races if r[1] == "HOUSE"]
    assert len([r for r in house if r[0] != "DC"]) == 435 and [r[2] for r in house if r[0] == "DC"] == ["98"]
    assert {(r["election_type"], r["election_date"]) for r in rows()} == {("GENERAL", "2028-11-07")}      # no primary is scheduled here
    assert all(r["source_url"].startswith("https://") for r in rows())
    names = Counter((r["state_abbr"], r["office_type"], r["district"], r["candidate_name"]) for r in rows() if r["candidate_name"])
    assert max(names.values()) == 1
    classes = json.loads((ROOT / "app" / "static" / "data" / "us_senate_2028.json").read_text(encoding="utf-8"))["states"]
    assert set(classes) == {r[0] for r in senate} and all(classes[r[0]]["special"] == (r[3] == "true") for r in senate)


def test_every_2028_state_has_a_poll_close_time_in_local_time():
    with open(ROOT / "ingestion" / "election_calendar_2028.csv", encoding="utf-8") as f:
        calendar = list(csv.DictReader(f))
    assert {r["state_abbr"] for r in rows()} <= {c["state_abbr"] for c in calendar}
    assert all(c["election_date"] == "2028-11-07" and len(c["local_close_time"]) == 5 and "/" in c["timezone"] for c in calendar)


def test_source_rows_are_read_as_declared_people_only():
    row = "! [[#Ohio|Ohio]]\n| {{Sortname|Jane Q.|Roe}}\n| {{Plainlist|\n*{{Party stripe|Democratic Party (US)}}[[Jane Roe]] (Democratic)\n}}"
    assert sortname(row) == "Jane Q. Roe" and table_candidates(row) == [("Jane Roe", "DEM")] and same_person("Jane Roe", "Jane Q. Roe")
    assert table_candidates("| nowrap | {{Plainlist|\n*TBD\n}}") == []
    article = "==Republican primary==\n===Candidates===\n====Declared====\n*[[John Doe]], mayor\n====Potential====\n*[[Sam Poe]], senator\n"
    assert declared(article) == [("John Doe", "REP")]


def test_2026_office_facts_do_not_reach_2028():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([State(fips="01", name="Alabama", abbr="AL", timezone_ids="America/Chicago"), State(fips="47", name="Tennessee", abbr="TN", timezone_ids="America/Chicago")])
    db.flush()
    offices = [Office(state_fips=f, type=OfficeType.SENATE, senate_class="II", is_key_race=True, election_background="2026 note") for f in ("01", "47")]
    db.add_all(offices)
    db.commit()
    assert _key_race(db, offices[0]) and _senate_cycle(db, offices[0]) == ("II", False)
    db.info["election_year"] = 2028
    assert not _key_race(db, offices[0])
    assert _senate_cycle(db, offices[0]) == ("III", False) and _senate_cycle(db, offices[1]) == ("I", True)
    info = senate_info(db)
    assert info["01"]["title"] == "2028 Alabama Class III Senate Election" and info["01"]["background"] is None
    assert info["47"]["title"] == "2028 Tennessee Class I Special Senate Election"


def test_front_end_wiring():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "function enterUnitedStates2028" in js and 'registerWorldYearCountry(2028, "USA"' in js
    assert js.count("registerWorldYearCountry(2028,") == 1                           # the United States is the only country open in 2028
    years = (ROOT / "app" / "static" / "js" / "world_year.js").read_text(encoding="utf-8")
    assert "2028: { electionContext: false }" in years
    assert 'data-world-year="2028"' in (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert 'body.us-2028-mode #national-office-toggle [data-office]:not([data-office="SENATE"])' in css
