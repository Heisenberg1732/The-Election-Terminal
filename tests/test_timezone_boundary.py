from shapely.ops import unary_union
from shapely.geometry import Point, Polygon

from app.geo.timezone_boundary import _gap_spanning_line, canonical_zone_for_county


def test_regional_alias_matches_its_canonical_parent_zone():
    # Real, live-verified case: Jefferson County KY (Louisville) resolves
    # via timezonefinder to this specific regional alias, which shares
    # America/New_York's exact offset/DST rules.
    assert canonical_zone_for_county(
        "America/Kentucky/Louisville", ["America/New_York", "America/Chicago"]
    ) == "America/New_York"


def test_boise_alias_matches_denver():
    # Real, live-verified case: Idaho's Mountain-time counties resolve to
    # this alias.
    assert canonical_zone_for_county(
        "America/Boise", ["America/Denver", "America/Los_Angeles"]
    ) == "America/Denver"


def test_exact_match_when_already_canonical():
    assert canonical_zone_for_county(
        "America/Chicago", ["America/New_York", "America/Chicago"]
    ) == "America/Chicago"


def test_no_match_returns_none_rather_than_guessing():
    assert canonical_zone_for_county(
        "Asia/Tokyo", ["America/New_York", "America/Chicago"]
    ) is None


def test_gap_spanning_line_separates_the_regions_through_the_real_midpoint():
    # Unambiguous nearest points (each region IS a single point here, so
    # nearest_points has exactly one valid answer) at (0, 0.5) and (3, 0.5)
    # -- real midpoint (1.5, 0.5), connecting direction purely along x, so the
    # separating line is perpendicular to it: vertical, through x = 1.5.
    region_a = Point(0, 0.5)
    region_b = Point(3, 0.5)
    line = _gap_spanning_line(region_a, region_b)
    assert line is not None
    (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
    assert round(x0, 5) == round(x1, 5) == 1.5
    # Extended half-length each way from the real (1.5, 0.5) midpoint.
    assert {round(y0, 5), round(y1, 5)} == {0.5 - 2.5, 0.5 + 2.5}


def test_alaska_aleutian_zone_is_cut_along_the_statutory_meridian():
    from shapely.geometry import box

    from app.geo.timezone_boundary import _alaska_statutory_regions

    mainland = box(-160, 58, -150, 62)
    aleutians_west = box(-175, 51, -165, 53)               # straddles 169 deg 30' W (like Unalaska vs Adak)
    pribilofs = box(-170.5, 56.4, -169.0, 57.0)            # in the same county, but keeps Alaska time
    regions = _alaska_statutory_regions({"America/Anchorage": [mainland], "America/Adak": [unary_union([aleutians_west, pribilofs])]})
    adak, anchorage = unary_union(regions["America/Adak"]), unary_union(regions["America/Anchorage"])
    assert adak.bounds[2] <= -169.5 + 1e-9 and adak.bounds[1] >= 51 and adak.bounds[3] <= 53
    assert anchorage.contains(Point(-167, 52)) and anchorage.contains(Point(-169.8, 56.7)) and adak.contains(Point(-172, 52))


def test_gap_spanning_line_returns_none_for_touching_regions():
    region_a = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    region_b = Polygon([(1, 0), (2, 0), (2, 1), (1, 1)])
    assert _gap_spanning_line(region_a, region_b) is None
