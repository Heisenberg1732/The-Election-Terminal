"""Stage 13 of CODEBASE_AUDIT.md (A28): the clip-sliver rule measures pieces in an equal-area projection, not square degrees. Reference runs on the real 119th-Congress
districts (needs the local boundary files); the numbers were taken from the A/B run of all 436 districts: only AR-3, MS-3 and ME-2 changed, each by dropping sub-1,000 m2 artefacts."""
import warnings

import geopandas as gpd
import pytest
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box

from app.geo import load_boundaries as lb

needs_boundaries = pytest.mark.skipif(not (lb.DATA_DIR.exists() and any(lb.DATA_DIR.rglob("*.shp"))), reason="needs the local Census boundary files")


def frame(boxes, crs="EPSG:4326"):
    return gpd.GeoDataFrame({"GEOID": [f"{i:05}" for i in range(len(boxes))]}, geometry=boxes, crs=crs)


def test_mixed_clips_keep_the_principal_polygon_and_its_holes():
    polygon = Polygon(box(0, 0, 10, 10).exterior.coords,
                      holes=[box(2, 2, 3, 3).exterior.coords])
    clipped = GeometryCollection([
        Point(11, 11), LineString([(10, 0), (11, 0)]),
        GeometryCollection([Point(12, 12), MultiPolygon([box(20, 0, 21, 1), polygon])]),
    ])
    result = lb._largest_polygon(clipped)
    assert result.equals_exact(polygon, 0)
    assert len(result.interiors) == 1


def test_border_only_clips_are_discarded_without_dropping_a_real_area():
    contacts = GeometryCollection([Point(1, 1), LineString([(1, 0), (1, 1)])])
    pieces = frame([box(0, 0, 1, 1), contacts], crs=None)
    pieces["geometry"] = pieces.geometry.apply(lb._largest_polygon)
    kept = lb._drop_clip_sliver_rows(pieces)
    assert list(kept["GEOID"]) == ["00000"]
    assert kept.geometry.iloc[0].equals(box(0, 0, 1, 1))


def test_measuring_does_not_use_geographic_area_and_raises_no_warning():
    # one real piece (0.5 x 0.5 degrees) and three noise slivers far below it
    pieces = [box(-100, 45, -99.5, 45.5), box(-99.5, 45, -99.4999, 45.0001), box(-99.4, 45, -99.3999, 45.0001), box(-99.3, 45, -99.2999, 45.0001)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")                                   # the old code raised "Geometry is in a geographic CRS" here
        kept = lb._drop_clip_sliver_rows(frame(pieces))
    assert list(kept["GEOID"]) == ["00000"]
    assert lb._piece_areas(frame(pieces)).iloc[0] > 1e9                    # square metres (about 2,400 km2), not 0.25 square degrees


def test_pieces_of_comparable_size_are_all_kept_and_the_geometry_is_not_modified():
    pieces = [box(0, 50, 0.5, 50.5), box(1, 50, 1.4, 50.5), box(2, 50, 2.3, 50.4)]
    original = frame(pieces)
    kept = lb._drop_clip_sliver_rows(original.copy())
    assert len(kept) == 3 and kept.geometry.equals(original.geometry) and str(kept.crs) == "EPSG:4326"


def test_a_frame_without_a_crs_is_measured_as_given():
    kept = lb._drop_clip_sliver_rows(frame([box(0, 0, 10, 10), box(20, 0, 20.0001, 0.0001)], crs=None))
    assert list(kept["GEOID"]) == ["00000"]


def _pieces(fips, district):
    districts = lb.load_districts(state_fips=fips)
    geom = districts[districts["GEOID"] == district].iloc[0]["geometry"]
    counties = (lb.load_county_subdivisions(fips) if fips in lb.TOWN_LEVEL_STATE_FIPS else lb.load_counties(state_fips=fips)).copy()
    counties["DISPLAY_NAME"] = lb._county_display_names(counties)
    clipped = gpd.clip(counties, geom)
    clipped = clipped[~clipped.geometry.is_empty].copy()
    clipped["geometry"] = clipped["geometry"].apply(lb._largest_polygon)
    return clipped


@needs_boundaries
@pytest.mark.parametrize("fips, district, expected_kept", [("05", "0503", 6), ("28", "2803", 23), ("23", "2302", 405), ("06", "0623", None), ("48", "4818", None)])
def test_reference_districts_keep_every_real_piece_and_drop_only_artefacts(fips, district, expected_kept):
    pieces = _pieces(fips, district)
    kept = lb._drop_clip_sliver_rows(pieces)
    if expected_kept is not None:
        assert len(kept) == expected_kept                                    # the three districts the A/B run changed
    dropped = pieces[~pieces["GEOID"].isin(kept["GEOID"])]
    square_km = lambda gdf: gdf.to_crs("EPSG:6933").geometry.area / 1e6      # noqa: E731
    if len(dropped):
        assert square_km(dropped).max() < 0.05                               # everything removed is under 50,000 m2 of overlap: clip noise
    assert square_km(kept).min() > 0.05 or len(kept) == 1                    # everything kept is a real overlap (smallest real piece seen: 0.386 km2)


@needs_boundaries
def test_islands_and_small_real_pieces_survive_in_connecticut_and_maine():
    for fips in ("09", "23"):
        for district in lb.load_districts(state_fips=fips)["GEOID"]:
            pieces = _pieces(fips, district)
            kept = lb._drop_clip_sliver_rows(pieces)
            dropped = pieces[~pieces["GEOID"].isin(kept["GEOID"])]
            if len(dropped):
                assert (dropped.to_crs("EPSG:6933").geometry.area / 1e6).max() < 0.05, (fips, district)       # CT-4's largest dropped piece is 0.0125 km2 (as before this change)
