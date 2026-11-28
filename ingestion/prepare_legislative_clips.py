"""Prepares every legislative district's county (town) clip ahead of time.

Opening a legislative district shows its counties cut down to the part inside the district. That clip is
expensive the first time (loading the state's county frame, intersecting), so it is computed here, once,
and stored as one small JSON per district under data/clip_cache/legislative/<state>_<chamber>/<district>.json
-- tagged with the boundary version + clip algorithm version (routes_state_legislative.clip_artifact_key), so
a boundary or algorithm change makes stored files stale and they are recomputed. The server reads these
files on the request path (no GeoPandas work) and only falls back to a live clip, persisted for next time,
for a district nobody prepared. Failures are reported and skipped, never stored.

Usage: python -m ingestion.prepare_legislative_clips [--states 24,48] [--force]
"""
from __future__ import annotations

import argparse
import json
import time

from app.api import routes_state_legislative as sl
from ingestion.atomic_write import atomic_write_json


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--states", default="", help="comma list of state FIPS (default: all)")
    ap.add_argument("--force", action="store_true", help="recompute even if a current artifact exists")
    args = ap.parse_args()
    only = {x for x in args.states.split(",") if x}
    key = sl.clip_artifact_key()
    done = skipped = failed = 0
    started = time.time()
    for st in sl._manifest()["states"]:
        if only and st["fips"] not in only:
            continue
        for ch in st["chambers"]:
            fc = sl._geojson(st["fips"], ch["key"])
            if fc is None:
                continue
            for f in fc["features"]:
                path = sl._clip_path(st["fips"], ch["key"], f["id"])
                if not args.force:
                    try:
                        if json.loads(path.read_text(encoding="utf-8")).get("key") == key:
                            skipped += 1
                            continue
                    except (OSError, ValueError):
                        pass
                try:
                    features = sl.compute_county_clip(st["fips"], f["geometry"])
                    path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write_json(path, {"key": key, "features": features})
                    done += 1
                except Exception as e:  # one bad district must not stop the run; it is retried next time
                    failed += 1
                    print(f"FAILED {st['abbr']} {ch['key']} {f['id']}: {e}")
            print(f"{st['abbr']} {ch['key']}: ok ({done} prepared, {skipped} current, {failed} failed, {time.time() - started:.0f}s)")
    print(f"prepared {done}, already current {skipped}, failed {failed}")


if __name__ == "__main__":
    main()
