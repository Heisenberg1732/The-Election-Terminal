"""A district's county map keeps its islands: a county lying inside the district as enacted is drawn whole (the Florida Keys were missing from FL-28)."""
import geopandas as gpd
import pytest
from shapely.geometry import MultiPolygon, box

from app.geo import load_boundaries as lb

ISLANDS = MultiPolygon([box(0, 0, 10, 10), box(20, 0, 21, 1), box(30, 0, 31, 1)])          # a mainland and two islands
SPLIT = box(40, 0, 50, 10)


def frame(*geometries, names):
    return gpd.GeoDataFrame({"GEOID": names}, geometry=list(geometries), crs="EPSG:4326")


def test_a_county_inside_the_district_is_drawn_whole_and_a_split_one_is_left_alone(monkeypatch):
    monkeypatch.setattr(lb, "_enacted_district", lambda *a: box(-1, -1, 45, 11))             # all of the first county, half of the second
    counties = frame(ISLANDS, SPLIT, names=["99001", "99003"])
    clipped = frame(box(0, 0, 10, 9), box(40, 0, 45, 10), names=["99001", "99003"])          # what the trimmed clip left
    result = lb._restore_islands(clipped, counties, "99", "9901", False)
    assert result.geometry.iloc[0].equals(ISLANDS)
    assert result.geometry.iloc[1].equals(box(40, 0, 45, 10))


@pytest.mark.skipif(not (lb.DATA_DIR / "cd_override_12").exists() or not (lb.DATA_DIR / "cb_us_county_500k").exists(), reason="boundary files not downloaded")
def test_the_florida_keys_are_in_the_28th_district():
    counties = lb.load_counties(state_fips="12")
    clipped = counties[counties["GEOID"].isin(["12087", "12086", "12021"])].copy()
    clipped["geometry"] = clipped["geometry"].apply(lb._largest_polygon)                     # one piece per county, as the clip leaves it
    result = lb._restore_islands(clipped, counties, "12", "1228", False).set_index("GEOID")
    assert "12021" not in result.index                                                       # the Collier strip is not part of the district
    monroe = result.geometry["12087"]
    assert monroe.equals(counties.set_index("GEOID").geometry["12087"]) and len(monroe.geoms) > 50
    assert monroe.bounds[0] < -82.0                                                          # out past Key West
    assert len(result.geometry["12086"].geoms) > 1                                           # Miami-Dade's own keys
