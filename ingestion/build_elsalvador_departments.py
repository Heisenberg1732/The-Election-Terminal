"""Builds app/static/data/elsalvador_departments.geojson: El Salvador's 14 departments (the legislative
electoral districts), simplified for the web, each carrying its number of Legislative Assembly seats.

Boundaries: geoBoundaries gbOpen SLV ADM1 (https://www.geoboundaries.org/, 2021 release derived from OpenStreetMap
administrative boundaries, ODbL / CC BY-SA). Seats per department are read from the departments' own polling
tables on Wikipedia's "Opinion polling for the 2027 Salvadoran elections" page (titles of the form "X legislative
election polls (N seats)"), so a reallocation shows up on the next run; the 6 overseas-constituency seats are
carried as the collection's top-level `overseas` member (they have no map shape). Ids are the departments' ISO
3166-2:SV codes. Geometry is wound for d3 (clockwise exteriors).

Usage: python -m ingestion.build_elsalvador_departments
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, mapping, shape
from shapely.geometry.polygon import orient

from app.services import elsalvador_polling_client as client
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "elsalvador_departments.geojson"
CACHE = ROOT / "data" / "sv_src" / "slv_adm1.geojson"
URL = "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/SLV/ADM1/geoBoundaries-SLV-ADM1.geojson"

# ISO 3166-2:SV subdivision codes (a geographic reference, not election data).
ISO = {
    "Ahuachapan": "SV-AH", "Cabanas": "SV-CA", "Chalatenango": "SV-CH", "Cuscatlan": "SV-CU", "La Libertad": "SV-LI",
    "La Paz": "SV-PA", "La Union": "SV-UN", "Morazan": "SV-MO", "San Miguel": "SV-SM", "San Salvador": "SV-SS",
    "San Vicente": "SV-SV", "Santa Ana": "SV-SA", "Sonsonate": "SV-SO", "Usulutan": "SV-US",
}


def norm(name: str) -> str:
    name = name.removeprefix("Departamento de ").strip()
    return unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")


def build(raw: dict, seats: dict[str, int]) -> dict:
    seats_by = {norm(k): v for k, v in seats.items()}
    features = []
    for f in raw["features"]:
        key = norm(f["properties"]["shapeName"])
        if key not in ISO:
            raise RuntimeError(f"unknown department {key!r}")
        if key not in seats_by:
            raise RuntimeError(f"no seat count found for {key!r}")
        geom = shape(f["geometry"]).simplify(0.002, preserve_topology=True)
        polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        geom = MultiPolygon([orient(g, sign=-1.0) for g in polys])
        # Display name keeps its accents (the source name minus the "Departamento de " prefix).
        features.append({"type": "Feature", "id": ISO[key], "properties": {
            "id": ISO[key], "name": f["properties"]["shapeName"].removeprefix("Departamento de ").strip(),
            "seats": seats_by[key]}, "geometry": mapping(geom)})
    if len(features) != 14:
        raise RuntimeError(f"expected 14 departments, got {len(features)}")
    overseas = seats_by.get("Exterior vote")
    features.sort(key=lambda f: f["id"])
    out = {"type": "FeatureCollection", "features": features}
    if overseas:
        out["overseas"] = {"name": "Overseas constituency", "seats": overseas}
    return out


def main() -> None:
    if CACHE.exists():
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        r = requests.get(URL, timeout=120)
        r.raise_for_status()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(r.text, encoding="utf-8")
        raw = r.json()
    text = client.fetch_text()
    if not text:
        raise RuntimeError("could not fetch the polling page for the seat counts")
    seats = client.department_seats(text)
    atomic_write_json(OUT, build(raw, seats))
    print(f"Wrote elsalvador_departments.geojson ({OUT.stat().st_size // 1024} KB, {sum(seats.values())} seats)")


if __name__ == "__main__":
    main()
