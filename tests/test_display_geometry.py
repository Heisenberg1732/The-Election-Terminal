"""Shared-border repairs preserve water, geography identity and live results."""
import copy
import json

import pytest
import shapely
from shapely.geometry import Polygon, box, mapping, shape
from shapely.strtree import STRtree

from app.geo import display_geometry as geometry


def neighbors(width=0.0005):
    return [Polygon([(0, 0), (.5, 0), (.5, .49), (.5-width, .5), (.5, .51), (.5, 1), (0, 1)]),
            Polygon([(.5, 0), (1, 0), (1, 1), (.5, 1), (.5, .51), (.5+width, .5), (.5, .49)])]


def collection(geometries):
    return {'type': 'FeatureCollection', 'meta': {'year': 2027}, 'features': [
        {'type': 'Feature', 'id': str(i), 'properties': {'name': f'Area {i}', 'votes': 123+i}, 'geometry': mapping(g)}
        for i, g in enumerate(geometries)]}


@pytest.fixture(autouse=True)
def isolated_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(geometry, 'CACHE', tmp_path / 'cache')
    monkeypatch.setattr(geometry, 'ROOT', tmp_path)
    geometry._prepared_geometry.cache_clear()
    geometry._prepared_file.cache_clear()
    yield
    geometry._prepared_geometry.cache_clear()
    geometry._prepared_file.cache_clear()


def test_enclosed_shared_border_gap_closes_without_overlaps_or_moving_existing_land():
    original = neighbors()
    result, count = geometry.stitch_geometries(original)
    assert count == 1
    assert shapely.union_all(result).equals(box(0, 0, 1, 1))
    assert result[0].intersection(result[1]).area == 0
    assert all(before.difference(after).is_empty for before, after in zip(original, result))
    assert geometry.stitch_geometries(result)[1] == 0


def test_explicit_hole_and_island_are_preserved():
    lake = box(.1, .1, .1005, .1005)
    island = box(2, 2, 2.0001, 2.0001)
    original = [box(0, 0, .5, 1).difference(lake), box(.5, 0, 1, 1), island]
    result, count = geometry.stitch_geometries(original)
    assert count == 0
    assert result == original
    assert shapely.union_all(result).intersection(lake).area == 0


def test_water_crossing_two_subdivisions_is_not_filled():
    original = neighbors()
    water = STRtree([box(.4998, .4998, .5002, .5002)])
    result, count = geometry.stitch_geometries(original, water=water)
    assert count == 0 and result == original


def test_wide_holes_open_coastal_inlets_and_unassigned_areas_are_preserved():
    a = box(0, 0, .5, 1).difference(box(.4, .49, .5, .51))
    b = box(.5, 0, 1, 1).difference(box(.5, .49, .6, .51))
    for gs in ([a, b], [a, box(.5, 0, 1, .4)], [box(0, 0, .4, 1), box(.6, 0, 1, 1)]):
        result, count = geometry.stitch_geometries(gs)
        assert count == 0 and result == gs


def test_invalid_input_is_left_for_source_review_and_not_reinterpreted():
    invalid = Polygon([(0, 0), (1, 1), (0, 1), (1, 0), (0, 0)])
    result, count = geometry.stitch_geometries([invalid, box(1, 0, 2, 1)])
    assert count == 0 and result[0] is invalid


def test_both_polygon_windings_survive_stitching():
    from shapely.geometry.polygon import orient
    for sign in (-1, 1):
        gs = [orient(g, sign=sign) for g in neighbors()]
        result, count = geometry.stitch_geometries(gs)
        assert count == 1
        assert all(g.exterior.is_ccw == (sign == 1) for g in result)


def test_live_values_identity_and_source_document_are_untouched():
    document = collection(neighbors())
    before = copy.deepcopy(document)
    output = geometry.prepare_collection(document)
    assert document == before and output['meta'] == before['meta']
    assert [f['id'] for f in output['features']] == ['0', '1']
    assert [f['properties'] for f in output['features']] == [f['properties'] for f in before['features']]
    document['features'][0]['properties']['votes'] = 999
    output = geometry.prepare_collection(document)
    assert output['features'][0]['properties']['votes'] == 999
    assert geometry._prepared_geometry.cache_info().hits == 1
    assert shapely.union_all([shape(f['geometry']) for f in output['features']]).area == 1


def test_disk_cache_survives_restart_and_source_changes_invalidate_it(monkeypatch):
    document = collection(neighbors())
    geometry.prepare_collection(document)
    geometry._prepared_geometry.cache_clear()
    real = geometry.stitch_geometries
    calls = []
    def track(*args, **kwargs):
        calls.append(True)
        return real(*args, **kwargs)
    monkeypatch.setattr(geometry, 'stitch_geometries', track)
    geometry.prepare_collection(document)
    assert not calls
    geometry.prepare_collection(collection(neighbors(.0006)))
    assert len(calls) == 1


def test_static_derivative_keeps_source_bytes_and_has_a_matching_gzip(tmp_path, monkeypatch):
    import gzip
    path = tmp_path / 'map.geojson'
    original = json.dumps(collection(neighbors())).encode()
    path.write_bytes(original)
    prepared, digest = geometry.prepared_file(path)
    assert path.read_bytes() == original
    assert digest in prepared.name
    assert gzip.decompress(prepared.with_suffix('.geojson.gz').read_bytes()) == prepared.read_bytes()
    geometry._prepared_file.cache_clear()
    real = geometry.prepare_collection
    monkeypatch.setattr(geometry, 'prepare_collection', lambda *_: (_ for _ in ()).throw(AssertionError('must use disk index')))
    assert geometry.prepared_file(path) == (prepared, digest)
    monkeypatch.setattr(geometry, 'prepare_collection', real)
    path.write_text(json.dumps(collection([box(0, 0, .5, 1), box(.5, 0, 1, 1)])))
    assert geometry.prepared_file(path) is None


def test_coverage_simplification_keeps_shared_arcs_holes_and_coastline():
    a = Polygon([(0, 0), (.5, 0), (.51, .2), (.49, .4), (.5, .6), (.5, 1), (0, 1)])
    b = box(0, 0, 1, 1).difference(a)
    result = geometry.simplify_coverage([a, b], .03)
    assert shapely.coverage_is_valid(result)
    assert shapely.union_all(result).equals(box(0, 0, 1, 1))
    # Overlaps are retained, with the same owners, after noding shared faces.
    original = [box(0, 0, .6, 1), box(.5, 0, 1, 1)]
    assert all(a.equals(b) for a, b in zip(geometry.simplify_coverage(original, .03), original))


def test_json_response_repairs_geometry_but_leaves_non_map_apis_alone():
    content = {'winner': 'Original', 'votes': 123}
    assert json.loads(geometry.GeometryJSONResponse(content).body) == content
    response = json.loads(geometry.GeometryJSONResponse(collection(neighbors())).body)
    assert shapely.union_all([shape(f['geometry']) for f in response['features']]).area == 1


def test_land_clipping_does_not_round_shared_district_corners_inward(monkeypatch):
    import geopandas as gpd
    from app.geo import load_boundaries
    a = Polygon([(0, 0), (.5, 0), (.6, .5), (.5, 1), (0, 1)])
    b = box(0, 0, 1, 1).difference(a)
    frame = gpd.GeoDataFrame({'GEOID': ['1', '2']}, geometry=[a, b], crs=4326)
    monkeypatch.setattr(load_boundaries, '_US_LAND_POLYGON_CACHE', box(-1, -1, 2, 2))
    result = load_boundaries._clip_to_land(frame)
    assert shapely.union_all(result.geometry).equals(box(0, 0, 1, 1))
    assert result.geometry[0].intersection(result.geometry[1]).area == 0


def test_coverage_simplification_retains_tiny_islands_and_lake_holes():
    mainland = box(0, 0, 1, 1).difference(box(.1, .1, .1001, .1001))
    island = box(2, 2, 2.0001, 2.0001)
    result = geometry.simplify_coverage([mainland, island], .005)
    assert len(result[0].interiors) == 1
    assert not result[1].is_empty


def test_static_serving_uses_active_generation_repairs_etags_and_negotiates_gzip(monkeypatch, tmp_path):
    from starlette.requests import Request
    from app import main
    path = tmp_path / 'active.geojson'
    original = json.dumps(collection(neighbors())).encode()
    path.write_bytes(original)
    class Store:
        def resolve(self, relative):
            assert relative == 'country.geojson'
            return path, 'active-generation', 'original-digest'
    monkeypatch.setattr(main.data_generations, 'default_store', Store)
    def request(headers=()):
        return Request({'type': 'http', 'method': 'GET', 'path': '/static/data/country.geojson',
                        'headers': headers, 'query_string': b''})
    response = main._serve_data_generation(request([(b'accept-encoding', b'gzip')]))
    assert response.path.suffix == '.gz'
    assert response.headers['content-encoding'] == 'gzip'
    assert response.headers['x-data-generation'] == 'active-generation'
    assert response.headers['cache-control'] == 'no-cache'
    assert path.read_bytes() == original
    etag = response.headers['etag']
    assert main._serve_data_generation(request([(b'if-none-match', etag.encode())])).status_code == 304
    plain = main._serve_data_generation(request([(b'accept-encoding', b'gzip;q=0, *;q=1')]))
    assert plain.path.suffix == '.geojson' and 'content-encoding' not in plain.headers
    monkeypatch.setattr(main, 'prepared_file', lambda *_: (_ for _ in ()).throw(OSError('read-only cache')))
    assert main._serve_data_generation(request()).path == path


def test_read_only_cache_still_produces_map_api_geometry(monkeypatch, tmp_path):
    blocked = tmp_path / 'not-a-directory'
    blocked.write_text('x')
    monkeypatch.setattr(geometry, 'CACHE', blocked)
    result = geometry.prepare_collection(collection(neighbors()))
    assert shapely.union_all([shape(f['geometry']) for f in result['features']]).area == 1


def test_exact_border_touches_are_not_map_areas_and_real_small_overlaps_survive():
    import geopandas as gpd
    from shapely.geometry import LineString
    from app.geo import load_boundaries
    frame = gpd.GeoDataFrame({'GEOID': ['large', 'small', 'touch']},
                            geometry=[box(0, 0, 10000, 10000), box(20000, 0, 20100, 600),
                                      LineString([(0, 0), (0, 100)])], crs=6933)
    result = load_boundaries._drop_clip_sliver_rows(frame)
    assert set(result['GEOID']) == {'large', 'small'}
