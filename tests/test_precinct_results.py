"""The precinct map: which states are offered it, the strict importer, and the selection of the latest batch per precinct."""
import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.geo import precinct_boundaries
from app.geo.municipal_boundaries import MUNICIPAL_STATES
from app.models.election import Base, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, State
from app.services import precinct_service
from ingestion import load_precinct_results as loader

SQUARE = {"type": "Polygon", "coordinates": [[[-105, 41], [-104.9, 41], [-104.9, 41.1], [-105, 41.1], [-105, 41]]]}


def test_only_these_states_have_both_precinct_boundaries_and_a_municipal_map():
    assert set(precinct_boundaries.PRECINCT_STATES) & set(MUNICIPAL_STATES) == {"05", "20", "27", "31", "39", "46", "55"}      # Arkansas, Kansas, Minnesota, Nebraska, Ohio, South Dakota and Wisconsin municipal maps were asked for
    assert not set(precinct_boundaries.PRECINCT_STATES) & {"09", "50"}                 # Connecticut and Vermont already map by town
    assert set(precinct_boundaries.NO_PRECINCT_LAYER) == {"06", "15", "41"}            # no Census voting-district file exists for these three
    assert not set(precinct_boundaries.NO_PRECINCT_LAYER) & set(precinct_boundaries.PRECINCT_STATES)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    path = tmp_path / "56.json"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": SQUARE, "properties": {"fips": "56001000101", "name": "Precinct 1-1", "code": "000101", "county_fips": "56001", "county_name": "Albany", "kind": "precinct"}},
        {"type": "Feature", "geometry": SQUARE, "properties": {"fips": "56001000102", "name": "Fairgrounds", "code": "000102", "county_fips": "56001", "county_name": "Albany", "kind": "precinct"}},
    ]}), encoding="utf-8")
    for module in (loader, precinct_service):
        monkeypatch.setattr(module, "state_path", lambda fips, p=path: p)
    monkeypatch.setattr(precinct_boundaries, "state_path", lambda fips, p=path: p)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="56", name="Wyoming", abbr="WY", timezone_ids="America/Denver"))
    office = Office(state_fips="56", type=OfficeType.SENATE)
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.LIVE)
    db.add(race)
    db.flush()
    for name, party in (("Ann Able", "DEM"), ("Bob Baker", "REP")):
        db.add(Candidate(race_id=race.id, name=name, party=party))
    db.commit()
    yield db, race
    db.close()


def _rows(race, **extra):
    base = {"race_id": race.id, "county": "Albany", "source_name": "Albany County Clerk", "source_url": "https://example.test"}
    return [{**base, "precinct": "000101", "candidate": "Ann Able", "votes": "300"}, {**base, "precinct": "000101", "candidate": "Bob Baker", "votes": "100"},
            {**base, "precinct": "Fairgrounds", "candidate": "Ann Able", "votes": "10"}, {**base, "precinct": "Fairgrounds", "candidate": "Bob Baker", "votes": "90"}]


def test_rows_load_by_code_or_name_and_shares_come_from_the_precinct_rows(world):
    db, race = world
    result = loader.load_rows(db, _rows(race))
    assert result["loaded"] == 4 and result["precincts"] == 2 and result["rejected"] == []
    best = precinct_service.best_by_precinct(db, race.id)
    assert set(best) == {"56001000101", "56001000102"}
    first = {s.candidate.name: s.vote_pct for s in best["56001000101"]}
    assert first == {"Ann Able": 0.75, "Bob Baker": 0.25}


def test_a_precinct_that_cannot_be_matched_is_rejected_not_guessed(world):
    db, race = world
    rows = _rows(race) + [{"race_id": race.id, "county": "Albany", "precinct": "Nowhere", "candidate": "Ann Able", "votes": "5", "source_name": "x"}]
    result = loader.load_rows(db, rows)
    assert any("no precinct 'Nowhere'" in reason for reason in result["rejected"])
    assert result["precincts"] == 2


def test_a_precinct_missing_a_candidate_is_rejected_whole(world):
    db, race = world
    rows = [r for r in _rows(race) if not (r["precinct"] == "Fairgrounds" and r["candidate"] == "Bob Baker")]
    result = loader.load_rows(db, rows)
    assert result["precincts"] == 1 and any("missing Bob Baker" in reason for reason in result["rejected"])


def test_reloading_a_file_replaces_its_own_rows(world):
    db, race = world
    loader.load_rows(db, _rows(race))
    loader.load_rows(db, _rows(race))
    assert sum(len(v) for v in precinct_service.best_by_precinct(db, race.id).values()) == 4


def test_a_state_with_a_municipal_map_is_refused(world):
    db, race = world
    race.office.state_fips = "34"
    db.add(State(fips="34", name="New Jersey", abbr="NJ", timezone_ids="America/New_York"))
    db.commit()
    result = loader.load_rows(db, _rows(race))
    assert result["loaded"] == 0 and any("has no precinct map" in reason for reason in result["rejected"])


def test_the_dry_run_writes_nothing(world):
    db, race = world
    result = loader.load_rows(db, _rows(race), dry_run=True)
    assert result["loaded"] == 4 and precinct_service.best_by_precinct(db, race.id) == {}
