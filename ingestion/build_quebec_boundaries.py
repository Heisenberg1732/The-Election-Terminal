"""Fetches the real Quebec provincial electoral district (circonscription)
boundaries -- the real 2026 electoral map (127 real ridings, up from 125
in 2022 following a real redistribution; see build_quebec_election_
results.py's own module docstring for the real 2026-10-05 election this
map is used for).

Source: Elections Quebec's own official GeoJSON, served directly from
their own data domain and used by their own real live-results interactive
map (donnees.electionsquebec.qc.ca/autres/geojson/circ_2026_sanseau.json,
discovered by reading that live page's own carteInteractive.js/
page_resultat.js -- confirmed live 2026-10-06). Already real WGS84 lon/lat
(no reprojection needed) and already web-simplified by Elections Quebec
itself (each feature's own MaxSimpTol/MinSimpTol metadata, kept as-is
rather than re-simplified on top of their own real simplification).

Each feature's own real `BSQ` property is the riding's real numeric id --
the same real id build_quebec_election_results.py's own
`numeroCirconscription` field uses, confirmed by matching name (BSQ 211 =
Vachon in both real sources independently).

Each real feature's own real ring winding is corrected for d3-geo (see
_rewind_for_d3's own docstring) -- real, confirmed bug (2026-10-07,
user-reported "giant square, no ridings loading in"): Elections Quebec's
own raw file uses plain-planar CCW-exterior winding (RFC 7946-compliant),
but d3-geo's own antimeridian-preclip pipeline (active by default for
every projection map_app.js uses) reads a ring's inside/outside by the
SPHERICAL convention instead -- the opposite direction. Confirmed live,
all 127 real ridings: d3.geoBounds() on every single one came back
[[-180,-90],[180,90]] (the whole real globe) before this fix, exactly
the same real bug class build_sweden_results.py's own _rewind_for_d3
already found and fixed once for Sweden's own precincts.

Usage:
  python -m ingestion.build_quebec_boundaries
"""
from __future__ import annotations

import json
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, shape
from shapely.geometry.polygon import orient

GEOJSON_URL = "https://donnees.electionsquebec.qc.ca/autres/geojson/circ_2026_sanseau.json"
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "quebec_ridings.geojson"
EXPECTED_RIDING_COUNT = 127


def _rewind_for_d3(geom):
    """Same real fix as build_sweden_results.py's own _rewind_for_d3 --
    see this module's own docstring for the real bug this corrects."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    if geom.geom_type == "MultiPolygon":
        return MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])
    return geom


def build_and_write_all() -> None:
    resp = requests.get(GEOJSON_URL, timeout=60.0)
    resp.raise_for_status()
    raw = resp.json()

    if len(raw["features"]) != EXPECTED_RIDING_COUNT:
        raise RuntimeError(
            f"Expected the real {EXPECTED_RIDING_COUNT} Quebec ridings, got "
            f"{len(raw['features'])} -- aborting rather than writing an incomplete map silently"
        )

    features = []
    for feature in raw["features"]:
        props = feature["properties"]
        bsq = props["BSQ"]
        rewound = _rewind_for_d3(shape(feature["geometry"]))
        features.append({
            "type": "Feature",
            "id": bsq,
            "properties": {"id": bsq, "name": props["nom"]},
            "geometry": rewound.__geo_interface__,
        })

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
    print(f"Wrote {OUT_PATH} ({len(features)} ridings)")


if __name__ == "__main__":
    build_and_write_all()
