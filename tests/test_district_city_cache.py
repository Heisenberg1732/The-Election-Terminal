from types import SimpleNamespace

from shapely.geometry import box

from app.geo import district_city_cache as cache


def test_selection_cache_reuses_geography_and_invalidates_all_selection_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    places = [SimpleNamespace(fips=str(i), name=f"City {i}", lat=.5, lon=.5,
                              population=100-i, is_capital=i == 6) for i in range(8)]
    calls = []

    def members(roster, geometry, state):
        calls.append((geometry, state))
        return [(p, p.lat, p.lon) for p in roster]

    monkeypatch.setattr(cache, "places_in_district", members)
    geometry = box(0, 0, 1, 1)
    first = cache.selected_places(places, geometry, "48", 5)
    assert len(first) == 6  # top five and the established capital exception
    assert first[-1]["is_capital"]
    assert cache.selected_places(places, geometry, "48", 5) == first
    assert len(calls) == 1
    assert len(cache.selected_places(places, geometry, "48", 10)) == 8
    cache.selected_places(places, box(0, 0, 2, 2), "48", 5)
    places[0].population = 0
    changed = cache.selected_places(places, geometry, "48", 5)
    assert changed[0]["fips"] == "1"
    places[1].name = "Corrected name"
    assert cache.selected_places(places, geometry, "48", 5)[0]["name"] == "Corrected name"
    assert len(calls) == 5


def test_corrupt_cache_is_rebuilt(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cache, "places_in_district", lambda *args: [])
    cache.selected_places([], box(0, 0, 1, 1), "48", 5)
    next(tmp_path.glob("*.json")).write_text("incomplete", encoding="utf-8")
    assert cache.selected_places([], box(0, 0, 1, 1), "48", 5) == []


def test_response_cache_skips_cold_geometry_but_invalidates_sources_and_vintage(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    stamp = ["original sources"]
    monkeypatch.setattr(cache, "_source_stamp", lambda state: stamp[0])
    calls = []

    def build():
        calls.append(True)
        return cache.selected_places([], box(0, 0, 1, 1), "48", 5)

    assert cache.district_response([], "48", "4809", 5, False, build) == []
    assert cache.district_response([], "48", "4809", 5, False, build) == []
    assert len(calls) == 1
    stamp[0] = "corrected boundaries"
    cache.district_response([], "48", "4809", 5, False, build)
    cache.district_response([], "48", "4809", 5, True, build)
    assert len(calls) == 3


def test_place_geometry_read_filters_state_before_decoding(monkeypatch):
    import geopandas as gpd
    from app.geo import load_boundaries, load_places

    monkeypatch.setattr(load_places, "_FOOTPRINTS_BY_STATE", {})
    monkeypatch.setattr(load_boundaries, "_download_and_cache", lambda kind: "places.zip")
    calls = []

    def read(path, **kwargs):
        calls.append((path, kwargs))
        return gpd.GeoDataFrame({"STATEFP": ["48"], "GEOID": ["4800001"]},
                                geometry=[box(0, 0, 1, 1)], crs="EPSG:4326")

    monkeypatch.setattr(gpd, "read_file", read)
    assert "4800001" in load_places.place_footprints("48")
    load_places.place_footprints("48")
    assert len(calls) == 1
    assert calls[0][1]["where"] == "STATEFP = '48'"
