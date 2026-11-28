"""Adds intermediate vertices along long east-west (constant-latitude) edges
of a GeoJSON file so they render as straight lines.

Why: d3.geoPath draws every polygon edge as a GREAT-CIRCLE arc between its
two endpoints, not as a line of constant latitude. A parallel is only a
great circle at the equator, so a long edge that real-world surveying made
run along a parallel -- the US/Canada border along 49N is one single
27.6-degree edge from Washington to Minnesota in the world-country files --
is drawn bowed poleward. Measured (Mercator, d3 v7): that one edge peaks at
49.82N, about 0.8 degrees (~90 km) north of the real 49N line, and the
bowing is visibly curved on the world map. Meridians ARE great circles, so
north-south edges are unaffected.

The fix is to subdivide such an edge into short hops (STEP_DEG of
longitude): each hop is then short enough that its great-circle arc and the
parallel differ by a sub-pixel amount, and the stitched line is straight in
Mercator. Latitude is linearly interpolated between the two endpoints'
real latitudes (they're equal within EDGE_LAT_TOL for a true parallel
edge), so no vertex is invented off the real line.

Deterministic from the two endpoints alone, so both countries/provinces
sharing an edge get identical vertices and no sliver gap opens between them.
Only edges with |dlat| <= EDGE_LAT_TOL and |dlon| > MIN_EDGE_DEG are
touched; every other vertex is left exactly as it was.

    python -m ingestion.densify_parallel_edges FILE.geojson [FILE2 ...]            # dry run
    python -m ingestion.densify_parallel_edges --write FILE.geojson [FILE2 ...]    # rewrite in place
    --only-ids USA,CAN   restrict to features with these ids (world files)
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

STEP_DEG = 0.5
MIN_EDGE_DEG = 0.75
EDGE_LAT_TOL = 0.03


def densify_ring(ring: list[list[float]]) -> tuple[list[list[float]], int]:
    out: list[list[float]] = []
    added = 0
    for i, pt in enumerate(ring):
        out.append(pt)
        if i == len(ring) - 1:
            break
        nxt = ring[i + 1]
        dlon = nxt[0] - pt[0]
        if abs(nxt[1] - pt[1]) <= EDGE_LAT_TOL and abs(dlon) > MIN_EDGE_DEG and abs(dlon) < 180:
            n = int(math.ceil(abs(dlon) / STEP_DEG))
            for k in range(1, n):
                t = k / n
                out.append([round(pt[0] + dlon * t, 6), round(pt[1] + (nxt[1] - pt[1]) * t, 6)] + pt[2:])
            added += n - 1
    return out, added


def densify_geometry(geom: dict) -> int:
    added = 0
    if geom["type"] == "Polygon":
        polys = [geom["coordinates"]]
    elif geom["type"] == "MultiPolygon":
        polys = geom["coordinates"]
    else:
        return 0
    for poly in polys:
        for ri, ring in enumerate(poly):
            new_ring, n = densify_ring(ring)
            poly[ri] = new_ring
            added += n
    return added


def process(path: Path, write: bool, only_ids: set[str] | None) -> int:
    raw = path.read_text(encoding="utf-8")
    gj = json.loads(raw)
    features = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
    total = 0
    per_feature: dict[str, int] = {}
    for f in features:
        fid = str(f.get("id") or (f.get("properties") or {}).get("name") or "?")
        if only_ids is not None and fid not in only_ids:
            continue
        n = densify_geometry(f["geometry"])
        if n:
            per_feature[fid] = n
            total += n
    top = sorted(per_feature.items(), key=lambda kv: -kv[1])[:8]
    print(f"{path.name}: +{total} vertices on {len(per_feature)} feature(s) {top}")
    if write and total:
        path.write_text(json.dumps(gj, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--only-ids", default=None, help="comma-separated feature ids to touch")
    args = ap.parse_args()
    only = set(args.only_ids.split(",")) if args.only_ids else None
    for p in args.files:
        process(p, args.write, only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
