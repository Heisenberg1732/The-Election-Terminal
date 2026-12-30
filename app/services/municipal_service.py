"""Municipal map data: boundaries (built by app/geo/municipal_boundaries.py) and the results loaded into municipal_snapshots (see ingestion/load_municipal_results.py).

Nothing here estimates or fills a municipality: a municipality with no row has no results, and the API says how many of the state's municipalities have any.
"""
from __future__ import annotations

import json
import hashlib
from functools import lru_cache
from pathlib import Path

from sqlalchemy.orm import Session, joinedload
from sqlalchemy import select

from app.geo.municipal_boundaries import MUNICIPAL_STATES, district_path, state_path
from app.models.election import MunicipalSnapshot

POPULATION_PATH = Path(__file__).resolve().parents[2] / 'data/municipal_population.json'


# Municipalities that cover their whole county (each checked against the county outline): the county's result is theirs, for every
# election the county map has, so it is read from the county rows and never copied. municipality GEOID -> county FIPS.
WHOLE_COUNTY_UNITS = {
    "0501991208": "05019", "0508995011": "05089",                       # Caddo (Clark County), Marion County Township
    "3600508510": "36005", "3604710022": "36047", "3606144919": "36061", "3608160323": "36081", "3608570915": "36085",   # New York City's boroughs
    "4210160000": "42101",                                              # Philadelphia
    "5507850975": "55078",                                              # Menominee
}


def with_whole_county_units(db: Session, state_fips: str, race_id: int, snapshots: dict) -> dict:
    """`best_by_municipality` plus the county rows for the state's whole-county municipalities, wherever the county count is at least
    as large as any municipal one held (so the two maps never disagree because one of them stopped earlier)."""
    units = {geoid: county for geoid, county in WHOLE_COUNTY_UNITS.items() if county.startswith(state_fips)}
    if not units:
        return snapshots
    from app.services import race_calling_service
    by_county = race_calling_service.best_snapshots_by_county(db, race_id)
    out = dict(snapshots)
    for geoid, county in units.items():
        rows = by_county.get(county)
        if rows and sum(r.votes or 0 for r in rows) >= max(1, sum(r.votes or 0 for r in snapshots.get(geoid, []))):
            out[geoid] = list(rows)
    return out


def is_municipal_state(state_fips: str) -> bool:
    return state_fips in MUNICIPAL_STATES


@lru_cache(maxsize=64)
def _read(path: str, mtime_ns: int) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def display_names(features: list[dict]) -> dict[str, str]:
    """geoid -> the name shown on the map. The Census name ends in the municipality's type ("Atlantic City City", "Franklin Township", "Princeton Borough", "Colonie Town"); the place reads better without it.

    A city keeps a "City" that is part of its own name (Atlantic City); a type suffix (Township, Borough, Town, City, Village ...) comes back only where dropping it would make two places in one county read the same
    (a city and a township both called Washington), and a name still shared across counties carries its county."""
    short: dict[str, str] = {}
    for feature in features:
        props = feature["properties"]
        base, _, county = props["name"].partition(" (")
        kind = props.get("kind")
        word = {"city": " City", "township": " Township", "charter township": " Charter Township", "borough": " Borough", "town": " Town", "village": " Village", "municipality": " Municipality"}.get(kind)
        short[props["fips"]] = base[: -len(word)] if word and base.endswith(word) and len(base) > len(word) else base
    groups: dict[tuple[str, str], list[str]] = {}
    for feature in features:
        props = feature["properties"]
        groups.setdefault((props["county_fips"], short[props["fips"]]), []).append(props["fips"])
    clashing = {geoid for ids in groups.values() if len(ids) > 1 for geoid in ids}
    shown = {f["properties"]["fips"]: (f["properties"]["name"].partition(" (")[0] if f["properties"]["fips"] in clashing else short[f["properties"]["fips"]]) for f in features}
    across: dict[str, int] = {}
    for name in shown.values():
        across[name] = across.get(name, 0) + 1
    names = {}
    for feature in features:
        props = feature["properties"]
        name = shown[props["fips"]]
        names[props["fips"]] = f"{name} ({props['county_name']} County)" if across[name] > 1 and props.get("county_name") else name
    return names


def geometry(state_fips: str, district_geoid: str | None = None) -> dict | None:
    """The FeatureCollection of the state's municipalities (clipped to the district for a House view), or None when that file has not been built."""
    # The district id becomes part of a file name: only a four-digit district GEOID is ever looked up (anything else, e.g. "x/../../file", names no map).
    if district_geoid and not (len(district_geoid) == 4 and district_geoid.isascii() and district_geoid.isdigit()):
        return None
    path = district_path(state_fips, district_geoid) if district_geoid else state_path(state_fips)
    try:
        return _without_slivers(str(path), path.stat().st_mtime_ns) if district_geoid else _read(str(path), path.stat().st_mtime_ns)
    except OSError:
        return None


# A municipality clipped to a district can leave a hairline sliver along the district's edge (Winslow, NJ-02: seven points, 0.007 km2). d3 reads such a ring's orientation from float noise, decides it
# encloses the rest of the globe and fills the whole screen grey -- so pieces below this planar area (square degrees, about 0.016 km2) are never sent to a map.
MIN_PIECE_AREA = 2e-6


@lru_cache(maxsize=96)
def _without_slivers(path: str, mtime_ns: int) -> dict:
    return _drop_small_parts(_read(path, mtime_ns))


def _drop_small_parts(collection: dict) -> dict:
    from shapely.geometry import shape
    features = []
    for feature in collection['features']:
        geometry = feature.get('geometry')
        if geometry and geometry.get('type') == 'Polygon':
            parts = [geometry['coordinates']]
        elif geometry and geometry.get('type') == 'MultiPolygon':
            parts = list(geometry['coordinates'])
        else:
            features.append(feature)
            continue
        kept = [part for part in parts if shape({'type': 'Polygon', 'coordinates': part}).area >= MIN_PIECE_AREA]
        if not kept:
            continue
        if len(kept) == len(parts):
            features.append(feature)
        else:
            features.append({**feature, 'geometry': {'type': 'Polygon', 'coordinates': kept[0]} if len(kept) == 1 else {'type': 'MultiPolygon', 'coordinates': kept}})
    return {**collection, 'features': features}


def population(state_fips: str) -> dict:
    """Local cached Census figures; never make a network call in a map request."""
    try:
        data = _read(str(POPULATION_PATH), POPULATION_PATH.stat().st_mtime_ns)
    except (OSError, ValueError):
        return {'year': None, 'units': {}}
    state = data.get('states', {}).get(state_fips, {})
    return {'year': data.get('year'), 'source': data.get('source'), **state}


@lru_cache(maxsize=8)
def _unit_areas(path: str, mtime_ns: int) -> dict[str, float]:
    from shapely.geometry import shape
    return {f["properties"]["fips"]: shape(f["geometry"]).area for f in _read(path, mtime_ns)["features"]}


def piece_populations(state_fips: str, features: list[dict]) -> dict[str, dict] | None:
    """geoid -> the residents of each district's piece of a municipality, where the state's own Census blocks are held (data/municipal_blocks/, Kansas and Nebraska);
    None elsewhere. A whole municipality keeps its whole count; a cut one counts the blocks standing inside the piece."""
    import shapely
    from shapely.geometry import shape

    path = POPULATION_PATH.parent / "municipal_blocks" / f"{state_fips}.json"
    try:
        blocks = _read(str(path), path.stat().st_mtime_ns)
        whole = _unit_areas(str(state_path(state_fips)), state_path(state_fips).stat().st_mtime_ns)
    except (OSError, ValueError):
        return None
    out = {}
    for feature in features:
        geoid = feature["properties"]["fips"]
        points = blocks["units"].get(geoid)
        if points is None or not feature.get("geometry"):
            continue
        piece = shape(feature["geometry"])
        if points and piece.area < 0.995 * whole.get(geoid, float("inf")):
            inside = shapely.contains_xy(piece, [p[0] for p in points], [p[1] for p in points])
            points = [p for p, held in zip(points, inside) if held]
        out[geoid] = {"population": sum(p[2] for p in points), "year": blocks.get("year"), "kind": "census_count"}
    return out


@lru_cache(maxsize=4)
def _spatial_index(path: str, mtime_ns: int):
    from shapely.geometry import shape
    from shapely.strtree import STRtree
    collection = _read(path, mtime_ns)
    geoms = [shape(f['geometry']) for f in collection['features']]
    return collection, geoms, STRtree(geoms)


@lru_cache(maxsize=96)
def _clip(path: str, mtime_ns: int, polygon_json: str) -> dict:
    import shapely
    from shapely.geometry import shape, mapping
    from app.geo.display_geometry import _clockwise
    signature = hashlib.sha256(f'municipal-clip-v1:{path}:{mtime_ns}:{polygon_json}'.encode()).hexdigest()
    artifact = Path(path).parent / 'clips' / f'{signature}.json'
    try:
        return _read(str(artifact), artifact.stat().st_mtime_ns)
    except (OSError, ValueError):
        pass
    collection, geoms, index = _spatial_index(path, mtime_ns)
    district = shape(json.loads(polygon_json))
    features = []
    for i in sorted(index.query(district, predicate='intersects')):
        clipped = geoms[i].intersection(district)
        if clipped.geom_type == 'GeometryCollection':
            clipped = shapely.union_all([g for g in clipped.geoms if g.geom_type in {'Polygon', 'MultiPolygon'}])
        if clipped.is_empty or clipped.geom_type not in {'Polygon', 'MultiPolygon'} or clipped.area <= 1e-12:
            continue
        features.append({**collection['features'][i], 'geometry': mapping(_clockwise(clipped))})
    result = {**collection, 'features': features}
    try:
        from ingestion.atomic_write import atomic_write_json
        atomic_write_json(artifact, result)
    except OSError:
        pass
    return result


def clipped_geometry(state_fips: str, polygon: dict) -> dict:
    """Clip shapes only. Municipal vote rows already belong to their race."""
    path = state_path(state_fips)
    return _drop_small_parts(_clip(str(path), path.stat().st_mtime_ns, json.dumps(polygon, separators=(',', ':'))))


def best_by_municipality(db: Session, race_id: int) -> dict[str, list[MunicipalSnapshot]]:
    """Use one complete latest source batch per municipality, without mixing old candidate IDs."""
    # Select each municipality's source-batch tip in SQL. Historical batches
    # must not all be materialized merely to discard them in the loop below.
    keys = (select(MunicipalSnapshot.municipality_geoid)
            .where(MunicipalSnapshot.race_id == race_id).distinct().subquery())
    tip = (select(MunicipalSnapshot.id).where(MunicipalSnapshot.race_id == race_id,
            MunicipalSnapshot.municipality_geoid == keys.c.municipality_geoid)
           .order_by(MunicipalSnapshot.timestamp.desc(), MunicipalSnapshot.id.desc())
           .limit(1).correlate(keys).scalar_subquery())
    batches_sql = (select(MunicipalSnapshot.municipality_geoid, MunicipalSnapshot.timestamp, MunicipalSnapshot.source_name)
                   .where(MunicipalSnapshot.id.in_(select(tip).select_from(keys))).subquery())
    rows = (db.query(MunicipalSnapshot).options(joinedload(MunicipalSnapshot.candidate))
            .join(batches_sql, (MunicipalSnapshot.municipality_geoid == batches_sql.c.municipality_geoid)
                  & (MunicipalSnapshot.timestamp == batches_sql.c.timestamp)
                  & MunicipalSnapshot.source_name.is_not_distinct_from(batches_sql.c.source_name))
            .filter(MunicipalSnapshot.race_id == race_id)
            .order_by(MunicipalSnapshot.id.desc()).all())
    seen: set[tuple[str, int]] = set()
    batches: dict[str, tuple] = {}
    out: dict[str, list[MunicipalSnapshot]] = {}
    for row in rows:
        batch = (row.timestamp, row.source_name)
        if batches.setdefault(row.municipality_geoid, batch) != batch:
            continue
        key = (row.municipality_geoid, row.candidate_id)
        if key in seen:
            continue
        seen.add(key)
        out.setdefault(row.municipality_geoid, []).append(row)
    return out


def sources(db: Session, race_id: int) -> list[str]:
    names = {n for (n,) in db.query(MunicipalSnapshot.source_name).filter(MunicipalSnapshot.race_id == race_id).distinct() if n}
    return sorted(names)
