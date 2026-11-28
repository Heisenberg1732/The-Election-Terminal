"""Builds app/static/data/spain_senate_constituencies.geojson: the 60 constituencies of Spain's directly elected Senate.

The Senate is not elected by province alone (Constitution art. 69, LOREG arts. 165-166): 209 seats in 60 constituencies --
  * each of the 47 mainland provinces: 4 senators;
  * Ceuta and Melilla: 2 each;
  * the Balearic Islands split into Mallorca (3), Menorca (1) and Ibiza (1), Formentera (1);
  * the Canary Islands split into Gran Canaria (3), Tenerife (3), and Fuerteventura, Lanzarote, La Palma, La Gomera and El Hierro (1 each).
(47 x 4 + 2 x 2 + 6 + 11 = 209 seats; 47 + 2 + 4 + 7 = 60 constituencies -- both asserted below.)

Geometry: the mainland provinces, Ceuta and Melilla are the same real IGN province polygons the Congress map uses (spain_provinces.geojson). The island constituencies are built from IGN's own
real municipality polygons (the same administrativeunit collection, nationallevelname=Municipio), each of which carries the Eurostat NUTS3 code of its island (Eurostat's NUTS3 level
distinguishes exactly these islands: ES531 Eivissa y Formentera, ES532 Mallorca, ES533 Menorca, ES703 El Hierro, ES704 Fuerteventura, ES705 Gran Canaria, ES706 La Gomera, ES707 La Palma,
ES708 Lanzarote, ES709 Tenerife); the municipalities of one NUTS3 code are dissolved into one island shape. Nothing is drawn by hand. Each island constituency carries `provinceId`, the Congress
province it belongs to, so the map can group the Canaries into their two insets.

Usage: python -m ingestion.build_spain_senate_boundaries
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import requests

IGN_ITEMS_URL = "https://api-features.ign.es/collections/administrativeunit/items"
SIMPLIFY_TOLERANCE_DEG = 0.003
REQUEST_TIMEOUT_S = 180.0
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

LAS_PALMAS_ID = "34053500000"
SANTA_CRUZ_ID = "34053800000"
CEUTA_NAME, MELILLA_NAME = "Ceuta", "Melilla"
SPLIT_PROVINCE_NAMES = {"Illes Balears", "Las Palmas", "Santa Cruz de Tenerife"}

# NUTS3 code -> (name, seats, the Congress province it sits in: used to group the Canaries into their two map insets)
ISLAND_CONSTITUENCIES = {
    "ES532": ("Mallorca", 3, "baleares"),
    "ES533": ("Menorca", 1, "baleares"),
    "ES531": ("Eivissa", 1, "baleares"),
    "ES705": ("Gran Canaria", 3, LAS_PALMAS_ID),
    "ES704": ("Fuerteventura", 1, LAS_PALMAS_ID),
    "ES708": ("Lanzarote", 1, LAS_PALMAS_ID),
    "ES709": ("Tenerife", 3, SANTA_CRUZ_ID),
    "ES707": ("La Palma", 1, SANTA_CRUZ_ID),
    "ES706": ("La Gomera", 1, SANTA_CRUZ_ID),
    "ES703": ("El Hierro", 1, SANTA_CRUZ_ID),
}
MAINLAND_SEATS = 4
CITY_SEATS = 2
TOTAL_ELECTED_SEATS = 209
TOTAL_CONSTITUENCIES = 60


def fetch_island_municipalities(nuts3: str) -> list[dict]:
    """The real IGN municipality polygons of one island (decoded as UTF-8 explicitly: IGN sends no charset, see build_spain_boundaries.fetch_provincia_level_features)."""
    resp = requests.get(IGN_ITEMS_URL, params={"f": "json", "limit": 200, "nationallevelname": "Municipio", "codnut3": nuts3}, timeout=REQUEST_TIMEOUT_S)
    resp.raise_for_status()
    features = json.loads(resp.content.decode("utf-8")).get("features", [])
    if not features:
        raise RuntimeError(f"IGN returned no municipalities for NUTS3 {nuts3}; refusing to write an island shape from nothing")
    return features


def island_feature(nuts3: str, name: str, seats: int, group: str, baleares_id: str, source_features=None) -> dict:
    features = source_features if source_features is not None else fetch_island_municipalities(nuts3)
    if nuts3 == "ES531":
        def is_formentera(feature):
            return any(isinstance(v, str) and v.strip().casefold() == "formentera" for v in feature["properties"].values())
        features = [f for f in features if is_formentera(f) == (name == "Formentera")]
        if not features:
            raise ValueError("Missing verified Ibiza/Formentera municipality geometry")
    gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    union = gdf.union_all()
    shape = gpd.GeoSeries([union], crs="EPSG:4326").simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True).buffer(0).iloc[0]
    province_id = baleares_id if group == "baleares" else group
    return {
        "type": "Feature", "id": f"SEN-{nuts3}" + ("-FORMENTERA" if name == "Formentera" else ""),
        "properties": {"id": f"SEN-{nuts3}" + ("-FORMENTERA" if name == "Formentera" else ""), "name": name, "seats": seats, "kind": "island", "provinceId": province_id, "nuts3": nuts3},
        "geometry": shape.__geo_interface__,
    }


def build() -> dict:
    provinces = json.loads((STATIC_DATA_DIR / "spain_provinces.geojson").read_text(encoding="utf-8"))["features"]
    baleares = next(f for f in provinces if f["properties"]["name"].startswith("Illes Balears") or f["properties"]["name"].startswith("Balears"))
    features = []
    for f in provinces:
        name = f["properties"]["name"]
        if f["id"] in (LAS_PALMAS_ID, SANTA_CRUZ_ID) or f["id"] == baleares["id"]:
            continue
        is_city = name.startswith(CEUTA_NAME) or name.startswith(MELILLA_NAME)
        features.append({
            "type": "Feature", "id": f["id"],
            "properties": {"id": f["id"], "name": name, "seats": CITY_SEATS if is_city else MAINLAND_SEATS, "kind": "city" if is_city else "province", "provinceId": f["id"]},
            "geometry": f["geometry"],
        })
    for nuts3, (name, seats, group) in ISLAND_CONSTITUENCIES.items():
        print(f"  {name} ({nuts3}) ...")
        source = fetch_island_municipalities(nuts3)
        features.append(island_feature(nuts3, name, seats, group, baleares["id"], source))
        if nuts3 == "ES531":
            features.append(island_feature(nuts3, "Formentera", 1, group, baleares["id"], source))
    seats = sum(f["properties"]["seats"] for f in features)
    if len(features) != TOTAL_CONSTITUENCIES or seats != TOTAL_ELECTED_SEATS:
        raise RuntimeError(f"expected 60 constituencies / 209 seats, built {len(features)} / {seats}")
    return {"type": "FeatureCollection", "features": features}


if __name__ == "__main__":
    out = build()
    (STATIC_DATA_DIR / "spain_senate_constituencies.geojson").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote spain_senate_constituencies.geojson ({len(out['features'])} constituencies, {sum(f['properties']['seats'] for f in out['features'])} seats)")
