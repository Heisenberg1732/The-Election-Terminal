"""Pure clustering logic for the map's city-pin markers.

A state's top-10-cities-plus-capital list (see app/geo/load_places.py) can
include several places that are really one metro area (e.g. Dallas + Fort
Worth, Minneapolis + St. Paul) -- at the state's default zoom, only the
biggest city in such a cluster should show; the rest reveal once the map is
actually zoomed in on that area (see the citiesLayer zoom handler in
map_app.js). This module only decides cluster MEMBERSHIP; the frontend
decides, per zoom/pan event, whether a given cluster is currently "zoomed
in on" -- kept here (not baked into the DB) since it's a cheap, deterministic
function of whichever place rows a request already fetched, not sourced data
of its own.
"""
from __future__ import annotations

import math

# A "metropolitan area" scale radius -- catches genuinely-one-metro pairs
# like Dallas-Fort Worth (~54km) and Minneapolis-St. Paul (~13km) without
# merging cities that are merely in the same state (Denver-Fort Collins is
# ~89km). Tuned empirically against every state's real top-10-plus-capital
# list: real "same metro" pairs range from ~13km (Twin Cities) up past 70km
# (SF-Oakland), and genuinely-separate-city pairs start as low as ~50km
# (Little Rock-Pine Bluff), so no single radius gets every case right --
# 60km was chosen as the best balance (catches DFW; doesn't reach San
# Francisco-Oakland at 71km, which would also pull in several
# genuinely-separate pairs in the 60-70km range).
CLUSTER_RADIUS_KM = 60.0
# The territories drawn with city pins are a few tens of kilometres across: at the states' radius nearly every town would fold into one pin. Each uses a radius to its own size.
TERRITORY_CLUSTER_RADIUS_KM = {"66": 1.5, "69": 1.5, "78": 3.0}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def cluster_places(places: list[dict], radius_km: float = CLUSTER_RADIUS_KM) -> list[dict]:
    """places: dicts with at least fips/lat/lon/population/is_capital.
    Returns a new list of dicts (original keys plus `cluster_key`/
    `cluster_rep`) -- greedy single-linkage clustering by haversine
    distance: a place joins the first existing cluster with ANY member
    within CLUSTER_RADIUS_KM of it, else starts a new cluster of its own.

    The state capital is deliberately exempt from joining another city's
    cluster -- always its own single-member "cluster", always shown --
    even when it's genuinely close to a bigger city (Frankfort, KY is only
    ~40km from Lexington). The capital is exactly the one pin this
    feature's spec calls out as always-relevant regardless of population
    rank, so it shouldn't disappear behind a "zoom in to reveal" gate
    purely because a nearby city happens to outrank it.

    Non-capital places are processed in descending-population order, so a
    cluster's first member -- and therefore its `cluster_key` and the one
    place in it flagged `cluster_rep` -- is always its biggest-population
    city. A place with no nearby neighbor is its own single-member
    "cluster" and is always `cluster_rep` (i.e. always shown, same as a
    real cluster's representative).
    """
    capitals = [p for p in places if p.get("is_capital")]
    ordered = sorted((p for p in places if not p.get("is_capital")), key=lambda p: p["population"], reverse=True)

    clusters: list[list[dict]] = [[p] for p in capitals]
    for place in ordered:
        target = None
        for cluster in clusters:
            if cluster[0].get("is_capital"):
                continue
            if any(
                haversine_km(place["lat"], place["lon"], m["lat"], m["lon"]) <= radius_km
                for m in cluster
            ):
                target = cluster
                break
        if target is None:
            clusters.append([place])
        else:
            target.append(place)

    out = []
    for cluster in clusters:
        rep_fips = cluster[0]["fips"]
        for place in cluster:
            out.append({**place, "cluster_key": rep_fips, "cluster_rep": place["fips"] == rep_fips})
    return out


# A single House district is zoomed in on, so a 60 km metro radius would fold most of its top five into one pin (Dallas + Arlington + Grand Prairie ...) and the district would show one city instead of five.
# Its radius is a small share of the district's own size: only pins that would genuinely sit on top of each other merge.
DISTRICT_CLUSTER_SHARE = 0.03
DISTRICT_CLUSTER_MIN_KM = 0.5
DISTRICT_CLUSTER_MAX_KM = 8.0


def district_cluster_radius_km(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> float:
    diagonal = haversine_km(min_lat, min_lon, max_lat, max_lon)
    return max(DISTRICT_CLUSTER_MIN_KM, min(DISTRICT_CLUSTER_MAX_KM, diagonal * DISTRICT_CLUSTER_SHARE))
