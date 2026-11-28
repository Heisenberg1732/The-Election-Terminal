import json
from pathlib import Path

import pytest

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
EXPECTED_PROVINCE_NAMES = {
    "Alberta", "British Columbia", "Manitoba", "New Brunswick",
    "Newfoundland and Labrador", "Northwest Territories", "Nova Scotia",
    "Nunavut", "Ontario", "Prince Edward Island", "Quebec", "Saskatchewan",
    "Yukon",
}


def _load_provinces_geojson():
    path = STATIC_DATA_DIR / "canada_provinces.geojson"
    if not path.exists():
        pytest.skip("canada_provinces.geojson not built yet -- run `python -m ingestion.build_canada_boundaries`")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def test_provinces_geojson_has_exactly_13_real_provinces_and_territories():
    geojson = _load_provinces_geojson()
    assert len(geojson["features"]) == 13


def test_provinces_geojson_has_no_duplicate_ids():
    geojson = _load_provinces_geojson()
    ids = [f["id"] for f in geojson["features"]]
    assert len(ids) == len(set(ids))


def test_provinces_geojson_matches_the_real_13_names():
    geojson = _load_provinces_geojson()
    names = {f["properties"]["name"] for f in geojson["features"]}
    assert names == EXPECTED_PROVINCE_NAMES


def test_provinces_geojson_features_have_real_multipolygon_or_polygon_geometry():
    geojson = _load_provinces_geojson()
    for f in geojson["features"]:
        assert f["geometry"]["type"] in ("Polygon", "MultiPolygon")
        assert len(f["geometry"]["coordinates"]) > 0
