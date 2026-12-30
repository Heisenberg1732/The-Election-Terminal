"""Counties are land only where a very big lake lies on them (owner, 2026-12-22), and only lakes of Lake Okeechobee's size or larger count (owner, 2026-12-23)."""
import json
from pathlib import Path

from shapely.geometry import Point, box, shape

from app.geo.land_only import without_water

ROOT = Path(__file__).resolve().parents[1]
LAKES = ROOT / "app" / "static" / "data" / "state_lakes.geojson"


def test_only_the_three_very_big_lakes_are_water():
    features = json.loads(LAKES.read_text(encoding="utf-8"))["features"]
    assert sorted((f["properties"]["state_fips"], f["properties"]["name"]) for f in features) == [
        ("12", "Lake Okeechobee"), ("22", "Lake Pontchartrain"), ("49", "Great Salt Lake")]
    assert all(f["properties"]["area_km2"] > 1500 and shape(f["geometry"]).is_valid for f in features)


def test_a_lake_inside_a_county_becomes_a_hole_in_it():
    florida = box(-81.6, 26.3, -80.2, 27.5)                      # a block of land around Lake Okeechobee
    land = without_water("12", florida)
    assert land.area < florida.area
    assert not land.contains(Point(-80.85, 26.95)) and land.contains(Point(-81.5, 27.4))


def test_pontchartrain_and_the_great_salt_lake_are_not_land():
    assert not without_water("22", box(-90.6, 29.9, -89.6, 30.5)).contains(Point(-90.1, 30.2))
    assert not without_water("49", box(-113, 40.5, -111.8, 41.8)).contains(Point(-112.4, 41.1))


def test_smaller_water_stays_county_land():
    champlain = box(-73.45, 44.4, -73.2, 44.7)                   # Lake Champlain, about 1,100 square kilometres: under the owner's size
    assert without_water("50", champlain) is champlain
    lake_george = box(-81.75, 29.2, -81.5, 29.4)                 # Lake George, Florida
    assert without_water("12", lake_george) is lake_george


def test_a_shape_away_from_water_is_returned_unchanged():
    inland = box(-100.5, 38.0, -100.0, 38.4)
    assert without_water("20", inland) is inland
    assert without_water("99", inland) is inland
