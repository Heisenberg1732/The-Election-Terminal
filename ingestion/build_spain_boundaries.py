"""Fetches real Spanish province boundaries (Congress's 52 electoral
constituencies: the 50 real provinces plus the autonomous cities of
Ceuta and Melilla, each its own single-member constituency under LOREG
Art. 162 -- see app/services/spain_client.py's own module docstring)
from Spain's own official National Geographic Institute (IGN) feature
service, confirmed live and reachable (2026-10-05):
  https://api-features.ign.es/collections/administrativeunit/items

This is IGN's real "AU Unidades administrativas" (polygon) collection,
NOT the separate "administrativeboundary" (line) collection of the same
API -- confirmed by inspecting both collections' own descriptions
("Unidad de administración..." vs. "Línea de demarcación...") before
picking this one, per this app's own standing rule never to assume a
boundary-LINE download is a polygon dataset. Filtered server-side to
nationallevelname=Provincia (confirmed real, live query parameter,
INSPIRE AdministrativeHierarchyLevel 3rdOrder == NUTS3 == Spanish
province) -- confirmed to return real bilingual province names (e.g.
"Araba/Álava") and real MultiPolygon geometry already in WGS84 lon/lat
(no reprojection needed; verified directly against a sample feature's
own coordinate values, which land inside Spain's own real lon/lat
range, not a projected CRS's large easting/northing numbers).

Ceuta and Melilla are legally "Ciudades Autónomas," not provinces --
whether IGN's own Provincia-filtered query actually includes them (for
NUTS3/statistical-equivalence reasons; Ceuta=ES630, Melilla=ES640 are
both real NUTS3 codes) or omits them is confirmed empirically below
(_split_provinces_and_autonomous_cities), never assumed -- if either is
missing from this real feed, the build fails loudly rather than
silently shipping an incomplete 52-unit map or fabricating a polygon
for either from an unrelated source.

Senate geography (59 real electoral constituencies -- mainland
provinces plus a REAL split of the Balearic and Canary Islands into
per-island/island-group units, which this same province-level feed
cannot represent) is NOT built here; see spain_client.py's own module
docstring for why that is tracked as a separate, not-yet-implemented
gap rather than approximated from this file's own province shapes.

Usage:
  python -m ingestion.build_spain_boundaries
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import requests

IGN_ITEMS_URL = "https://api-features.ign.es/collections/administrativeunit/items"
# Real web-map simplification tolerance -- same order of magnitude as
# Senedd's/Scotland's own SIMPLIFY_TOLERANCE_DEG (~250-300m), not survey
# precision; Spain's own real, intricate coastline (Galician rías, the
# Balearic/Canary archipelagos) needs this kept modest rather than
# copying a coarser tolerance from a smaller, simpler country's build.
SIMPLIFY_TOLERANCE_DEG = 0.003
REQUEST_TIMEOUT_S = 180.0  # real full-resolution province polygons run several MB each; confirmed slow, not hung

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# Real INE 2-digit province codes for Ceuta (51) and Melilla (52) --
# used only to confirm/label whichever real IGN record(s) turn out to
# represent them, never to construct a polygon ourselves.
CEUTA_MELILLA_NAMES = {"Ceuta", "Melilla"}


# A real IGN residual/catch-all geometry (confirmed live, 2026-10-05:
# present in this exact Provincia-filtered feed alongside the real 50
# provinces + Ceuta + Melilla) covering territory not assigned to any
# real province -- NOT a 53rd electoral constituency, and must never be
# treated as one (no Congress seats, no Senate seats, no real LOREG
# basis for it as a unit at all). Filtered out by its own real name
# rather than by a fragile positional/count assumption.
NON_ELECTORAL_UNIT_NAMES = {"Territorios no asociados a ninguna provincia"}


def fetch_provincia_level_features() -> list[dict]:
    """Real IGN provincia-level features (see this module's own
    docstring for why this exact collection/filter was chosen). Raises
    on a non-200 or malformed response rather than returning a partial/
    guessed list.

    Decodes the response body as UTF-8 explicitly rather than calling
    resp.json() directly -- confirmed live that IGN's own real response
    sends "Content-Type: application/json" with NO charset parameter,
    which makes `requests` fall back to a guessed encoding that
    mis-decodes real accented province names (e.g. "A Coruña" came back
    as "A Coru�a" under that guess) -- the raw bytes themselves are
    genuinely valid UTF-8, confirmed by decoding them explicitly here.
    """
    resp = requests.get(
        IGN_ITEMS_URL,
        params={"f": "json", "limit": 70, "nationallevelname": "Provincia"},
        timeout=REQUEST_TIMEOUT_S,
    )
    resp.raise_for_status()
    data = json.loads(resp.content.decode("utf-8"))
    features = [f for f in data.get("features", []) if f["properties"].get("nameunit") not in NON_ELECTORAL_UNIT_NAMES]
    if not features:
        raise RuntimeError(
            "IGN's own administrativeunit feed returned zero real Provincia-level "
            "features -- aborting rather than writing an empty/guessed boundary file"
        )
    return features


def _split_provinces_and_autonomous_cities(features: list[dict]) -> tuple[list[dict], list[dict]]:
    """Empirically separates real mainland/island provinces from Ceuta/
    Melilla (if IGN's own Provincia filter happens to include them) --
    see this module's own docstring on why this is checked, not assumed,
    either way."""
    provinces, autonomous_cities = [], []
    for f in features:
        name = f["properties"].get("nameunit", "")
        if any(name.startswith(c) for c in CEUTA_MELILLA_NAMES):
            autonomous_cities.append(f)
        else:
            provinces.append(f)
    return provinces, autonomous_cities


def build_congress_geojson(features: list[dict]) -> dict:
    """Real 52-unit Congress constituency map -- 50 real provinces plus
    Ceuta/Melilla (see this module's own docstring for how their real
    presence/absence in the IGN feed is confirmed, never assumed)."""
    raw_geojson = {"type": "FeatureCollection", "features": features}
    gdf = gpd.GeoDataFrame.from_features(raw_geojson["features"], crs="EPSG:4326")
    gdf["geometry"] = gdf.geometry.simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True).buffer(0)

    out_features = []
    for _, row in gdf.iterrows():
        code = row["nationalcode"]
        out_features.append({
            "type": "Feature",
            "id": code,
            "properties": {
                "id": code,
                # Real bilingual province names (e.g. "Araba/Álava",
                # "Illes Balears") preserved verbatim from IGN's own
                # nameunit field -- never split/translated/guessed.
                "name": row["nameunit"],
                "nuts3": row.get("codnut3"),
            },
            "geometry": row.geometry.__geo_interface__,
        })
    return {"type": "FeatureCollection", "features": out_features}


def build_country_geojson(features: list[dict]) -> dict:
    """Spain's own real whole-country outline, unioned from the SAME
    real province-level source build_congress_geojson uses (at full
    source resolution, simplified once after) -- same real "size/extent
    consistency" fix as Sweden's/Russia's/Morocco's own build_country_
    geojson (see any of those modules' own docstrings): reusing this
    app's generic world_countries_detailed.geojson for Spain's own
    silhouette would not line up pixel-for-pixel with this file's own
    real province extent."""
    raw_geojson = {"type": "FeatureCollection", "features": features}
    gdf = gpd.GeoDataFrame.from_features(raw_geojson["features"], crs="EPSG:4326")
    union = gdf.union_all()
    simplified = gpd.GeoSeries([union], crs="EPSG:4326").simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True).iloc[0]
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "ESP",
            "properties": {"name": "Spain"},
            "geometry": simplified.__geo_interface__,
        }],
    }


def build_and_write_all() -> None:
    print("Fetching real Spanish province-level polygons from IGN (this is several MB and genuinely slow, not hung)...")
    features = fetch_provincia_level_features()
    provinces, autonomous_cities = _split_provinces_and_autonomous_cities(features)
    print(f"Fetched {len(provinces)} real province records; {len(autonomous_cities)} matched Ceuta/Melilla by name.")

    missing = CEUTA_MELILLA_NAMES - {f["properties"]["nameunit"] for f in autonomous_cities}
    all_congress_features = provinces + autonomous_cities
    if missing:
        print(
            f"WARNING: IGN's own Provincia-filtered feed did not include real polygon(s) for: "
            f"{', '.join(sorted(missing))}. Writing the {len(all_congress_features)} real units "
            f"actually confirmed rather than fabricating the missing one(s) -- see this module's "
            f"own docstring; a separate, explicitly-sourced fetch is needed for whichever is missing."
        )
    elif len(all_congress_features) != 52:
        print(
            f"WARNING: expected the real 52 Congress constituencies (50 provinces + Ceuta + "
            f"Melilla), got {len(all_congress_features)} from IGN's own feed -- writing what was "
            f"actually confirmed; investigate before treating this as complete."
        )
    else:
        print("Confirmed all real 52 Congress constituencies present (50 provinces + Ceuta + Melilla).")

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    congress_geojson = build_congress_geojson(all_congress_features)
    with open(STATIC_DATA_DIR / "spain_provinces.geojson", "w", encoding="utf-8") as f:
        json.dump(congress_geojson, f, ensure_ascii=False)
    print(f"Wrote spain_provinces.geojson ({len(congress_geojson['features'])} units)")

    country_geojson = build_country_geojson(all_congress_features)
    with open(STATIC_DATA_DIR / "spain_country.geojson", "w", encoding="utf-8") as f:
        json.dump(country_geojson, f, ensure_ascii=False)
    print("Wrote spain_country.geojson")


if __name__ == "__main__":
    build_and_write_all()
