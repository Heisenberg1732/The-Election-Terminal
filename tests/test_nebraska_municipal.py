"""Nebraska's municipal map: which precinct is which city, the shapes, and the double-listed candidate. No files or network."""
import collections
from types import SimpleNamespace

import geopandas as gpd
from shapely.geometry import box, mapping
from shapely.ops import unary_union

from app.geo.nebraska_municipal_boundaries import reporting_units
from ingestion import nebraska_municipal as nm
from ingestion.nebraska_precinct_results import counted_record

PLACES = {("Test", "centralcity"): {"name": "Central City", "geoid": "1"}, ("Test", "york"): {"name": "York", "geoid": "2"}}


def test_a_precinct_is_a_city_only_when_its_name_is_nothing_but_the_city():
    geography = SimpleNamespace(places=PLACES)
    assert nm.named_city(geography, "Test", "Central City Ward 1") == (PLACES[("Test", "centralcity")], True)
    assert nm.named_city(geography, "Test", "York 2") == (PLACES[("Test", "york")], True)
    assert nm.named_city(geography, "Test", "York") == (PLACES[("Test", "york")], False)       # could be the township: the outline decides
    for combined in ("York & Rural", "Village of York & Rural", "York/Baker Twps", "Rural York 11"):
        assert nm.named_city(geography, "Test", combined) == (None, False)


def test_a_person_listed_twice_takes_the_record_the_county_results_are_on():
    empty = SimpleNamespace(id=1, name="Becky Kelly Stille", withdrawn=False)
    held = SimpleNamespace(id=2, name="Becky Stille", withdrawn=False)
    other = SimpleNamespace(id=3, name="Adrian Smith", withdrawn=False)
    race = SimpleNamespace(candidates=[empty, held, other])
    totals = collections.Counter({2: 10, 3: 20})
    assert counted_record(race, empty, totals) is held
    assert counted_record(race, other, totals) is other


def _frame(rows):
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)


def test_cities_are_cut_out_and_the_strip_a_city_leaves_goes_to_the_grey_area():
    base = {"STATEFP": "31", "COUNTYFP": "001", "ALAND": 1}
    subdivisions = _frame([
        dict(base, COUSUBFP="10000", GEOID="3100110000", NAME="Big", NAMELSAD="Big city", geometry=box(0, 0, 0.4, 1)),
        dict(base, COUSUBFP="20000", GEOID="3100120000", NAME="North", NAMELSAD="North township", geometry=box(0.4, 0, 1, 1)),
    ])
    places = _frame([
        {"STATEFP": "31", "LSAD": "25", "PLACEFP": "10000", "NAME": "Big", "NAMELSAD": "Big city", "geometry": box(0, 0, 0.4, 1)},
        {"STATEFP": "31", "LSAD": "47", "PLACEFP": "30000", "NAME": "Small", "NAMELSAD": "Small village", "geometry": box(0.7, 0.2, 0.8, 0.3)},
    ])
    geography = {"separate_city_geoids": ["3100110000", "3100130000"], "outlines": {"3100110000": mapping(box(0, 0, 0.35, 1))}}
    result = reporting_units(subdivisions, places, geography)
    shapes = dict(zip(result["GEOID"], result.geometry))
    assert set(shapes) == {"3100110000", "3100120000", "3100130000"}
    assert abs(shapes["3100110000"].area - 0.35) < 1e-6                       # drawn along its precincts, not its limits
    assert abs(shapes["3100130000"].area - 0.01) < 1e-6                       # the village, on its limits
    assert abs(shapes["3100120000"].area - (0.65 - 0.01)) < 1e-6              # the township, less the village, plus the strip the city left
    assert abs(unary_union(list(shapes.values())).area - 1) < 1e-6
