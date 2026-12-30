"""Municipal population sizing is sourced, separate from votes/registration."""

from copy import deepcopy
import json

import pytest

from ingestion import load_municipal_population as pop
from app.services import municipal_service
from tests import test_municipal_results as municipal_fixtures
from ingestion import load_municipal_results as loader

NEWARK, MONTCLAIR = municipal_fixtures.NEWARK, municipal_fixtures.MONTCLAIR
client = municipal_fixtures.client
db = municipal_fixtures.db
fixture_boundaries = municipal_fixtures.fixture_boundaries
both = municipal_fixtures.both


HEADER = "SUMLEV,STATE,COUNTY,COUSUB,PLACE,NAME,POPESTIMATE2025\n"


def test_only_county_subdivision_rows_are_used_without_adding_place_subtotals():
    rows = pop.parse_population(HEADER + "061,34,013,51000,00000,Newark city,300000\n162,34,000,00000,51000,Newark city,300000\n", "34")
    assert list(rows) == [NEWARK] and rows[NEWARK]["population"] == 300000
    assert rows[NEWARK]["year"] == 2025


@pytest.mark.parametrize("value", ["-1", "nan", "1.5"])
def test_invalid_population_counts_are_rejected(value):
    with pytest.raises(ValueError):
        pop.parse_population(HEADER + f"061,34,013,51000,00000,Newark city,{value}\n", "34")


def test_duplicates_and_wrong_state_are_rejected():
    row = "061,34,013,51000,00000,Newark city,300000\n"
    with pytest.raises(ValueError):
        pop.parse_population(HEADER + row + row, "34")
    with pytest.raises(ValueError):
        pop.parse_population(HEADER + row, "26")


def test_census_fallback_keeps_its_actual_year_and_rejects_truncated_response():
    source = {"features": [{"attributes": {"GEOID": "1700390576", "NAME": "Cache precinct", "POP100": 870}}]}
    row = pop.census_counts(source, "17")["1700390576"]
    assert row["year"] == 2020 and row["kind"] == "census_count" and row["population"] == 870
    with pytest.raises(ValueError):
        pop.census_counts({**source, "exceededTransferLimit": True}, "17")


def test_place_part_for_borough_is_an_exact_identity_not_a_county_allocation():
    features = [{"properties": {"fips": "3600508510", "county_fips": "36005", "name": "Bronx Borough", "kind": "borough"}}]
    text = HEADER + "157,36,005,00000,51000,New York city (pt.),1400000\n"
    assert pop.place_parts(text, "36", features)["3600508510"]["population"] == 1400000
    second = deepcopy(features[0])
    second["properties"]["fips"] = "3600599999"
    assert pop.place_parts(text, "36", features + [second]) == {}


def test_map_uses_municipal_population_without_labelling_it_registration(client, monkeypatch):
    monkeypatch.setattr(municipal_service, "population", lambda state: {"year": 2025, "sourceUrl": "https://www2.census.gov/", "units": {NEWARK: {"population": 300000, "year": 2025}}})
    features = client.get("/api/state/34/municipalities.geojson").json()["features"]
    p = next(f["properties"] for f in features if f["properties"]["fips"] == NEWARK)
    assert p["population_estimate"] == 300000 and p["population_describes_shape"]
    assert p["population_year"] == 2025 and p["unit_type"] == "municipality"
    assert "registered_voters" not in p and not p["has_results"]
    missing = next(f["properties"] for f in features if f["properties"]["fips"] == MONTCLAIR)
    assert missing["population_estimate"] is None


def test_house_portions_do_not_claim_the_whole_town_population(client, db, monkeypatch):
    loader.load_rows(db, both(NEWARK, alpha=600, beta=400))
    monkeypatch.setattr(municipal_service, "population", lambda state: {"year": 2025, "units": {NEWARK: {"population": 300000}}})
    original = municipal_service.geometry("34")
    monkeypatch.setattr(municipal_service, "geometry", lambda fips, district=None: original)
    data = client.get("/api/state/34/municipalities.geojson?race_id=1&district=3401").json()
    p = next(f["properties"] for f in data["features"] if f["properties"]["fips"] == NEWARK)
    assert p["population_estimate"] == 300000 and not p["population_describes_shape"]


def test_downloaded_population_has_no_fake_votes_and_matches_actual_boundary_ids():
    if not pop.OUT.exists():
        pytest.skip("optional real Census data has not been downloaded")
    data = json.loads(pop.OUT.read_text(encoding="utf-8"))
    for fips, state in data["states"].items():
        assert all("votes" not in row and "registered_voters" not in row for row in state["units"].values())
        assert len(state["units"]) + len(state["unmatchedGeometry"]) == state["geometryUnits"]


def _square(geoid, west, south, east, north):
    ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
    return {"type": "Feature", "properties": {"fips": geoid}, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def test_a_kansas_city_cut_out_of_its_township_is_not_counted_twice():
    city, township = _square("2000111111", 0, 0, 1, 1), _square("2000122222", 1, 0, 3, 1)
    blocks = [("001", "22222", "11111", 500, 0.5, 0.5),      # in the city: the city's, never the township's as well
              ("001", "22222", "99999", 40, 1.5, 0.5),       # a place with no precincts of its own stays in its township
              ("001", "33333", "99999", 3, 2.5, 0.5)]        # a township reorganised since 2020 is placed where it stands
    units, by_position = pop.place_blocks(blocks, [city, township])
    assert [p[2] for p in units["2000111111"]] == [500] and [p[2] for p in units["2000122222"]] == [40, 3]
    assert by_position == 3
    with pytest.raises(ValueError):
        pop.place_blocks([("001", "33333", "99999", 3, 9, 9)], [city, township])


def test_only_lived_in_block_rows_are_read_from_the_census_geography_file():
    def line(level, residents):
        fields = [""] * 97
        fields[2], fields[14], fields[17], fields[29] = level, "001", "22222", "11111"
        fields[90], fields[92], fields[93] = str(residents), "+38.5", "-95.5"
        return "|".join(fields)

    assert pop.kansas_blocks("\n".join([line("750", 12), line("750", 0), line("140", 900)])) == [("001", "22222", "11111", 12, -95.5, 38.5)]


def test_a_cut_district_piece_counts_only_the_blocks_inside_it(tmp_path, monkeypatch):
    geometry = tmp_path / "20.json"
    geometry.write_text(json.dumps({"features": [_square("2000122222", 0, 0, 2, 1), _square("2000133333", 2, 0, 4, 1)]}), encoding="utf-8")
    (tmp_path / "municipal_blocks").mkdir()
    units = {"2000122222": [[0.5, 0.5, 70], [1.5, 0.5, 30]], "2000133333": [[2.5, 0.5, 8], [3.5, 0.5, 2]]}
    (tmp_path / "municipal_blocks" / "20.json").write_text(json.dumps({"year": 2020, "units": units}), encoding="utf-8")
    monkeypatch.setattr(municipal_service, "POPULATION_PATH", tmp_path / "municipal_population.json")
    monkeypatch.setattr(municipal_service, "state_path", lambda fips: geometry)
    counts = municipal_service.piece_populations("20", [_square("2000122222", 0, 0, 1, 1), _square("2000133333", 2, 0, 4, 1)])
    assert counts["2000122222"] == {"population": 70, "year": 2020, "kind": "census_count"}
    assert counts["2000133333"]["population"] == 10
    assert municipal_service.piece_populations("34", []) is None       # no blocks held: the town figure stays, unclaimed by its pieces


def test_a_district_piece_is_always_drawable_land():
    """The 3D map draws polygons only: a mixed clip result (stray lines on the district line) left areas off it."""
    from shapely.geometry import GeometryCollection, LineString, MultiPolygon, box

    from app.geo.municipal_boundaries import _real_parts

    town, township, speck = box(0, 0, 1, 1), box(2, 0, 3, 1), box(5, 5, 5.0001, 5.0001)
    stray = LineString([(0, 0), (0, 5)])
    whole = _real_parts(GeometryCollection([MultiPolygon([town, township]), stray]), MultiPolygon([town, township]))
    assert whole.geom_type == "MultiPolygon" and whole.area == 2                  # a city's detached town and township stay
    cut = _real_parts(GeometryCollection([box(0, 0, 0.5, 1), speck, stray]), town)
    assert cut.geom_type == "Polygon" and cut.area == 0.5                         # the hairline along the district line does not
    assert _real_parts(stray, town) is None
