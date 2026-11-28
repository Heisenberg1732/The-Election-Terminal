# ruff: noqa: F811
"""Smaller transfer must preserve real results, geography IDs and source batches."""
from datetime import datetime, timedelta
import json

from app.models.election import MunicipalSnapshot, State, County, ResultSnapshot, HistoricalCountyResult, HistoricalOfficeType
from app.services import municipal_service
from tests.test_municipal_results import db, client, fixture_boundaries, both, NEWARK, loader  # noqa: F401


def test_municipal_properties_response_is_identical_except_geometry(client, db):
    loader.load_rows(db, both(NEWARK))
    full = client.get('/api/state/34/municipalities.geojson?race_id=1').json()
    thin = client.get('/api/state/34/municipalities.geojson?race_id=1&include_geometry=false').json()
    assert thin['municipal_coverage'] == full['municipal_coverage']
    assert [f['properties'] for f in thin['features']] == [f['properties'] for f in full['features']]
    assert all(f['geometry'] is None for f in thin['features'])
    assert len(json.dumps(thin)) < len(json.dumps(full))


def test_county_properties_keep_counts_candidates_and_missing_results(client, db, monkeypatch):
    from app.api import routes_map
    original = routes_map.race_calling_service.statewide_latest_snapshots
    calls = []
    def counted(*args, **kwargs):
        calls.append(args[1])
        return original(*args, **kwargs)
    monkeypatch.setattr(routes_map.race_calling_service, 'statewide_latest_snapshots', counted)
    db.add(State(fips='34', name='New Jersey', abbr='NJ', timezone_ids='America/New_York'))
    shape = json.dumps({'type': 'FeatureCollection', 'features': [{'geometry': {'type': 'Polygon', 'coordinates': [[[0,0],[1,0],[1,1],[0,0]]]}}]})
    db.add_all([County(fips='34013', name='Essex', state_fips='34', geometry_geojson=shape),
                County(fips='34015', name='Gloucester', state_fips='34', geometry_geojson=shape)])
    for cid, votes in [(1, 60), (2, 40)]:
        db.add(ResultSnapshot(race_id=1,candidate_id=cid,county_fips='34013',votes=votes,vote_pct=votes/100,
            pct_reporting=1,is_final=True,timestamp=datetime(2026,11,4)))
    db.commit()
    full = client.get('/api/state/34/counties.geojson?race_id=1').json()
    assert calls == [1]
    calls.clear()
    thin = client.get('/api/state/34/counties.geojson?race_id=1&include_geometry=false').json()
    assert calls == [1]
    assert [f['properties'] for f in thin['features']] == [f['properties'] for f in full['features']]
    assert all(f['geometry'] is None for f in thin['features'])
    assert [f['properties']['has_results'] for f in thin['features']] == [True, False]


def test_house_district_properties_omit_coordinates_without_changing_results(client, db, monkeypatch):
    import geopandas as gpd
    from shapely.geometry import Polygon
    from app.api import routes_map
    from app.models.election import District, Office, OfficeType

    db.add(State(fips='34', name='New Jersey', abbr='NJ', timezone_ids='America/New_York'))
    office = db.get(Office, 1)
    office.type = OfficeType.HOUSE
    office.district = '1'
    db.add(District(fips='3401', state_fips='34', name='District 1', district_number='1'))
    for cid, votes in [(1, 60), (2, 40)]:
        db.add(ResultSnapshot(race_id=1, candidate_id=cid, county_fips='34013', votes=votes,
            vote_pct=votes/100, pct_reporting=1, is_final=True, timestamp=datetime(2026,11,4)))
    db.commit()
    monkeypatch.setattr(routes_map, 'seed_districts_for_state', lambda *a, **kw: None)
    clipped = gpd.GeoDataFrame({'GEOID':['34013','34015'], 'DISPLAY_NAME':['Essex','Gloucester'],
        'geometry':[Polygon([(0,0),(1,0),(1,1),(0,0)]), Polygon([(1,0),(2,0),(2,1),(1,0)])]}, crs='EPSG:4326')
    monkeypatch.setattr(routes_map, 'counties_clipped_to_district', lambda *a, **kw: clipped)
    url='/api/state/34/district/3401/counties.geojson?race_id=1'
    full = client.get(url)
    thin = client.get(url+'&include_geometry=false')
    assert full.status_code == thin.status_code == 200
    full, thin = full.json(), thin.json()
    assert [f['properties'] for f in thin['features']] == [f['properties'] for f in full['features']]
    assert [f['properties']['has_results'] for f in thin['features']] == [True, False]
    assert all(f['geometry'] is None for f in thin['features'])
    assert all(f['geometry'] is not None for f in full['features'])
    assert len(json.dumps(thin)) < len(json.dumps(full))
    # Wrong-state and wrong-district requests must not color a valid map
    # using another contest's final district-wide fallback.
    assert client.get(url.replace('race_id=1', 'race_id=2')).status_code == 404
    assert client.get(url.replace('race_id=1', 'race_id=999')).status_code == 404
    office.district = '2'
    db.commit()
    assert client.get(url).status_code == 404


def test_state_scope_rejects_another_states_race(client, db):
    db.add(State(fips='34', name='New Jersey', abbr='NJ', timezone_ids='America/New_York'))
    db.commit()
    assert client.get('/api/state/34/race/2/results').status_code == 404
    assert client.get('/api/state/34/counties.geojson?race_id=2&include_geometry=false').status_code == 404


def test_latest_municipal_batch_uses_timestamp_source_and_id_not_biggest_votes(db):
    before = datetime(2026,11,4)
    later = before + timedelta(minutes=1)
    def add(cid, votes, stamp, source):
        db.add(MunicipalSnapshot(race_id=1, municipality_geoid=NEWARK,candidate_id=cid,
            votes=votes,vote_pct=votes/1000,pct_reporting=.5,timestamp=stamp,source_name=source))
    add(1, 900, before, 'old')
    add(2, 100, before, 'old')
    add(1, 800, later, 'first source')
    add(1, 500, later, None)
    add(2, 400, later, None)
    add(1, 450, later, None)
    db.commit()
    assert {r.candidate_id: r.votes for r in municipal_service.best_by_municipality(db,1)[NEWARK]} == {1:450, 2:400}


def test_historical_weights_keep_latest_matched_year_all_contests_nulls_and_corrections(db):
    from app.api.routes_map import _county_vote_weights
    def add(county, year, office, rep, dem, other=0):
        db.add(HistoricalCountyResult(state_fips='34',county_fips=county,source_county_fips=county or 'unmatched',
            year=year,office_type=office,rep_votes=rep,dem_votes=dem,other_votes=other,source_url='https://example.test'))
    add('34013',2020,HistoricalOfficeType.PRESIDENT,900,100)
    add('34013',2024,HistoricalOfficeType.PRESIDENT,100,200,None)
    add('34013',2024,HistoricalOfficeType.SENATE,None,100)
    add('34015',2024,HistoricalOfficeType.PRESIDENT,300,300)
    add(None,2028,HistoricalOfficeType.PRESIDENT,10000,10000)
    db.commit()
    assert _county_vote_weights(db,'34') == {'34013':.4,'34015':.6}
    assert _county_vote_weights(db,'12') == {}
    row=db.query(HistoricalCountyResult).filter_by(county_fips='34015').one()
    row.rep_votes=100
    row.dem_votes=100
    db.commit()
    assert _county_vote_weights(db,'34') == {'34013':2/3,'34015':1/3}
