"""Outlines of the five U.S. territories the maps draw as islands (Puerto Rico, Guam, the U.S. Virgin Islands, American Samoa, the Northern Mariana Islands).

Source: the Census Bureau cartographic boundary file the state map is built from (cb_*_us_state_500k, 1:500,000 -- every island of each territory), lightly simplified for the web.
Written to app/static/data/us_territories.geojson with the territory's ISO3 code as the feature id (the world map's id), its FIPS and name.

Run: python -m ingestion.build_us_territories
"""
from __future__ import annotations

import glob
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
TERRITORIES = {"PR": ("PRI", "Puerto Rico"), "GU": ("GUM", "Guam"), "VI": ("VIR", "U.S. Virgin Islands"), "AS": ("ASM", "American Samoa"), "MP": ("MNP", "Northern Mariana Islands")}


def build() -> dict:
    import geopandas as gpd
    path = glob.glob(str(ROOT / "data" / "boundaries" / "cb_us_state_500k" / "*.shp"))[0]
    frame = gpd.read_file(path).to_crs(4326)
    features = []
    for _, row in frame.iterrows():
        if row["STUSPS"] not in TERRITORIES:
            continue
        iso, name = TERRITORIES[row["STUSPS"]]
        geometry = row.geometry.simplify(0.0015, preserve_topology=True)
        features.append({"type": "Feature", "id": iso, "properties": {"iso3": iso, "fips": str(row["STATEFP"]), "name": name, "abbr": row["STUSPS"]}, "geometry": geometry.__geo_interface__})
    assert sorted(f["id"] for f in features) == ["ASM", "GUM", "MNP", "PRI", "VIR"]
    return {"type": "FeatureCollection", "features": features}


if __name__ == "__main__":
    atomic_write_json(ROOT / "app" / "static" / "data" / "us_territories.geojson", build())
    print("written")
