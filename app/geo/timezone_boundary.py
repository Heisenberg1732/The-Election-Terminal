"""Computes the real geographic line where a split-timezone state's two (or
more) timezone regions meet, and a label point + friendly name for each
region — for drawing that boundary and labeling each side on the map, not
just tagging counties with it.

Built from County.timezone (see compute_county_timezones.py — each
county's own geometrically-determined IANA zone, e.g.
"America/Kentucky/Louisville"), bucketed into whichever of the state's
STATE_TIMEZONES entries it's actually equivalent to (same UTC offset,
both standard and daylight time — an IANA regional alias like
"America/Kentucky/Louisville" or "America/Boise" shares its parent zone's
exact rules by definition, so comparing offsets rather than zone name
strings is what correctly groups them), then dissolved into one polygon
per region with Shapely's real boundary/intersection geometry giving the
exact shared line — never hand-drawn or approximated.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo

import geopandas as gpd
from shapely import from_geojson
from shapely.geometry import LineString, shape
from shapely.ops import nearest_points, unary_union

from app.geo.state_timezones import STATE_TIMEZONES
from app.models.election import County, District, District2024, State

# Two reference instants (winter + summer) so a candidate zone only counts
# as equivalent to a county's zone if BOTH standard-time and daylight-time
# offsets match — guards against a coincidental single-instant match for
# zones with different DST rules (not a real concern among the specific
# zones STATE_TIMEZONES lists today, but cheap insurance against a future
# state whose split includes a non-DST-observing zone like Arizona's).
_REFERENCE_INSTANTS = [
    datetime(2026, 1, 15, 12, 0, tzinfo=dt_timezone.utc),
    datetime(2026, 7, 15, 12, 0, tzinfo=dt_timezone.utc),
]

# Short, human-readable name for a canonical STATE_TIMEZONES entry, for the
# on-map region label (see timezone_region_labels) — every distinct zone
# string that actually appears in STATE_TIMEZONES today. A zone not listed
# here (only possible if STATE_TIMEZONES gains a new one later) falls back
# to its raw IANA id in friendly_zone_name rather than being silently
# dropped.
_FRIENDLY_ZONE_NAME = {
    "America/New_York": "Eastern Time",
    "America/Chicago": "Central Time",
    "America/Denver": "Mountain Time",
    "America/Boise": "Mountain Time",
    "America/Los_Angeles": "Pacific Time",
    "America/Anchorage": "Alaska Time",
    "America/Adak": "Hawaii-Aleutian Time",
    "Pacific/Honolulu": "Hawaii-Aleutian Time",
}


def friendly_zone_name(canonical_zone: str) -> str:
    return _FRIENDLY_ZONE_NAME.get(canonical_zone, canonical_zone)


def _offsets(tz_name: str) -> tuple:
    zi = ZoneInfo(tz_name)
    return tuple(instant.astimezone(zi).utcoffset() for instant in _REFERENCE_INSTANTS)


def canonical_zone_for_county(county_tz: str, candidate_zones: list[str]) -> str | None:
    """Which of this state's known STATE_TIMEZONES entries county_tz is
    really equivalent to, or None if it matches none of them (shouldn't
    happen for a correctly-computed county, but never guessed)."""
    county_offsets = _offsets(county_tz)
    for candidate in candidate_zones:
        if _offsets(candidate) == county_offsets:
            return candidate
    return None


# Keyed by state_fips -- a real, geometry-derived computation (dissolving
# every county in a state), same rationale as load_boundaries.py's
# _CLIPPED_COUNTIES_CACHE: state timezone geography doesn't change
# mid-process, so this is safe to compute once per server lifetime rather
# than on every request. Shared by timezone_boundary_lines and
# timezone_region_labels so a state's counties are only dissolved once.
_DISSOLVED_ZONES_CACHE: dict[str, dict] = {}


# Alaska's Hawaii-Aleutian zone is set by statute, not by county: the Aleutian Islands west of 169 deg 30' W. Aleutians West Census Area straddles that meridian (Unalaska and
# Dutch Harbor keep Alaska time) and also holds the Pribilofs, which keep Alaska time too, so bucketing whole counties puts the zone line and the zone's shape in the wrong place.
# For Alaska the region is cut from the county's real geometry along the statutory meridian, and the line is drawn on that meridian.
_AK_STATUTORY_MERIDIAN = -169.5
_AK_ALEUTIAN_MAX_LAT = 55.0                    # the chain is south of this; the Pribilofs (~56.5 N) are not Aleutian Islands
_AK_LINE_LAT_SPAN = (51.3, 54.3)               # the drawn line: centred on the chain where it crosses the meridian (~52.8 N), long enough to read at statewide zoom
_AK_ZONES = ("America/Adak", "America/Anchorage")


def _alaska_statutory_regions(by_zone: dict[str, list]):
    """{zone: geometries} with the Aleutian county's geometry cut along the statutory meridian: the part of the chain west of it (including the pieces across the antimeridian) joins
    America/Adak, everything else stays America/Anchorage. None when this isn't the Alaska pair."""
    from shapely.geometry import box

    if set(by_zone) != set(_AK_ZONES):
        return None
    west = unary_union([box(-180.0, 40.0, _AK_STATUTORY_MERIDIAN, _AK_ALEUTIAN_MAX_LAT), box(0.0, 40.0, 180.0, _AK_ALEUTIAN_MAX_LAT)])
    adak_pieces, anchorage_pieces = [], list(by_zone["America/Anchorage"])
    for geom in by_zone["America/Adak"]:
        adak_pieces.append(geom.intersection(west))
        anchorage_pieces.append(geom.difference(west))
    return {"America/Adak": adak_pieces, "America/Anchorage": anchorage_pieces}


def _dissolved_zones(db, state_fips: str) -> dict:
    """{canonical_zone: dissolved shapely geometry} for this state's
    timezone regions — empty dict for a single-timezone state, or a split
    state whose counties haven't had compute_county_timezones.py run yet.
    """
    if state_fips in _DISSOLVED_ZONES_CACHE:
        return _DISSOLVED_ZONES_CACHE[state_fips]

    state = db.get(State, state_fips)
    candidate_zones = STATE_TIMEZONES.get(state.abbr, []) if state else []
    if len(candidate_zones) < 2:
        _DISSOLVED_ZONES_CACHE[state_fips] = {}
        return {}

    counties = (
        db.query(County)
        .filter(County.state_fips == state_fips, County.timezone.isnot(None), County.geometry_geojson.isnot(None))
        .all()
    )

    by_zone: dict[str, list] = {}
    for c in counties:
        canonical = canonical_zone_for_county(c.timezone, candidate_zones)
        if canonical is None:
            continue  # couldn't confidently bucket this county -- excluded, never guessed
        geom = shape(json.loads(c.geometry_geojson)["features"][0]["geometry"])
        by_zone.setdefault(canonical, []).append(geom)

    if state.abbr == "AK":
        by_zone = _alaska_statutory_regions(by_zone) or by_zone

    dissolved = {zone: unary_union(geoms) for zone, geoms in by_zone.items()} if len(by_zone) >= 2 else {}
    _DISSOLVED_ZONES_CACHE[state_fips] = dissolved
    return dissolved


def timezone_boundary_lines(db, state_fips: str) -> list[dict]:
    """Every boundary line between this state's timezone regions, as a list
    of {"zones": [zone_a, zone_b], "geometry": shapely geometry} dicts.
    Empty list for a single-timezone state, or if this state's counties
    haven't had compute_county_timezones.py run for them yet.

    Two regions that share a real land border get that exact border (never
    a guessed/approximate line). Two regions that DON'T share a border at
    all -- e.g. Alaska's mainland (America/Anchorage) and the Aleutian/
    Pribilof islands (America/Adak), separated by a real strait of open
    water rather than touching land -- get a real "gap-spanning" line
    instead (see _gap_spanning_line): anchored at the true nearest points
    between the two actual regions (real geometry, confirmed against the
    full authoritative tzdata zone polygons too, not just this app's county
    dissolve), extended along that same real direction so it reads clearly
    on the map instead of vanishing as a near-invisible few-pixel segment.
    """
    dissolved = _dissolved_zones(db, state_fips)
    if len(dissolved) < 2:
        return []

    lines = []
    zones = sorted(dissolved.keys())
    if tuple(zones) == tuple(sorted(_AK_ZONES)):
        lon = _AK_STATUTORY_MERIDIAN
        return [{"zones": list(zones), "geometry": LineString([(lon, _AK_LINE_LAT_SPAN[0]), (lon, _AK_LINE_LAT_SPAN[1])])}]
    for i in range(len(zones)):
        for j in range(i + 1, len(zones)):
            zone_a, zone_b = zones[i], zones[j]
            shared = dissolved[zone_a].boundary.intersection(dissolved[zone_b].boundary)
            # Two regions can share a single point (three-way county corner)
            # without sharing a real border -- only line-type geometry is a
            # boundary worth drawing.
            line_geom = _extract_lines(shared)
            if line_geom is None or line_geom.is_empty:
                line_geom = _gap_spanning_line(dissolved[zone_a], dissolved[zone_b])
            if line_geom is not None and not line_geom.is_empty:
                lines.append({"zones": [zone_a, zone_b], "geometry": line_geom})
    return lines


# How far (in degrees, each direction from the real midpoint) to extend a
# gap-spanning line beyond the two regions' actual nearest points -- long
# enough to read clearly at a whole-state zoom (Alaska's own extent spans
# ~40 degrees of longitude) without the line wandering so far it starts
# implying a boundary location that isn't real. The line's ANCHOR and
# DIRECTION are always real (the true closest-approach points between the
# two actual region polygons); only its length beyond that is a rendering
# choice.
_GAP_LINE_HALF_LENGTH_DEGREES = 2.5


def _gap_spanning_line(region_a, region_b):
    """A line spanning the real water gap between two timezone regions that
    don't share a land border -- centered on the true midpoint between
    their nearest actual points (shapely's nearest_points, real geometry,
    not a guess), running along that same real connecting direction,
    extended _GAP_LINE_HALF_LENGTH_DEGREES each way for visibility. None if
    the two regions actually touch (nearest_points distance is 0 -- that
    case is already handled by the shared-boundary path above)."""
    point_a, point_b = nearest_points(region_a, region_b)
    dx, dy = point_b.x - point_a.x, point_b.y - point_a.y
    length = math.hypot(dx, dy)
    if length == 0:
        return None
    # The boundary SEPARATES the two regions, so it runs perpendicular to the direction that connects them (a line along the connecting direction would run from one region
    # towards the other and divide nothing).
    ux, uy = -dy / length, dx / length
    mid_x, mid_y = (point_a.x + point_b.x) / 2, (point_a.y + point_b.y) / 2
    half = _GAP_LINE_HALF_LENGTH_DEGREES
    return LineString(
        [(mid_x - ux * half, mid_y - uy * half), (mid_x + ux * half, mid_y + uy * half)]
    )


def _extract_lines(geom):
    """Keeps only the LineString/MultiLineString parts of a geometry that
    might be a GeometryCollection mixing points and lines (see the
    single-point-touch case above) -- returns None if nothing line-shaped
    is present."""
    if geom.is_empty:
        return None
    if geom.geom_type in ("LineString", "MultiLineString"):
        return geom
    if geom.geom_type == "GeometryCollection":
        lines = [g for g in geom.geoms if g.geom_type in ("LineString", "MultiLineString")]
        if not lines:
            return None
        return unary_union(lines)
    return None


def timezone_region_labels(db, state_fips: str) -> list[dict]:
    """One label per timezone region in this state: {"zone": canonical IANA
    id, "label": friendly name (e.g. "Eastern Time"), "point": [lon, lat],
    "geometry": that region's own dissolved GeoJSON geometry} — the point a
    real point INSIDE that region's own dissolved polygon (Shapely's
    representative_point(), which — unlike centroid — is guaranteed to
    actually fall inside a concave or multi-part shape, so the label never
    lands outside the state or in a neighboring region).

    The geometry is included so the frontend can anchor each region's label
    above THAT region's own real extent (via its own projected bounding-box
    top) rather than the whole state's — the two coincide for a compact
    split state like Kentucky, but matter a great deal for a state like
    Alaska, where the Hawaii-Aleutian region is a distant sliver (the
    Aleutian/Pribilof islands) with a totally different real position than
    the Alaska-Time mainland, and the two regions don't even share a land
    border to draw a boundary line between (see timezone_boundary_lines'
    own no-line-for-AK behavior) — a single state-wide anchor point would
    leave that label floating with no real geographic tie to what it names.

    Empty for a single-timezone state.
    """
    dissolved = _dissolved_zones(db, state_fips)
    if len(dissolved) < 2:
        return []

    labels = []
    for zone, geom in dissolved.items():
        point = geom.representative_point()
        geometry = json.loads(gpd.GeoSeries([geom], crs=4326).to_json())["features"][0]["geometry"]
        labels.append(
            {"zone": zone, "label": friendly_zone_name(zone), "point": [point.x, point.y], "geometry": geometry}
        )
    return labels


def timezone_boundary_geojson(db, state_fips: str) -> dict:
    """timezone_boundary_lines + timezone_region_labels, as one ready-to-
    serve payload: a boundary-line FeatureCollection plus a parallel list
    of region label points (points aren't naturally part of a line
    FeatureCollection's own geometry type, so they're kept as a sibling
    key rather than mixed into "features").
    """
    lines = timezone_boundary_lines(db, state_fips)
    features = [
        {
            "type": "Feature",
            "geometry": json.loads(gpd.GeoSeries([line["geometry"]], crs=4326).to_json())["features"][0]["geometry"],
            "properties": {"zones": line["zones"]},
        }
        for line in lines
    ]
    return {
        "type": "FeatureCollection",
        "features": features,
        "region_labels": timezone_region_labels(db, state_fips),
    }


# A county whose real overlap with a district is just simplification noise
# (the two boundaries roughly follow the same real line but were simplified
# independently -- see load_boundaries._drop_clip_sliver_rows's identical
# problem/reasoning) must not count as "this timezone genuinely reaches into
# this district". 0.5% of the county's own area comfortably clears that
# noise floor while still catching a real, if small, sliver of an actual
# split district.
_MIN_REAL_OVERLAP_FRACTION = 0.005

# Keyed by (state_fips, district_fips, use_2024_boundaries) -- same
# process-lifetime caching reasoning as _DISSOLVED_ZONES_CACHE: a
# district's real geometric overlap with each of its state's counties
# doesn't change mid-process, and state_districts_geojson calls this once
# per district on every district-list load (e.g. 52 times for California),
# each a real per-county geometry pass over the whole state.
_DISTRICT_ZONES_CACHE: dict[tuple[str, str, bool], set[str]] = {}


def district_timezone_zones(
    db, state_fips: str, district_fips: str, use_2024_boundaries: bool = False
) -> set[str]:
    """The set of canonical STATE_TIMEZONES zones genuinely present within
    one House district's own real boundary (by real geometric overlap with
    each of the state's counties, using each county's own real
    County.timezone) -- a district entirely within one zone returns a
    single-element set; a district the real timezone line actually runs
    through returns 2+. Empty for a single-timezone state, an unknown
    district, or before compute_county_timezones.py has run for this state.

    use_2024_boundaries matches state_districts_geojson's own flag -- the
    House (Special) map's pre-redistricting district shape for the ~10
    MID_DECADE_REDISTRICTED_STATES, same District2024 source
    timezone_boundary_lines' caller already reads district geometry from
    elsewhere in this app.
    """
    cache_key = (state_fips, district_fips, use_2024_boundaries)
    if cache_key in _DISTRICT_ZONES_CACHE:
        return _DISTRICT_ZONES_CACHE[cache_key]

    zones = _compute_district_timezone_zones(db, state_fips, district_fips, use_2024_boundaries)
    _DISTRICT_ZONES_CACHE[cache_key] = zones
    return zones


_COUNTY_SHAPES_CACHE: dict[str, list] = {}


def _state_county_shapes(db, state_fips: str) -> list:
    """(timezone, shapely geometry) for each of the state's counties, parsed once per process: a district list
    asks this for every district, and re-reading/parsing ~250 Texas county polygons per district was most of
    that list's cold time. County boundaries/timezones are static for the process."""
    cached = _COUNTY_SHAPES_CACHE.get(state_fips)
    if cached is not None:
        return cached
    counties = (
        db.query(County)
        .filter(County.state_fips == state_fips, County.timezone.isnot(None), County.geometry_geojson.isnot(None))
        .all()
    )
    shapes = [(c.timezone, from_geojson(c.geometry_geojson).geoms[0]) for c in counties]
    _COUNTY_SHAPES_CACHE[state_fips] = shapes
    return shapes


def _compute_district_timezone_zones(
    db, state_fips: str, district_fips: str, use_2024_boundaries: bool
) -> set[str]:
    state = db.get(State, state_fips)
    candidate_zones = STATE_TIMEZONES.get(state.abbr, []) if state else []
    if len(candidate_zones) < 2:
        return set(candidate_zones)

    district_model = District2024 if use_2024_boundaries else District
    district = db.get(district_model, district_fips)
    if district is None or not district.geometry_geojson:
        return set()
    district_geom = from_geojson(district.geometry_geojson).geoms[0]
    return _zones_for_geometry(district_geom, _state_county_shapes(db, state_fips), candidate_zones)


def _zones_for_geometry(district_geom, county_shapes, candidate_zones) -> set[str]:
    """Shared exact-overlap rule for individual lookups and batch preparation."""

    zones: set[str] = set()
    for tz, county_geom in county_shapes:
        # The result is a set, so a county whose zone is already in it cannot change the answer: skip its (expensive) geometry tests. Same output, far
        # fewer intersections -- most of a district's counties share one zone.
        canonical = canonical_zone_for_county(tz, candidate_zones)
        if not canonical or canonical in zones:
            continue
        if not county_geom.intersects(district_geom):
            continue
        overlap = county_geom.intersection(district_geom).area
        if overlap < county_geom.area * _MIN_REAL_OVERLAP_FRACTION:
            continue  # simplification-mismatch sliver, not a real reach into this district
        zones.add(canonical)
    return zones


def district_timezone_boundary_geojson(
    db, state_fips: str, district_fips: str, use_2024_boundaries: bool = False
) -> dict:
    """Same shape as timezone_boundary_geojson, but clipped to one House
    district's own real extent -- only the portion of the state's real
    timezone line that actually falls within (or right along the edge of)
    this specific district, and only the region labels for zones this
    district itself genuinely reaches into. Empty (no lines, no labels) for
    a district that's entirely within a single zone, even in an otherwise
    split state -- there's no real line to show there.
    """
    zones_here = district_timezone_zones(db, state_fips, district_fips, use_2024_boundaries)
    if len(zones_here) < 2:
        return {"type": "FeatureCollection", "features": [], "region_labels": []}

    district_model = District2024 if use_2024_boundaries else District
    district = db.get(district_model, district_fips)
    district_geom = shape(json.loads(district.geometry_geojson)["features"][0]["geometry"])

    lines = timezone_boundary_lines(db, state_fips)
    features = []
    for line in lines:
        if not (set(line["zones"]) <= zones_here):
            continue  # a line between two zones this district doesn't both reach into
        clipped = line["geometry"].intersection(district_geom)
        if clipped.is_empty:
            continue
        features.append({
            "type": "Feature",
            "geometry": json.loads(gpd.GeoSeries([clipped], crs=4326).to_json())["features"][0]["geometry"],
            "properties": {"zones": line["zones"]},
        })

    all_labels = timezone_region_labels(db, state_fips)
    region_labels = [label for label in all_labels if label["zone"] in zones_here]

    return {"type": "FeatureCollection", "features": features, "region_labels": region_labels}
