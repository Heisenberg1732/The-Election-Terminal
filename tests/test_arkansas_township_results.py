"""Arkansas townships are stored only where they are exactly whole precincts; and Census numbered subdivisions keep a readable name."""
import geopandas as gpd
from shapely.geometry import box

from app.geo import load_boundaries as lb
from app.geo.municipal_boundaries import split_type
from ingestion import arkansas_township_results as township


def test_numbered_census_subdivisions_are_named_by_their_label():
    assert split_type("4", "Precinct 4") == ("precinct", "Precinct 4")
    assert split_type("3", "Township 3") == ("township", "Township 3")
    assert split_type("Blairsville", "Blairsville Precinct") == ("precinct", None)
    assert split_type("Little Rock", "Little Rock") == ("municipality", None)


def test_a_township_is_stored_only_when_whole_precincts_make_it_up(tmp_path, monkeypatch):
    # Township A (0-2) holds precincts p1 and p2 whole; township B (2-4) holds p3 whole and half of p4; township C (4-6) holds the other half of p4.
    towns = gpd.GeoDataFrame({"GEOID": ["A", "B", "C"], "ALAND": [1, 1, 1], "COUSUBFP": ["1", "2", "3"], "geometry": [box(0, 0, 2, 2), box(2, 0, 4, 2), box(4, 0, 6, 2)]}, crs=5070).to_crs(4326)
    precincts = gpd.GeoDataFrame({"fips": ["p1", "p2", "p3", "p4"], "geometry": [box(0, 0, 1, 2), box(1, 0, 2, 2), box(2, 0, 3, 2), box(3, 0, 5, 2)]}, crs=5070).to_crs(4326)
    precincts.to_file(tmp_path / "precincts.json", driver="GeoJSON")
    monkeypatch.setattr(lb, "load_county_subdivisions", lambda state: towns)
    monkeypatch.setattr(township, "PRECINCTS", tmp_path / "precincts.json")
    assert township.township_precincts() == {"A": ["p1", "p2"]}          # B is half of p3's neighbour p4, and C is half of p4: neither is a union of whole precincts
