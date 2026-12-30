"""Nonoverlapping Kansas cities and townships for the "Subdivision by: Municipality" map.

Kansas reports votes by precinct, and a precinct's name says the city or township it belongs to. The Census county subdivisions are the townships; cities are drawn as their own areas
where the Secretary of State's official precinct files give them precincts of their own (ingestion/kansas_municipal_geography.json, written by
`python -m ingestion.kansas_municipal units --write`), and each such city is taken out of the township around it. A city with no precincts of its own stays inside its township.
Both inputs are Census boundaries; this partitions geometry only and never apportions election results.
"""
import geopandas as gpd
import pandas as pd
import shapely


def reporting_units(subdivisions, places, counties, separate_cities=()):
    separate = set(separate_cities)
    cities = subdivisions[subdivisions["LSAD"] == "25"].copy()                     # cities the Census treats as subdivisions of their own: always an area
    townships = subdivisions[subdivisions["LSAD"] != "25"].copy()
    places = places[(places["STATEFP"] == "20") & (places["LSAD"] == "25") & (places["ALAND"] > 0)].copy()
    counties = counties[counties["STATEFP"] == "20"].copy()
    pieces = gpd.overlay(places[["NAME", "NAMELSAD", "PLACEFP", "ALAND", "geometry"]],
                         counties[["GEOID", "geometry"]].rename(columns={"GEOID": "county_fips"}), how="intersection", keep_geom_type=True)
    # The angular-area threshold removes only sub-pixel overlay fragments; it is never used to allocate votes.
    pieces = pieces[shapely.area(pieces.geometry.values) > 1e-9].copy()
    pieces["STATEFP"] = "20"
    pieces["COUNTYFP"] = pieces["county_fips"].str[2:]
    pieces["COUSUBFP"] = pieces["PLACEFP"]
    pieces["GEOID"] = pieces["county_fips"] + pieces["PLACEFP"]
    pieces = pieces[pieces["GEOID"].isin(separate) & ~pieces["GEOID"].isin(set(cities["GEOID"]))].copy()
    for county in set(pieces["county_fips"]):
        mask = (townships["STATEFP"] + townships["COUNTYFP"]) == county
        taken = shapely.union_all(pieces.loc[pieces["county_fips"] == county, "geometry"].values)
        townships.loc[mask, "geometry"] = shapely.difference(townships.loc[mask, "geometry"].values, taken)
    townships = townships[~townships.geometry.is_empty & (shapely.area(townships.geometry.values) > 1e-9)]
    cols = ["STATEFP", "COUNTYFP", "COUSUBFP", "GEOID", "NAME", "NAMELSAD", "ALAND", "geometry"]
    result = gpd.GeoDataFrame(pd.concat([cities[cols], pieces[cols], townships[cols]], ignore_index=True), crs=subdivisions.crs)
    if result["GEOID"].duplicated().any():
        raise ValueError("Kansas municipal/township identifiers collide")
    return result
