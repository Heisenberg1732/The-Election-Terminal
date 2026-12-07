"""Guards the US/Canada border (and the Canada maps' parallel-aligned edges)
against the d3 great-circle bowing described in
ingestion/densify_parallel_edges.py: a long east-west edge with only its two
endpoints is drawn as a curve, not a straight line, so no such edge may
exist in the files that draw it."""
import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
MAX_EDGE_DEG = 0.75 + 0.5  # densify's MIN_EDGE_DEG, plus one step of slack
LAT_TOL = 0.03


def _rings(geom):
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    for poly in polys:
        yield from poly


def _long_parallel_edges(features):
    bad = []
    for f in features:
        for ring in _rings(f["geometry"]):
            for a, b in zip(ring, ring[1:]):
                if abs(a[1] - b[1]) <= LAT_TOL and MAX_EDGE_DEG < abs(b[0] - a[0]) < 180:
                    bad.append((f.get("id") or f["properties"].get("name"), a, b))
    return bad


@pytest.mark.parametrize("name", ["world_countries.geojson", "world_countries_detailed.geojson"])
def test_us_and_canada_have_no_long_unsubdivided_parallel_edges(name):
    gj = json.loads((DATA / name).read_text(encoding="utf-8"))
    feats = [f for f in gj["features"] if f.get("id") in ("USA", "CAN")]
    assert len(feats) == 2
    assert _long_parallel_edges(feats) == []


@pytest.mark.parametrize("name", ["canada_provinces.geojson", "bc_ridings.geojson"])
def test_canada_maps_have_no_long_unsubdivided_parallel_edges(name):
    gj = json.loads((DATA / name).read_text(encoding="utf-8"))
    assert _long_parallel_edges(gj["features"]) == []


def test_angola_provinces_have_no_long_unsubdivided_parallel_edges():
    gj = json.loads((DATA / "angola_provinces.geojson").read_text(encoding="utf-8"))
    assert _long_parallel_edges(gj["features"]) == []


def test_the_49th_parallel_is_identical_on_both_sides_of_the_world_border():
    gj = json.loads((DATA / "world_countries.geojson").read_text(encoding="utf-8"))
    by_id = {f["id"]: f for f in gj["features"]}

    def run(fid):
        pts = [
            (round(lon, 4), round(lat, 3))
            for ring in _rings(by_id[fid]["geometry"]) for lon, lat in ring
            if abs(lat - 48.993) < 0.02 and -122.76 <= lon <= -95.17
        ]
        return sorted(set(pts))

    usa, can = run("USA"), run("CAN")
    assert len(usa) > 40  # subdivided, not just two endpoints
    assert usa == can  # no sliver gap between the two countries
