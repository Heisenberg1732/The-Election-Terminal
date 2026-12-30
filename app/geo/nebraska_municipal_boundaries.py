"""Nonoverlapping Nebraska cities, villages and townships for the "Subdivision by: Municipality" map.

Nebraska reports votes by precinct. Which precincts make up which city or township is worked out by `python -m ingestion.nebraska_municipal --write`
(ingestion/nebraska_municipal_geography.json); this only draws those areas and never apportions election results.

* A city in Douglas, Sarpy, Lancaster or Hall County is drawn along its **precinct lines** (the county's current outlines), by the owner's choice.
* Another city with precincts of its own is drawn on its Census limits, taken out of the area around it.
* Everything else is the Census county subdivision, less those cities. The strip an old city subdivision leaves behind where its precinct lines differ
  goes to the neighbouring area that shows no city's results.

South Dakota is drawn by the same rules (ingestion/southdakota_municipal_geography.json, `python -m ingestion.southdakota_municipal --write`).
"""
import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import shape

SPECK = 1e-9            # square degrees: an overlay fragment of about 10 square metres
COLUMNS = ["STATEFP", "COUNTYFP", "COUSUBFP", "GEOID", "NAME", "NAMELSAD", "ALAND", "geometry"]


def _polygons(geometry):
    for part in getattr(geometry, "geoms", [geometry]):
        if hasattr(part, "geoms"):
            yield from _polygons(part)
        elif part.geom_type == "Polygon" and not part.is_empty and part.area > SPECK:
            yield part


def _solid(geometry):
    """Only the polygons of an overlay result (stray lines and points dropped), as one geometry."""
    return shapely.union_all(list(_polygons(shapely.make_valid(geometry))))


def reporting_units(subdivisions, places, geography: dict, state: str = "31", place_types: tuple[str, ...] = ("25", "47")):
    separate = set(geography["separate_city_geoids"])
    drawn = {geoid: shapely.make_valid(shape(outline)) for geoid, outline in geography["outlines"].items()}
    subdivisions = subdivisions.copy()
    subdivisions["county_fips"] = subdivisions["STATEFP"] + subdivisions["COUNTYFP"]
    places = places[(places["STATEFP"] == state) & places["LSAD"].isin(place_types)]
    rows: list[dict] = []
    for county_fips, county in subdivisions.groupby("county_fips"):
        whole = _solid(shapely.union_all(county.geometry.values))
        own = {r.GEOID: r for r in county.itertuples()}
        cities: dict[str, tuple] = {}                                       # geoid -> (name, name with type, place code, outline)
        by_place = {county_fips + p.PLACEFP: p for p in places.itertuples()}
        named = {p.NAME: p for p in places.itertuples() if p.geometry.intersects(whole)}
        for geoid in sorted((g for g in separate if g.startswith(county_fips)), key=lambda g: (g not in drawn, g)):
            row, place = own.get(geoid), by_place.get(geoid)
            if row is not None:                                             # a city the Census counts as a subdivision of its own
                name, full, code = row.NAME, row.NAMELSAD, row.COUSUBFP
                limits = row.geometry
            else:
                place = place or next(p for p in named.values() if county_fips + p.PLACEFP == geoid)
                name, full, code = place.NAME, place.NAMELSAD, place.PLACEFP
                limits = place.geometry
            taken = shapely.union_all([c[3] for c in cities.values()]) if cities else None
            outline = shapely.intersection(drawn.get(geoid, limits), whole)
            if taken is not None:
                outline = shapely.difference(outline, taken)
            cities[geoid] = (name, full, code, _solid(outline))
        taken = shapely.union_all([c[3] for c in cities.values()]) if cities else None
        others: dict[str, object] = {}
        for geoid, row in own.items():
            if geoid in cities:
                continue
            left = row.geometry if taken is None else shapely.difference(row.geometry, taken)
            left = _solid(left)
            if not left.is_empty:
                others[geoid] = left
        covered = shapely.union_all(list(others.values()) + [c[3] for c in cities.values()])
        for gap in _polygons(shapely.difference(whole, covered)):
            edge = gap.buffer(1e-6)
            borders = {geoid: shapely.intersection(edge, area.boundary).length for geoid, area in others.items()}
            best = max(borders, key=borders.get, default=None)
            if best and borders[best] > 0:
                others[best] = _solid(shapely.union(others[best], gap))
                continue
            borders = {geoid: shapely.intersection(edge, c[3].boundary).length for geoid, c in cities.items()}      # surrounded by cities alone
            best = max(borders, key=borders.get)
            name, full, code, area = cities[best]
            cities[best] = (name, full, code, _solid(shapely.union(area, gap)))
        for geoid, (name, full, code, area) in cities.items():
            rows.append({"STATEFP": state, "COUNTYFP": county_fips[2:], "COUSUBFP": code, "GEOID": geoid, "NAME": name, "NAMELSAD": full, "ALAND": 1, "geometry": area})
        for geoid, area in others.items():
            row = own[geoid]
            rows.append({"STATEFP": state, "COUNTYFP": row.COUNTYFP, "COUSUBFP": row.COUSUBFP, "GEOID": geoid, "NAME": row.NAME, "NAMELSAD": row.NAMELSAD, "ALAND": row.ALAND,
                         "geometry": area})
    result = gpd.GeoDataFrame(pd.DataFrame(rows, columns=COLUMNS), geometry="geometry", crs=subdivisions.crs)
    if result["GEOID"].duplicated().any():
        raise ValueError(f"Municipal/township identifiers collide in state {state}")
    return result
