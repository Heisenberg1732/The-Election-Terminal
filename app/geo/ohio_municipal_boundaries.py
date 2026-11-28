"""Nonoverlapping Ohio city/village county parts and unincorporated townships.

Ohio's Census MCDs can still contain incorporated places. A municipal vote must
not be drawn over its enclosing township. Both inputs are Census boundaries;
this partitions geometry only and never apportions election results.
"""

import pandas as pd
import geopandas as gpd
import shapely


def reporting_units(subdivisions, places, counties, separate_villages=()):
    places = places[(places["STATEFP"] == "39") & places["LSAD"].isin(["25", "47"]) & (places["ALAND"] > 0)].copy()
    counties = counties[counties["STATEFP"] == "39"].copy()
    pieces = gpd.overlay(
        places[["NAME", "NAMELSAD", "PLACEFP", "LSAD", "ALAND", "geometry"]], counties[["GEOID", "geometry"]].rename(columns={"GEOID": "county_fips"}), how="intersection", keep_geom_type=True
    )
    # Angular-area threshold removes only sub-pixel overlay fragments; it is
    # never used to allocate votes or estimate population.
    pieces = pieces[shapely.area(pieces.geometry.values) > 1e-9].copy()
    pieces["STATEFP"] = "39"
    pieces["COUNTYFP"] = pieces["county_fips"].str[2:]
    pieces["COUSUBFP"] = pieces["PLACEFP"]
    pieces["GEOID"] = pieces["county_fips"] + pieces["PLACEFP"]
    native_villages = set(subdivisions.loc[subdivisions["NAMELSAD"].str.endswith(" village"), "GEOID"])
    # Most Ohio villages remain within their township reporting area. Separate
    # only independent MCD villages or those explicitly identified by the BOE.
    pieces = pieces[(pieces["LSAD"] == "25") | pieces["GEOID"].isin(native_villages | set(separate_villages))].copy()
    townships = subdivisions[(subdivisions["STATEFP"] == "39") & subdivisions["NAMELSAD"].str.endswith(" township")].copy()
    townships["geometry"] = shapely.difference(townships.geometry.values, shapely.union_all(pieces.geometry.values))
    townships = townships[~townships.geometry.is_empty & (shapely.area(townships.geometry.values) > 1e-9)]
    cols = ["STATEFP", "COUNTYFP", "COUSUBFP", "GEOID", "NAME", "NAMELSAD", "ALAND", "geometry"]
    result = gpd.GeoDataFrame(pd.concat([pieces[cols], townships[cols]], ignore_index=True), crs=subdivisions.crs)
    if result["GEOID"].duplicated().any():
        raise ValueError("Ohio municipal/township identifiers collide")
    return result
