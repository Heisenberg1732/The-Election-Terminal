"""The territories' governor elections: the extracted official results add up, the loader's rules hold, and a territory behaves like a state on the Governor map."""
import json
from datetime import date, datetime, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import Candidate, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from ingestion import load_territory_governors as loader

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "ingestion" / "territory_data"


def read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_guams_village_results_add_up_to_the_commissions_statewide_totals():
    for name, election in read("guam_2026_governor_by_village.json")["elections"].items():
        assert len(election["villages"]) == 19
        for contest, statewide in election["statewide"].items():
            summed = {}
            for village in election["villages"].values():
                for ticket, votes in village[contest].items():
                    summed[ticket] = summed.get(ticket, 0) + votes
            assert summed == statewide, (name, contest)
    general = read("guam_2026_governor_by_village.json")["elections"]["general"]["statewide"]["GENERAL"]
    assert general["ADA/CALVO"] == 16098 and general["TERLAJE/PEREZ"] == 15048


def test_every_guam_village_heading_resolves_to_a_census_subdivision():
    headings = read("guam_2026_governor_by_village.json")["elections"]["general"]["villages"]
    assert sorted(loader.guam_village(h) for h in headings) == sorted(loader.GUAM_VILLAGES.values())      # 19 distinct villages, none unmatched


def test_the_virgin_islands_districts_plus_unallocated_provisionals_equal_the_certified_total():
    general = read("usvi_2026_governor.json")["general"]
    for name, certified in general["certified_territory"].items():
        districts = sum(d.get(name, 0) for d in general["districts"].values())
        assert districts + general["unallocated_provisional"].get(name, 0) == certified, name
    assert general["certified_territory"]["Stacey Plaskett"] == 12427 and sum(general["unallocated_provisional"].values()) == 2


def test_the_marianas_runoff_is_unofficial_and_the_first_round_certified():
    data = read("cnmi_2026_governor.json")
    assert data["general"]["status"].startswith("Certified") and data["runoff"]["status"].startswith("UNOFFICIAL")
    for block in (data["general"], data["runoff"]):
        for candidate in block["candidates"]:
            assert candidate["total"] == sum(v for v in candidate["districts"].values() if v) + candidate["early_voting"] + candidate["absentee"]
    assert [c["total"] for c in data["general"]["candidates"]] == [5043, 6437, 1537]


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_write_results_keeps_official_percentages_and_replaces_earlier_snapshots(db):
    loader.load_states(db)
    office = loader.governor_office(db, "66", "DEM")
    race = loader.race_for(db, office, ElectionType.GENERAL, date(2026, 11, 3))
    candidates = {"Vicente Ada": loader.candidate_for(db, race, "Vicente Ada", "REP"), "Therese Terlaje": loader.candidate_for(db, race, "Therese Terlaje", "DEM")}
    stamp = datetime(2026, 11, 19, 10, 18)
    for _ in range(2):                                           # re-running replaces, never duplicates
        loader.write_results(db, race, candidates, {"Vicente Ada": 16098, "Therese Terlaje": 15048}, {"6601071600": {"Vicente Ada": 10, "Therese Terlaje": 5}}, stamp=stamp, final=True,
                             winner="Vicente Ada", denominators={"statewide": 31271}, provider="test")
    rows = db.query(ResultSnapshot).filter_by(race_id=race.id, county_fips=None).all()
    assert len(rows) == 2
    ada = next(r for r in rows if r.candidate_id == candidates["Vicente Ada"].id)
    assert round(ada.vote_pct, 4) == 0.5148 and ada.winner is True and ada.is_final is True       # of every vote cast, write-ins included, as the commission prints it
    tamuning = db.query(ResultSnapshot).filter_by(race_id=race.id, county_fips="6601071600").all()
    assert {round(r.vote_pct, 3) for r in tamuning} == {0.667, 0.333}


def test_an_unofficial_count_without_a_progress_figure_hides_the_percentage(db):
    from app.api.routes_map import PROGRESS_UNKNOWN_BASIS, _reported_fraction
    assert _reported_fraction(PROGRESS_UNKNOWN_BASIS, 0.0) is None
    assert _reported_fraction("source_progress", 0.0) == 0.0 and _reported_fraction(None, 0.42) == 0.42


@pytest.fixture
def client(db):
    loader.load_states(db)
    office = loader.governor_office(db, "66", "DEM")
    race = loader.race_for(db, office, ElectionType.GENERAL, date(2026, 11, 3))
    candidates = {"Vicente Ada": loader.candidate_for(db, race, "Vicente Ada", "REP"), "Therese Terlaje": loader.candidate_for(db, race, "Therese Terlaje", "DEM")}
    loader.write_results(db, race, candidates, {"Vicente Ada": 16098, "Therese Terlaje": 15048}, {}, stamp=datetime(2026, 11, 19, 10, 18), final=True, winner="Vicente Ada", provider="test")
    loader.finish(race, final=True, stamp=datetime(2026, 11, 19, 10, 18))
    loader.poll_close(db, "66", date(2026, 11, 3), time(20, 0), "Pacific/Guam", "test")
    db.commit()                                                       # (Puerto Rico is a State row too, with no governor race in 2026)
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def test_a_territory_is_in_the_governor_statuses_like_a_state(client):
    statuses = client.get("/api/states/statuses.json?office_type=GOVERNOR").json()["statuses"]
    assert statuses["66"]["status"] == "CALLED" and statuses["66"]["election_result"]["called_party"] == "REP" and statuses["66"]["election_result"]["flipped"] is True
    assert statuses["72"]["status"] == "NO_DATA"                      # no governor election in 2026: the map leaves it out


def test_front_end_draws_territories_on_the_governor_maps():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'currentNationalOfficeType === "GOVERNOR" && (usElectionYear === 2026 || usElectionYear === 2028)' in js
    assert "TERRITORY_FIPS.has(fips)" in js and "statuses[fips].status !== \"NO_DATA\"" in js
    for abbr in ("gu", "vi", "mp", "pr", "as"):
        assert (ROOT / "app" / "static" / "images" / "flags" / "states" / f"{abbr}.svg").exists()


def test_registered_voters_and_city_pins_cover_the_2026_territories(db):
    registration, places = read("registered_voters.json"), read("places.json")
    assert sum(registration["guam"]["villages"].values()) == 59178 and set(registration["usvi"]["districts"]) == {"STX", "STT-STJ"}
    assert set(registration["cnmi"]["islands"]) == {"Saipan", "Tinian", "Rota"}
    loader.load_states(db)
    loader.load_registration(db)
    loader.load_places(db)
    db.commit()
    from app.models.election import CountyVoterRegistration, Place
    assert db.query(CountyVoterRegistration).count() == 19 + 2 + 3
    guam = db.query(Place).filter_by(state_fips="66").all()
    assert len(guam) == 19 and [p.name for p in guam if p.is_capital] == ["Hagåtña"]
