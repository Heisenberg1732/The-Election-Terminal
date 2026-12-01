"""2027 U.S. governorships (Kentucky, Louisiana, Mississippi): same tables as 2026, kept apart by the election-year scoping in app/db.py."""
import csv
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base, _race_year_bounds
from app.main import app
from app.models.election import ElectionType, Office, OfficeType, Race, State

ROOT = Path(__file__).resolve().parents[1]


def test_year_bounds():
    assert _race_year_bounds(2026) == (None, date(2027, 1, 1))
    assert _race_year_bounds(2027) == (date(2027, 1, 1), date(2028, 1, 1))


def test_races_are_scoped_to_the_requested_election_year():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="21", name="Kentucky", abbr="KY", timezone_ids="America/New_York"))
    db.flush()
    office = Office(state_fips="21", type=OfficeType.GOVERNOR, district=None)
    db.add(office)
    db.flush()
    db.add_all([Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)),
                Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2027, 11, 2))])
    db.commit()
    assert [r.election_date.year for r in db.query(Race).all()] == [2026]
    db.info["election_year"] = 2027
    assert [r.election_date.year for r in db.query(Race).all()] == [2027]


def test_2027_csv_lists_only_the_three_states_with_sourced_dates():
    rows = list(csv.DictReader(open(ROOT / "ingestion" / "races_candidates_2027.csv", encoding="utf-8")))
    governors = [r for r in rows if r["office_type"] == "GOVERNOR"]
    assert {r["state_abbr"] for r in governors} == {"KY", "LA", "MS"}
    assert {r["office_type"] for r in rows} == {"GOVERNOR", "SENATE_SPECIAL"}
    special = [r for r in rows if r["office_type"] == "SENATE_SPECIAL"]
    assert [(r["state_abbr"], r["election_type"], r["election_date"], r["is_special"], r["candidate_name"]) for r in special] == [("MN", "GENERAL", "2027-11-02", "true", "")]   # Klobuchar's seat; nobody declared yet
    dates = {(r["state_abbr"], r["election_type"], r["election_date"]) for r in rows}
    assert ("LA", "GENERAL", "2027-10-09") in dates and ("LA", "GENERAL", "2027-11-20") in dates and not any(d[0] == "LA" and d[1] == "PRIMARY" for d in dates)   # the jungle primary is the general
    assert ("MS", "PRIMARY", "2027-08-03") in dates and ("KY", "PRIMARY", "2027-05-18") in dates
    assert all(r["source_url"].startswith("https://") for r in rows)
    cal = list(csv.DictReader(open(ROOT / "ingestion" / "election_calendar_2027.csv", encoding="utf-8")))
    assert all(c["timezone"].startswith("America/") and len(c["local_close_time"]) == 5 for c in cal)   # local time + zone, converted to ET only at render


def test_national_governor_map_per_year():
    client = TestClient(app)
    status = lambda headers: {f["properties"]["abbr"]: f["properties"]["status"]
                              for f in client.get("/api/states.geojson?office_type=GOVERNOR", headers=headers).json()["features"]}
    y26, y27 = status({}), status({"X-Election-Year": "2027"})
    assert all(y26[a] == "NO_DATA" for a in ("KY", "LA", "MS"))                       # 2027 races never reach the 2026 map
    assert all(y27[a] != "NO_DATA" for a in ("KY", "LA", "MS")) and y27["OH"] == "NO_DATA"


def test_front_end_wiring():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'headers.set("X-Election-Year", String(usElectionYear))' in js and "function enterUnitedStates2027" in js
    assert 'const US_2027_OFFICE = "GOVERNOR"' in js and 'registerWorldYearCountry(NATIONAL_SHELL_YEAR, "USA"' in js
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert 'body.us-2027-mode #national-office-toggle [data-office]:not([data-office="GOVERNOR"])' in css


def test_special_senate_map_only_minnesota_is_open():
    client = TestClient(app)
    status = {f["properties"]["abbr"]: f["properties"]["status"]
              for f in client.get("/api/states.geojson?office_type=SENATE_SPECIAL", headers={"X-Election-Year": "2027"}).json()["features"]}
    assert status["MN"] == "UPCOMING" and {a for a, v in status.items() if v != "NO_DATA"} == {"MN"}
    y26 = {f["properties"]["abbr"]: f["properties"]["status"] for f in client.get("/api/states.geojson?office_type=SENATE_SPECIAL").json()["features"]}
    assert set(y26.values()) == {"NO_DATA"}                                          # the 2027 race never reaches the 2026 map
