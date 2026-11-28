"""Builds app/static/data/australia_states.geojson: the eight states and
territories as land-only shapes (coastline, no maritime areas).

Source: geoBoundaries gbOpen AUS ADM1 (Australian Bureau of Statistics state
boundaries, 2021, CC BY 4.0), https://www.geoboundaries.org/ -- the ABS
boundaries follow the coast. The AEC electoral-division shapes were not used for
this map because they include maritime areas. "Other Territories" (Christmas,
Cocos (Keeling), Norfolk and Jervis Bay) is left out.

Usage: python -m ingestion.build_australia_states <path to geoBoundaries-AUS-ADM1.geojson>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "australia_states.geojson"
CODES = {
    "New South Wales": "NSW", "Victoria": "VIC", "Queensland": "QLD", "South Australia": "SA",
    "Western Australia": "WA", "Tasmania": "TAS", "Northern Territory": "NT", "Australian Capital Territory": "ACT",
}
TOLERANCE = 0.02  # degrees


def build(path: Path) -> None:
    src = json.loads(path.read_text(encoding="utf-8"))
    features = []
    for f in src["features"]:
        name = f["properties"]["shapeName"]
        if name not in CODES:
            continue
        geom = shape(f["geometry"]).simplify(TOLERANCE if name != "Australian Capital Territory" else 0.001, preserve_topology=True)
        polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
        polys = [orient(p, sign=-1.0) for p in polys if not p.is_empty and isinstance(p, Polygon)]
        features.append({
            "type": "Feature", "id": CODES[name],
            "properties": {"id": CODES[name], "name": name, "offshore": False},
            "geometry": mapping(MultiPolygon(polys)),
        })
    if len(features) != 8:
        raise SystemExit(f"expected 8 states, got {len(features)}")
    atomic_write_json(OUT, {"type": "FeatureCollection", "meta": {"source": "geoBoundaries gbOpen AUS ADM1 (ABS), land only"}, "features": features})
    print("wrote", OUT.name, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
