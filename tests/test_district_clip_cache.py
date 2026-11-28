"""Prepared geography keeps exact polygons and coalesces cold requests."""
from concurrent.futures import ThreadPoolExecutor
import time

import geopandas as gpd
import pytest
from shapely.geometry import Polygon, MultiPolygon

from app.geo import district_clip_cache as cache


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, 'CACHE_ROOT', tmp_path/'cache')
    root=tmp_path/'sources'
    path=root/'cb_us_county_500k/counties.shp'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'original source')
    return root


def frame():
    first=Polygon([(0,0),(1,.125),(1,1),(0,0)])
    return gpd.GeoDataFrame({'GEOID':['34013','34015'],'DISPLAY_NAME':['Essex','Gloucester'],
        'geometry':[first,MultiPolygon([first,Polygon([(3,0),(4,0),(4,1),(3,0)])])]},crs='EPSG:4326')


def test_disk_round_trip_retains_polygon_coordinates_and_unit_identity(source):
    original=frame()
    first=cache.load_or_build('34','3401',False,source,lambda:original)
    def unexpected():raise AssertionError('must reuse disk cache across process-memory resets')
    second=cache.load_or_build('34','3401',False,source,unexpected)
    assert list(second.GEOID)==list(first.GEOID)
    assert list(second.DISPLAY_NAME)==list(first.DISPLAY_NAME)
    assert all(a.equals_exact(b,0) for a,b in zip(first.geometry,second.geometry))
    assert second.crs==original.crs


def test_changed_source_and_corrupt_file_rebuild_the_cache(source):
    calls=[]
    def build():
        calls.append(1)
        return frame()
    cache.load_or_build('34','3401',False,source,build)
    (source/'cb_us_county_500k/counties.shp').write_bytes(b'changed source with different bytes')
    cache.load_or_build('34','3401',False,source,build)
    (cache.CACHE_ROOT/'3401-0.json').write_text('{invalid',encoding='utf-8')
    cache.load_or_build('34','3401',False,source,build)
    assert len(calls)==3


def test_unwritable_cache_falls_back_to_actual_geometry(source, tmp_path, monkeypatch):
    blocked=tmp_path/'file-not-directory'
    blocked.write_text('keep')
    monkeypatch.setattr(cache,'CACHE_ROOT',blocked)
    assert len(cache.load_or_build('34','3401',False,source,frame))==2
    assert blocked.read_text()=='keep'


def test_simultaneous_geometry_and_result_requests_compute_once(source):
    calls=[]
    def build():
        calls.append(1)
        time.sleep(.04)
        return frame()
    with ThreadPoolExecutor(4) as pool:
        results=list(pool.map(lambda _:cache.load_or_build('34','3401',False,source,build),range(4)))
    assert calls==[1]
    assert all(len(result)==2 for result in results)


def test_current_and_historical_clips_are_separate_and_paths_are_validated(source):
    cache.load_or_build('34','3401',False,source,frame)
    cache.load_or_build('34','3401',True,source,frame)
    assert len(list(cache.CACHE_ROOT.glob('*.json')))==2
    with pytest.raises(ValueError):cache.load_or_build('34','../1',False,source,frame)
    with pytest.raises(ValueError):cache.load_or_build('34','1201',False,source,frame)
