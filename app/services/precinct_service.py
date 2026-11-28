"""Precinct map data: boundaries (built by app/geo/precinct_boundaries.py) and the results loaded into precinct_snapshots (see ingestion/load_precinct_results.py).

Nothing here estimates or fills a precinct: a precinct with no row has no results, and the API says how many of the state's precincts have any.
"""
from __future__ import annotations

import json
import hashlib
from functools import lru_cache
from pathlib import Path

from shapely.geometry import shape
from shapely.prepared import prep
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.geo.precinct_boundaries import PRECINCT_STATES, state_path
from app.models.election import PrecinctSnapshot


def is_precinct_state(state_fips: str) -> bool:
    return state_fips in PRECINCT_STATES and state_path(state_fips).exists()


@lru_cache(maxsize=8)
def _read(path: str, mtime_ns: int) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def geometry(state_fips: str, election_year: int | None = None) -> dict | None:
    """The FeatureCollection of the state's precincts, or None when that file has not been built."""
    path = state_path(state_fips) if election_year is None else state_path(state_fips, election_year=election_year)
    try:
        return _read(str(path), path.stat().st_mtime_ns)
    except OSError:
        return None


@lru_cache(maxsize=64)
def _district_ids(state_fips: str, district_geoid: str, mtime_ns: int) -> frozenset[str]:
    from app.geo import load_boundaries as lb

    districts = lb.load_districts(state_fips=state_fips)
    district_geom = districts[districts["GEOID"] == district_geoid].geometry.iloc[0]
    prepared = prep(district_geom)
    collection = geometry(state_fips) or {"features": []}
    ids = set()
    for feature in collection["features"]:
        point = shape(feature["geometry"]).representative_point()          # a precinct belongs to the district its interior lies in (precincts nest inside districts)
        if prepared.contains(point):
            ids.add(feature["properties"]["fips"])
    return frozenset(ids)


def district_geometry(state_fips: str, district_geoid: str, election_year: int | None = None) -> dict | None:
    path = state_path(state_fips) if election_year is None else state_path(state_fips, election_year=election_year)
    artifact = None
    if path.name == "05_2026.json" and path.exists():
        # Resolve the prebuilt district directly: reopening congressional
        # shapefiles just to rediscover a cached clip delays the first click.
        signature = hashlib.sha256(f"native-congress-v1:{path}:{path.stat().st_mtime_ns}:{district_geoid}".encode()).hexdigest()
        artifact = path.parent / "clips" / f"congress-{signature}.json"
        try:
            return _read(str(artifact), artifact.stat().st_mtime_ns)
        except (OSError, ValueError):
            pass
    collection = geometry(state_fips, election_year)
    if collection is None:
        return None
    if collection.get("meta", {}).get("election_year") == 2026:
        from app.geo import load_boundaries as lb
        districts = lb.load_districts(state_fips=state_fips).to_crs(epsg=4326)
        rows = districts[districts["GEOID"] == district_geoid]
        if rows.empty:
            raise ValueError("Unknown congressional district")
        clipped = clipped_geometry(state_fips, rows.geometry.iloc[0].__geo_interface__, election_year)
        if artifact is not None:
            try:
                from ingestion.atomic_write import atomic_write_json
                atomic_write_json(artifact, clipped)
            except OSError:
                pass
        return clipped
    ids = _district_ids(state_fips, district_geoid, state_path(state_fips).stat().st_mtime_ns)
    return {"type": "FeatureCollection", "features": [f for f in collection["features"] if f["properties"]["fips"] in ids]}


@lru_cache(maxsize=4)
def _spatial_index(path: str, mtime_ns: int):
    from shapely.strtree import STRtree
    collection = _read(path, mtime_ns)
    geoms = [shape(f["geometry"]) for f in collection["features"]]
    return collection, geoms, STRtree(geoms)


@lru_cache(maxsize=160)
def _clip(path: str, mtime_ns: int, polygon_json: str) -> dict:
    import shapely
    from shapely.geometry import mapping
    from app.geo.display_geometry import _clockwise

    # Retain prepared clips across server restarts. Loading an entire state's
    # polygons and intersecting them should not block the first district click.
    signature = hashlib.sha256(f"precinct-clip-v1:{path}:{mtime_ns}:{polygon_json}".encode()).hexdigest()
    artifact = Path(path).parent / "clips" / f"{signature}.json"
    try:
        return json.loads(artifact.read_bytes())
    except (OSError, ValueError):
        pass
    collection, geoms, index = _spatial_index(path, mtime_ns)
    district = shape(json.loads(polygon_json))
    features = []
    for i in sorted(index.query(district, predicate="intersects")):
        clipped = geoms[i].intersection(district)
        if clipped.geom_type == "GeometryCollection":
            clipped = shapely.union_all([p for p in clipped.geoms if p.geom_type in {"Polygon", "MultiPolygon"}])
        if clipped.is_empty or clipped.geom_type not in {"Polygon", "MultiPolygon"} or clipped.area <= 1e-12:
            continue
        # Geometry is clipped, votes are not allocated or estimated by area.
        features.append({**collection["features"][i], "geometry": mapping(_clockwise(clipped))})
    result = {**collection, "features": features}
    try:
        from ingestion.atomic_write import atomic_write_json
        atomic_write_json(artifact, result)
    except OSError:
        pass  # A read-only deployment still serves its in-memory clip.
    return result


def clipped_geometry(state_fips: str, polygon: dict, election_year: int | None = None) -> dict:
    path = state_path(state_fips) if election_year is None else state_path(state_fips, election_year=election_year)
    return _clip(str(path), path.stat().st_mtime_ns, json.dumps(polygon, separators=(",", ":")))


def best_by_precinct(db: Session, race_id: int) -> dict[str, list[PrecinctSnapshot]]:
    """One complete latest source batch per precinct, without mixing old candidate IDs (the same selection municipal_service uses)."""
    keys = select(PrecinctSnapshot.precinct_geoid).where(PrecinctSnapshot.race_id == race_id).distinct().subquery()
    tip = (select(PrecinctSnapshot.id).where(PrecinctSnapshot.race_id == race_id, PrecinctSnapshot.precinct_geoid == keys.c.precinct_geoid)
           .order_by(PrecinctSnapshot.timestamp.desc(), PrecinctSnapshot.id.desc()).limit(1).correlate(keys).scalar_subquery())
    batches_sql = (select(PrecinctSnapshot.precinct_geoid, PrecinctSnapshot.timestamp, PrecinctSnapshot.source_name)
                   .where(PrecinctSnapshot.id.in_(select(tip).select_from(keys))).subquery())
    rows = (db.query(PrecinctSnapshot).options(joinedload(PrecinctSnapshot.candidate))
            .join(batches_sql, (PrecinctSnapshot.precinct_geoid == batches_sql.c.precinct_geoid)
                  & (PrecinctSnapshot.timestamp == batches_sql.c.timestamp)
                  & PrecinctSnapshot.source_name.is_not_distinct_from(batches_sql.c.source_name))
            .filter(PrecinctSnapshot.race_id == race_id).order_by(PrecinctSnapshot.id.desc()).all())
    seen: set[tuple[str, int]] = set()
    batches: dict[str, tuple] = {}
    out: dict[str, list[PrecinctSnapshot]] = {}
    for row in rows:
        batch = (row.timestamp, row.source_name)
        if batches.setdefault(row.precinct_geoid, batch) != batch:
            continue
        key = (row.precinct_geoid, row.candidate_id)
        if key in seen:
            continue
        seen.add(key)
        out.setdefault(row.precinct_geoid, []).append(row)
    return out
