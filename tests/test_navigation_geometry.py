"""Prepared navigation never publishes votes or mutates source boundaries."""
import asyncio
import gzip
import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from starlette.requests import Request

from ingestion import prepare_navigation_geometry as geometry


def test_build_preserves_source_and_publishes_only_geometry(tmp_path, monkeypatch):
    monkeypatch.setattr(geometry, 'ROOT', tmp_path)
    monkeypatch.setattr(geometry, 'OUT', tmp_path / 'app/static/data/navigation')
    from app.services import district_overview
    monkeypatch.setattr(district_overview, 'CACHE_ROOT', tmp_path / 'overviews')
    boundary = {'type': 'Polygon', 'coordinates': [[[-95.1, 30], [-95, 30], [-95, 31], [-95.1, 30]]]}
    collection = json.dumps({'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'geometry': boundary}]})
    db_path = tmp_path / 'source.db'
    with sqlite3.connect(db_path) as db:
        db.executescript('''CREATE TABLE states(fips TEXT); INSERT INTO states VALUES('48'),('02');
          CREATE TABLE counties(fips TEXT,name TEXT,state_fips TEXT,geometry_geojson TEXT);
          CREATE TABLE alaska_house_districts(district_number TEXT,name TEXT,geometry_geojson TEXT);
          CREATE TABLE districts(fips TEXT,district_number TEXT,name TEXT,is_at_large INTEGER,cook_pvi TEXT,state_fips TEXT,geometry_geojson TEXT);''')
        db.execute('INSERT INTO counties VALUES(?,?,?,?)', ('48001', 'Anderson', '48', collection))
        db.execute('INSERT INTO alaska_house_districts VALUES(?,?,?)', ('01', 'District 1', collection))
        db.execute('INSERT INTO districts VALUES(?,?,?,?,?,?,?)', ('4801', '1', 'District 1', 0, 'R+1', '48', collection))
    source = db_path.read_bytes()
    legislative = tmp_path / 'app/static/data/legislative'
    legislative.mkdir(parents=True)
    (legislative / '48_upper.geojson').write_text(json.dumps({'features': [{'id': '001', 'geometry': boundary,
        'properties': {'name': 'District 1', 'district_id': '001', 'votes': 123, 'candidate': 'Must not publish'}}]}))
    manifest = geometry.build(db_path)
    assert db_path.read_bytes() == source
    assert set(manifest['assets']) == {'counties:48', 'counties:02', 'house:48', 'legislature:48:upper'}
    for asset in manifest['assets'].values():
        path = geometry.OUT / asset['url'].rsplit('/', 1)[1]
        content = path.read_bytes()
        assert hashlib.sha256(content).hexdigest()[:16] in path.name
        assert gzip.decompress(path.with_suffix('.geojson.gz').read_bytes()) == content
        assert 'votes' not in content.decode() and 'candidate' not in content.decode()
    alaska = json.loads((geometry.OUT / manifest['assets']['counties:02']['url'].rsplit('/', 1)[1]).read_bytes())
    assert alaska['features'][0]['properties']['fips'] == '01'
    assert geometry.build(db_path) == manifest
    for family, asset in manifest['bundles'].items():
        path = geometry.OUT / asset['url'].rsplit('/', 1)[1]
        content = path.read_bytes()
        maps = json.loads(content)
        assert set(maps) == {key for key in manifest['assets'] if key.startswith(family + ':')}
        assert gzip.decompress(path.with_suffix('.json.gz').read_bytes()) == content
        assert hashlib.sha256(content).hexdigest()[:16] in path.name


@pytest.mark.parametrize('encoding,compressed', [('gzip', True), ('br, gzip;q=0.8', True), ('gzip;q=0', False), ('identity', False), ('*;q=0.5', True), ('gzip;q=0,*;q=1', False)])
def test_precompressed_navigation_skips_generation_scan(tmp_path, monkeypatch, encoding, compressed):
    from app import main
    monkeypatch.setattr(main, 'BASE_DIR', tmp_path)
    def no_scan():
        raise AssertionError('immutable navigation must not scan election generations')
    monkeypatch.setattr(main.data_generations, 'default_store', no_scan)
    path = tmp_path / 'static/data/navigation/counties_48.0123456789abcdef.geojson.gz'
    path.parent.mkdir(parents=True)
    path.write_bytes(gzip.compress(b'{"features":[]}'))
    request = Request({'type': 'http', 'method': 'GET', 'path': '/static/data/navigation/' + path.name[:-3],
        'headers': [(b'accept-encoding', encoding.encode())]})
    response = main._serve_data_generation(request)
    if compressed:
        assert response.headers['content-encoding'] == 'gzip'
        assert 'immutable' in response.headers['cache-control']
        assert response.headers['vary'] == 'Accept-Encoding'
    else:
        assert response is None


def test_official_coverage_scans_once_and_reloads(monkeypatch):
    from app.services import official_legislative as official
    class Bindings(dict):
        scans = 0
        def values(self):
            self.scans += 1
            return super().values()
    data = {'races': Bindings({'1': {'fips': '48'}})}
    monkeypatch.setattr(official, 'registry', lambda: data)
    provider = official.OfficialLegislativeResultsProvider()
    for _ in range(100):
        assert provider.covers_state('48')
    assert data['races'].scans == 1
    data = {'races': Bindings({'2': {'fips': '26'}})}
    assert not provider.covers_state('48') and provider.covers_state('26')
    assert data['races'].scans == 1


def test_html_preloads_only_boundary_families_and_missing_manifest_is_safe(tmp_path, monkeypatch):
    from app.api import routes_map
    monkeypatch.setattr(routes_map, '_STATIC_DIR', tmp_path)
    assert routes_map._navigation_preloads() == []
    path = tmp_path / 'data/navigation/manifest.json'
    path.parent.mkdir(parents=True)
    bundles = {family: {'url': '/static/data/navigation/' + family + '.hash.json'} for family in ('counties', 'house', 'legislature')}
    path.write_text(json.dumps({'bundles': bundles, 'votes': 'never preload'}))
    assert routes_map._navigation_preloads() == [entry['url'] for entry in bundles.values()]


def test_official_http_initialization_runs_off_event_loop(monkeypatch):
    from app.services import official_legislative as official
    thread = threading.get_ident()
    initialized = []
    class Client:
        def __init__(self, **kwargs):
            initialized.append(threading.get_ident())
        async def get(self, url):
            return httpx.Response(200, content=b'ok', request=httpx.Request('GET', url))
    monkeypatch.setattr(official.httpx, 'AsyncClient', Client)
    async def check():
        provider = official.OfficialLegislativeResultsProvider()
        results = await asyncio.gather(provider._get('https://example.com/1'), provider._get('https://example.com/2'))
        assert [r.text for r in results] == ['ok', 'ok']
    asyncio.run(check())
    assert len(initialized) == 1 and initialized[0] != thread


def test_result_validation_runs_off_event_loop_and_preserves_rows(monkeypatch):
    from app.models.election import ElectionType
    from app.services import results_provider as providers, us_general_results
    thread = threading.get_ident()
    validations = []
    rows = [providers.RaceResultRecord('alpha', None, 123, 1.0, 1.0, False,
        datetime.now(timezone.utc), candidate_id=1)]
    def validate(race, result):
        validations.append(threading.get_ident())
        assert result is rows
        return result
    monkeypatch.setattr(us_general_results, 'mapped_official_records', validate)
    class Provider(providers.ResultsProvider):
        GENERAL_ELECTION_READY = True
        async def fetch_results(self, race):
            return rows
    race = SimpleNamespace(id=1, office=SimpleNamespace(state_fips='48', type=None),
        election_type=ElectionType.GENERAL, candidates=[1])
    result = asyncio.run(providers.CompositeResultsProvider([Provider()]).fetch_results(race))
    assert result[0].votes == 123
    assert len(validations) == 1 and validations[0] != thread
