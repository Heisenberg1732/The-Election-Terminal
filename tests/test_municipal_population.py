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
    assert p["treemap_weight"] == 300000 and p["treemap_weight_basis"] == "population"
    assert p["population_year"] == 2025 and p["unit_type"] == "municipality"
    assert "registered_voters" not in p and not p["has_results"]
    missing = next(f["properties"] for f in features if f["properties"]["fips"] == MONTCLAIR)
    assert missing["treemap_weight"] is None


def test_house_portions_use_actual_district_votes_not_whole_town_population(client, db, monkeypatch):
    loader.load_rows(db, both(NEWARK, alpha=600, beta=400))
    monkeypatch.setattr(municipal_service, "population", lambda state: {"year": 2025, "units": {NEWARK: {"population": 300000}}})
    original = municipal_service.geometry("34")
    monkeypatch.setattr(municipal_service, "geometry", lambda fips, district=None: original)
    data = client.get("/api/state/34/municipalities.geojson?race_id=1&district=3401").json()
    p = next(f["properties"] for f in data["features"] if f["properties"]["fips"] == NEWARK)
    assert p["treemap_weight"] == 1000 and p["treemap_weight_basis"] == "votes_reported"
    assert p["population_estimate"] == 300000


def test_downloaded_population_has_no_fake_votes_and_matches_actual_boundary_ids():
    if not pop.OUT.exists():
        pytest.skip("optional real Census data has not been downloaded")
    data = json.loads(pop.OUT.read_text(encoding="utf-8"))
    for fips, state in data["states"].items():
        assert all("votes" not in row and "registered_voters" not in row for row in state["units"].values())
        assert len(state["units"]) + len(state["unmatchedGeometry"]) == state["geometryUnits"]
