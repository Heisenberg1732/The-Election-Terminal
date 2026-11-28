"""Fetches Alberta's provincial electoral divisions (ridings) -- the 2017
boundaries, in effect for the 2023 general election and the October 2026
referendum.

Source: Represent Civic Information API (represent.opennorth.ca), a public
mirror of Elections Alberta boundary data: boundary-set
"alberta-electoral-districts-2017", 87 divisions -- the number of seats in
the Legislative Assembly of Alberta. Same two-call approach as
build_bc_boundaries.py (bulk web-simplified `simple_shape` geometry keyed by
name, joined to the per-boundary listing that carries each division's id).
Alberta is landlocked, so unlike BC no coastline clipping is needed.

Usage:
  python -m ingestion.build_alberta_boundaries
"""
from __future__ import annotations

from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

BOUNDARY_SET = "alberta-electoral-districts-2017"
BASE_URL = "https://represent.opennorth.ca"
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "alberta_ridings.geojson"
EXPECTED_RIDING_COUNT = 87


def fetch_shapes() -> dict[str, dict]:
    resp = requests.get(f"{BASE_URL}/boundaries/{BOUNDARY_SET}/simple_shape", params={"limit": 200}, timeout=120.0)
    resp.raise_for_status()
    return {obj["name"]: obj["simple_shape"] for obj in resp.json()["objects"]}


def fetch_external_ids() -> dict[str, str]:
    resp = requests.get(f"{BASE_URL}/boundaries/{BOUNDARY_SET}/", params={"limit": 200}, timeout=60.0)
    resp.raise_for_status()
    return {obj["name"]: obj["external_id"] for obj in resp.json()["objects"]}


def build_and_write_all() -> None:
    shapes = fetch_shapes()
    ids = fetch_external_ids()
    if len(shapes) != EXPECTED_RIDING_COUNT or len(ids) != EXPECTED_RIDING_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_RIDING_COUNT} Alberta ridings, got {len(shapes)} shapes / {len(ids)} ids -- "
            "aborting rather than writing an incomplete map"
        )
    if shapes.keys() != ids.keys():
        raise RuntimeError(f"Riding name mismatch between the two endpoints: {shapes.keys() ^ ids.keys()}")
    features = []
    for name, geometry in sorted(shapes.items()):
        rid = ids[name] or name
        features.append({
            "type": "Feature",
            "id": rid,
            "properties": {"id": rid, "name": name},
            "geometry": geometry,
        })
    if len({f["id"] for f in features}) != EXPECTED_RIDING_COUNT:
        raise RuntimeError("Riding ids are not unique")
    atomic_write_json(OUT_PATH, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {OUT_PATH} ({len(features)} ridings)")


if __name__ == "__main__":
    build_and_write_all()
