"""The 2028 U.S. elections (Senate, House, governors): same tables as 2026, kept apart by the election-year scoping, with the United States the one country
open on the 2028 world map."""
import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes_map import _key_race, _senate_cycle, senate_info
from app.db import Base
from app.models.election import Office, OfficeType, State
from app.services.race_calling_service import ballot_unsettled
from ingestion.build_us_2028 import declared, primaries, same_person, sortname, table_candidates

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
    assert {r["election_date"] for r in rows() if r["election_type"] == "GENERAL"} == {"2028-11-07"}
    assert all(r["source_url"].startswith("https://") for r in rows())
    names = Counter((r["state_abbr"], r["office_type"], r["district"], r["candidate_name"]) for r in rows() if r["candidate_name"])      # nobody twice for a seat
    assert max(names.values()) == 1
    classes = json.loads((ROOT / "app" / "static" / "data" / "us_senate_2028.json").read_text(encoding="utf-8"))["states"]
    assert set(classes) == {r[0] for r in senate} and all(classes[r[0]]["special"] == (r[3] == "true") for r in senate)


def test_every_2028_state_has_a_poll_close_time_in_local_time():
    with open(ROOT / "ingestion" / "election_calendar_2028.csv", encoding="utf-8") as f:
        calendar = list(csv.DictReader(f))
    assert {r["state_abbr"] for r in rows()} <= {c["state_abbr"] for c in calendar}
    assert all(len(c["local_close_time"]) == 5 and "/" in c["timezone"] for c in calendar)
    days = {(c["state_abbr"], c["election_date"]) for c in calendar}
    assert {(r["state_abbr"], r["election_date"]) for r in rows()} <= days          # every race day, primaries included, has a close time
    assert {r["state_abbr"] for r in rows()} <= {state for state, day in days if day == "2028-11-07"}


def test_each_state_has_a_dated_and_sourced_2028_primary():
    found = primaries()
    assert len(found) == 51 and {a for a, r in found.items() if r["system"] != "PARTISAN"} == {"AK", "CA", "WA"}
    for abbr, row in found.items():
        day = date.fromisoformat(row["election_date"])
        weekday = {"HI": 5, "LA": 5, "TN": 3}.get(abbr, 1)          # Saturdays in Hawaii and Louisiana, a Thursday in Tennessee, otherwise Tuesdays
        assert day.weekday() == weekday and date(2028, 3, 1) <= day <= date(2028, 9, 30), (abbr, day)
        assert row["source_url"].startswith("https://") and row["rule"] and row["checked"]


def test_2028_seats_have_primaries_like_2026():
    found = primaries()
    seats = {}
    for r in rows():
        seats.setdefault((r["state_abbr"], r["office_type"], r["district"], r["is_special"]), []).append(r)
    without = []
    for (abbr, _, _, special), seat in seats.items():
        general = [r for r in seat if r["election_type"] == "GENERAL"]
        early = [r for r in seat if r["election_type"] == "PRIMARY"]
        assert general
        if not early:
            without.append((abbr, special))
            continue
        assert {r["election_date"] for r in early} == {found[abbr]["election_date"]}
        parties = {r["party"] for r in early}
        assert parties == ({"DEM", "REP"} if found[abbr]["system"] == "PARTISAN" else {""})
        assert all(r["candidate_party"] == r["party"] for r in early if r["party"] and r["candidate_name"])
        assert all(r["candidate_party"] not in parties for r in general if r["candidate_name"])          # no nominee before the primary
    assert without == []                       # every seat, specials included, is nominated at a primary this year's files know about
    # A special election has primaries only where a statute says it is nominated at the regular primary (Tennessee: Tenn. Code 2-16-101(a)).
    with open(ROOT / "ingestion" / "special_primaries_2028.csv", newline="", encoding="utf-8") as f:
        regular_primary = {r["state_abbr"] for r in csv.DictReader(f) if r["source_url"].startswith("https://") and r["rule"].strip()}
    assert {abbr for (abbr, _, _, special), seat in seats.items() if special == "true"} == regular_primary == {"TN"}


def test_a_declared_list_is_never_an_uncontested_seat():
    race = SimpleNamespace(election_date=date(2028, 3, 7))
    assert ballot_unsettled(race, today=date(2026, 12, 1))
    assert not ballot_unsettled(race, today=date(2028, 2, 1))
    assert not ballot_unsettled(SimpleNamespace(election_date=date(2026, 3, 3)), today=date(2025, 12, 1))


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
    assert info["47"]["title"] == "2028 Tennessee Class I Senate Election"          # plain "Senate" (owner, 2026-12-22)


def test_front_end_wiring():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "function enterUnitedStates2028" in js and 'registerWorldYearCountry(2028, "USA"' in js
    assert js.count("registerWorldYearCountry(2028,") == 1                           # the United States is the only country open in 2028
    years = (ROOT / "app" / "static" / "js" / "world_year.js").read_text(encoding="utf-8")
    assert "2028: { electionContext: false }" in years
    assert 'data-world-year="2028"' in (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert 'body.us-2028-mode #national-office-toggle [data-office]:not([data-office="SENATE"])' in css
