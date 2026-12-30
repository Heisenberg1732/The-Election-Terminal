"""The "Subdivision by: Municipality" map: the importer's strictness and the API's contract. Offline, on a four-municipality New Jersey fixture (real identities, simplified shapes)."""
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import Candidate, ElectionType, MunicipalSnapshot, Office, OfficeType, Race
from app.services import municipal_service
from ingestion import load_municipal_results as loader

FIX = Path(__file__).parent / "fixtures" / "municipal"
NEWARK, MONTCLAIR, FRANKLIN_GLOUCESTER, FRANKLIN_SOMERSET = "3401351000", "3401347500", "3401524840", "3403524900"


@pytest.fixture(autouse=True)
def fixture_boundaries(monkeypatch):
    monkeypatch.setattr(loader, "state_path", lambda fips: FIX / f"{fips}.json")
    monkeypatch.setattr(municipal_service, "state_path", lambda fips: FIX / f"{fips}.json")
    municipal_service._read.cache_clear()


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    office = Office(id=1, state_fips="34", type=OfficeType.SENATE)
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
    florida = Race(id=2, office_id=2, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
    session.add_all([office, Office(id=2, state_fips="12", type=OfficeType.SENATE), race, florida,
                     Candidate(id=1, race_id=1, name="Alex Alpha", party="DEM"), Candidate(id=2, race_id=1, name="Blair Beta", party="REP"),
                     Candidate(id=3, race_id=2, name="Casey Gamma", party="DEM")])
    session.commit()
    yield session
    session.close()


def row(geoid="", county="", municipality="", candidate="Alex Alpha", votes="600", **extra):
    return {"race_id": "1", "geoid": geoid, "county": county, "municipality": municipality, "candidate": candidate, "votes": votes, "source_name": "Test Clerk", "source_url": "https://example.test/r.csv", **extra}


def both(geoid="", county="", municipality="", alpha=600, beta=400):
    return [row(geoid, county, municipality, "Alex Alpha", str(alpha)), row(geoid, county, municipality, "Blair Beta", str(beta))]


def test_rows_load_by_geoid_and_by_county_and_name_with_shares_computed_here(db):
    result = loader.load_rows(db, both(NEWARK) + both(county="Essex", municipality="Montclair Twp", alpha=300, beta=700))
    assert result["loaded"] == 4 and result["municipalities"] == 2 and not result["rejected"]
    newark = {s.candidate_id: s for s in db.query(MunicipalSnapshot).filter_by(municipality_geoid=NEWARK)}
    assert newark[1].vote_pct == pytest.approx(0.6) and newark[2].vote_pct == pytest.approx(0.4)
    assert db.query(MunicipalSnapshot).filter_by(municipality_geoid=MONTCLAIR, candidate_id=2).one().votes == 700


def test_a_name_shared_by_two_municipalities_needs_its_county(db):
    ok = loader.load_rows(db, both(county="Gloucester", municipality="Franklin Township"))
    assert ok["loaded"] == 2 and db.query(MunicipalSnapshot).filter_by(municipality_geoid=FRANKLIN_GLOUCESTER).count() == 2
    ambiguous = loader.load_rows(db, both(county="Essex", municipality="Franklin Township"))                # no Franklin in Essex
    assert ambiguous["loaded"] == 0 and "no municipality" in ambiguous["rejected"][0]
    unknown = loader.load_rows(db, both(geoid="3499999999"))
    assert unknown["loaded"] == 0 and "unknown municipality GEOID" in unknown["rejected"][0]


def test_a_candidate_that_is_not_exactly_one_of_the_race_is_rejected_and_a_partial_set_rejects_the_municipality(db):
    stranger = loader.load_rows(db, [row(NEWARK, candidate="Nobody Atall"), row(NEWARK, candidate="Blair Beta", votes="400")])
    assert any("not exactly one candidate" in r for r in stranger["rejected"]) and stranger["loaded"] == 0
    partial = loader.load_rows(db, [row(NEWARK, candidate="Alex Alpha")] + both(MONTCLAIR))                  # Newark lacks Blair Beta, whom the same file gives Montclair
    assert partial["loaded"] == 2 and any("missing Blair Beta" in r for r in partial["rejected"])
    assert db.query(MunicipalSnapshot).filter_by(municipality_geoid=NEWARK).count() == 0


def test_source_race_votes_and_state_are_all_required_or_rejected(db):
    bad = [dict(row(NEWARK), source_name=""), dict(row(NEWARK), votes="many"), dict(row(NEWARK), race_id="999"), dict(row(NEWARK), race_id="2"), dict(row(NEWARK), race_id="")]
    result = loader.load_rows(db, bad)
    assert result["loaded"] == 0 and len(result["rejected"]) == 5
    assert any("source_name is required" in r for r in result["rejected"]) and any("has no municipal map" in r for r in result["rejected"])


def test_reloading_a_file_replaces_its_rows_and_a_dry_run_writes_nothing(db):
    loader.load_rows(db, both(NEWARK))
    loader.load_rows(db, both(NEWARK, alpha=450, beta=550))                                                  # a corrected file
    rows = db.query(MunicipalSnapshot).filter_by(municipality_geoid=NEWARK).all()
    assert len(rows) == 2 and {s.votes for s in rows} == {450, 550}
    before = db.query(MunicipalSnapshot).count()
    assert loader.load_rows(db, both(MONTCLAIR), dry_run=True)["loaded"] == 2 and db.query(MunicipalSnapshot).count() == before


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def test_only_these_states_are_offered_the_municipal_map(client):
    states = client.get("/api/subdivisions").json()["states"]
    assert set(states) == {"05", "17", "20", "26", "27", "31", "34", "36", "39", "42", "46", "55"} and states["34"]["name"] == "New Jersey"
    assert states['39']['name']=='Ohio'
    assert all(state['kinds'] == ['MUNICIPALITY'] for state in states.values())
    assert client.get("/api/state/12/municipalities.geojson").status_code == 404
    assert client.get("/api/state/34/municipalities.geojson?race_id=424242").status_code == 404


def test_us_precinct_result_views_are_no_longer_public_routes(client):
    assert client.get('/api/state/05/precincts.geojson?race_id=159').status_code == 404
    assert client.get('/api/state/48/precincts.geojson').status_code == 404
    assert client.get('/api/state/05/legislature/lower/district/066/counties.geojson?subdivision=PRECINCT').status_code == 400


def test_the_municipal_map_carries_the_county_maps_properties_and_says_how_much_is_real(client, db):
    loader.load_rows(db, both(NEWARK, alpha=600, beta=400))
    body = client.get("/api/state/34/municipalities.geojson?race_id=1").json()
    features = {f["properties"]["fips"]: f["properties"] for f in body["features"]}
    assert len(features) == 4 and body["municipal_coverage"] == {"units": 4, "with_results": 1, "sources": ["Test Clerk"]}
    newark = features[NEWARK]
    assert newark["has_results"] and newark["leading_candidate"] == "Alex Alpha" and newark["leading_party"] == "DEM"
    assert newark["margin"] == pytest.approx(0.2) and newark["pct_reporting"] == 1.0
    assert [c["name"] for c in newark["candidates"]] == ["Alex Alpha", "Blair Beta"] and newark["candidates"][0]["votes"] == 600
    assert features[MONTCLAIR]["has_results"] is False and "candidates" not in features[MONTCLAIR]     # no row, no result: nothing is filled in
    assert features[NEWARK]["name"] == "Newark"                                                         # no "Newark City": the type word is dropped for a city or township
    assert features[FRANKLIN_GLOUCESTER]["name"] == "Franklin (Gloucester County)"             # a shared name carries its county


def test_without_a_race_every_municipality_is_empty_and_the_note_says_none(client):
    body = client.get("/api/state/34/municipalities.geojson").json()
    assert all(f["properties"]["has_results"] is False for f in body["features"])
    assert body["municipal_coverage"]["with_results"] == 0


@pytest.mark.parametrize('alpha,beta', [(0, 0), (50, 50)])
def test_zero_votes_and_ties_do_not_shade_for_an_arbitrary_party(client, db, alpha, beta):
    loader.load_rows(db, both(NEWARK, alpha=alpha, beta=beta))
    body = client.get('/api/state/34/municipalities.geojson?race_id=1').json()
    town = next(f['properties'] for f in body['features'] if f['properties']['fips'] == NEWARK)
    assert town['leading_party'] is None and town['leading_candidate'] is None
    assert sum(c['votes'] for c in town['candidates']) == alpha + beta


def test_legislative_municipalities_use_district_votes_and_clipped_shapes(client, db, monkeypatch, tmp_path):
    import json
    from shapely.geometry import shape, mapping, box
    from app.api import routes_state_legislative as legislative
    path = tmp_path / '34.json'
    path.write_bytes((FIX / '34.json').read_bytes())
    monkeypatch.setattr(municipal_service, 'state_path', lambda fips: path)
    municipal_service._clip.cache_clear()
    municipal_service._spatial_index.cache_clear()
    polygon = mapping(box(-74.25, 40.68, -74.18, 40.75))
    monkeypatch.setattr(legislative, '_state_entry', lambda fips: {'fips': fips})
    monkeypatch.setattr(legislative, '_chamber_entry', lambda state, chamber: {'key': 'lower'})
    monkeypatch.setattr(legislative, '_geojson', lambda fips, chamber: {'features': [
        {'id': '001', 'geometry': polygon, 'properties': {'name': 'District 1'}}]})
    office = Office(id=3, state_fips='34', type=OfficeType.STATE_LEG_LOWER, district='001')
    r = Race(id=3, office=office, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
    r.candidates = [Candidate(id=4, name='District Democrat', party='DEM'), Candidate(id=5, name='District Republican', party='REP')]
    db.add(r)
    db.commit()
    loader.load_rows(db, both(NEWARK, alpha=600, beta=400))
    loader.load_rows(db, [{'race_id': 3, 'candidate_id': cid, 'geoid': NEWARK, 'votes': votes,
                          'source_name': 'District canvass'} for cid, votes in [(4, 12), (5, 8)]])
    url = '/api/state/34/legislature/lower/district/001/counties.geojson?subdivision=MUNICIPALITY'
    response = client.get(url + '&race_id=3')
    assert response.status_code == 200
    features = response.json()['features']
    assert len(features) == 1
    p = features[0]['properties']
    assert p['fips'] == NEWARK and p['leading_party'] == 'DEM'
    assert [c['votes'] for c in p['candidates']] == [12, 8]
    assert not p['population_describes_shape']                       # a clipped portion is not the whole town
    assert shape(polygon).covers(shape(features[0]['geometry']))
    assert client.get(url + '&race_id=1').status_code == 404
    assert client.get(url + '&race_id=999').status_code == 404
    assert client.get(url.replace('/001/', '/002/') + '&race_id=3').status_code == 404


def test_an_explicit_candidate_id_skips_the_name_match_and_a_duplicate_candidate_row_does_not_block_a_race(db):
    db.add(Candidate(id=9, race_id=1, name="Alex A. Alpha", party="DEM"))                                      # the same person entered twice
    db.commit()
    rows = [dict(row(NEWARK), candidate="", candidate_id="1", votes="600"), dict(row(NEWARK), candidate="", candidate_id="2", votes="400")]
    result = loader.load_rows(db, rows)
    assert result["loaded"] == 2 and not result["rejected"]
    wrong_race = loader.load_rows(db, [dict(row(MONTCLAIR), candidate="", candidate_id="3")])                  # candidate 3 belongs to another race
    assert wrong_race["loaded"] == 0 and "candidate_id 3" in wrong_race["rejected"][0]


def test_a_new_source_batch_does_not_mix_in_old_candidate_ids(db):
    from datetime import datetime, timedelta, timezone
    earlier = datetime.now(timezone.utc) - timedelta(days=1)
    loader.load_rows(db, both(NEWARK), now=earlier)
    db.add(Candidate(id=9, race_id=1, name="Alex A. Alpha", party="DEM"))
    db.commit()
    newer = [dict(row(NEWARK), candidate_id='9', votes='700', source_name='New official export'),
             dict(row(NEWARK, candidate='Blair Beta'), candidate_id='2', votes='300', source_name='New official export')]
    loader.load_rows(db, newer)
    chosen = municipal_service.best_by_municipality(db, 1)[NEWARK]
    assert {r.candidate_id for r in chosen} == {9, 2}
    assert {r.votes for r in chosen} == {700, 300}
    assert db.query(MunicipalSnapshot).count() == 4  # the earlier source remains auditable


def test_boundary_crosswalk_is_read_once_for_a_batch(db, monkeypatch):
    original = loader.Crosswalk
    calls = []
    def counted(state):
        calls.append(state)
        return original(state)
    monkeypatch.setattr(loader, 'Crosswalk', counted)
    loader.load_rows(db, both(NEWARK) + both(MONTCLAIR), dry_run=True)
    assert calls == ['34']
