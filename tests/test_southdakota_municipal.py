"""South Dakota's municipal map: precinct spellings, which names are townships, and the county check. No files or network."""
from types import SimpleNamespace

import geopandas as gpd
from shapely.geometry import box

from app.geo.municipal_boundaries import display_name, split_type
from app.services.municipal_service import display_names
from ingestion import southdakota_municipal as sm
from ingestion import southdakota_sources as ss
from ingestion.southdakota_precinct_results import differing_counties, known_as


def test_a_precinct_is_spelled_the_same_in_the_results_and_the_outlines():
    for results, outline in (("Precinct-0104", "1-4"), ("Precinct-VP01", "VP-01"), ("Sioux Falls 2-10", "2-10"), ("08", "8"), ("24-01", "24-1"), ("Precinct AW", "AW")):
        assert ss.precinct_key(results) == ss.precinct_key(outline)
    assert known_as('Nicole "Nikki" Gronli') == "Nikki Gronli"
    assert known_as("Marty Jackley") == "Marty Jackley"


def test_a_name_is_a_township_only_when_the_2020_district_of_that_name_has_its_outline():
    cousubs = gpd.GeoDataFrame([
        {"county": "Test", "LSAD": "44", "NAME": "Same", "GEOID": "1", "geometry": box(0, 0, 1, 1)},
        {"county": "Test", "LSAD": "44", "NAME": "Wide", "GEOID": "2", "geometry": box(2, 0, 3, 1)},
        {"county": "Test", "LSAD": "44", "NAME": "Unmapped", "GEOID": "3", "geometry": box(4, 0, 5, 1)},
    ], geometry="geometry", crs=4326)
    districts = {("Test", "same"): box(0, 0, 1, 1), ("Test", "wide"): box(2, 0, 4, 1)}
    geography = SimpleNamespace(cousubs=cousubs, places={}, named_districts=districts)
    report = {"towns": [], "blocked": {}}
    assert sm.towns(geography, "Test", ["Same Precinct", "Wide Precinct", "Unmapped"], report) == {"Same Precinct": "1"}


def test_a_county_that_does_not_add_up_is_named():
    mapping = {"A": SimpleNamespace(id=1), "B": SimpleNamespace(id=2)}
    precincts = {("One", "p1"): [1, 2], ("One", "p2"): [3, 4], ("Two", "p1"): [5, 6]}
    held = {("46001", 1): 4, ("46001", 2): 6, ("46003", 1): 5, ("46003", 2): 7}
    assert differing_counties(precincts, ["A", "B"], mapping, held, {"One": "46001", "Two": "46003"}) == ["Two"]


def test_a_city_named_city_keeps_the_word_when_served():
    rows = (("1", "Rapid City", "Rapid City city"), ("2", "Sturgis", "Sturgis city"), ("3", "Southwest Meade", "Southwest Meade UT"))
    features = [{"properties": {"fips": fips, "name": display_name(name, *split_type(name, full)), "kind": split_type(name, full)[0], "county_fips": "1", "county_name": "Test"}}
                for fips, name, full in rows]
    assert display_names(features) == {"1": "Rapid City", "2": "Sturgis", "3": "Southwest Meade Unorganized Territory"}
