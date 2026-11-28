"""Cached, display-only stitching of tiny gaps along shared polygon borders.

Never edit result properties or source boundaries. Only enclosed, narrow gaps
bounded by multiple subdivisions are eligible; explicit polygon holes, known
world lakes, large voids and the outer coastline are preserved. Work is cached
by geometry bytes (not live vote values), on disk and in a bounded memory cache.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from functools import lru_cache
from pathlib import Path
import tempfile

import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.strtree import STRtree
from starlette.responses import JSONResponse

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data/boundaries/display_geometry"
VERSION = "shared-borders-v2-winding"
# Smaller than the independently simplified boundary tolerances used by the
# loaders. A long/wide lake or an unassigned district is not a border seam.
MAX_GAP_AREA = 0.0003
MAX_GAP_WIDTH = 0.002
MAX_GAP_PERIMETER = 0.25


def _polygons(geometry):
    if geometry.geom_type == "Polygon":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for child in geometry.geoms:
            yield from _polygons(child)


@lru_cache(maxsize=2)
def _water(path: str, mtime: int):
    del mtime
    try:
        data = json.loads(Path(path).read_bytes())
        polygons = [p for f in data.get("features", []) if f.get("geometry")
                    for p in _polygons(shape(f["geometry"]))]
        return STRtree(polygons)
    except (OSError, ValueError):
        return STRtree([])


def _water_stamp():
    path = ROOT / "app/static/data/world_lakes.geojson"
    return str(path), path.stat().st_mtime_ns if path.exists() else 0


def stitch_geometries(geometries, *, water=None):
    """Return polygons with bounded shared-border pinholes sewn to a neighbor.

    Input holes are protected even when another feature touches their shores.
    Gaps open to the sea/outside the coverage are never candidates. IDs and
    winding are retained; a stitch cannot overlap any existing subdivision.
    """
    result = list(geometries)
    indices = [i for i, g in enumerate(result) if g is not None and not g.is_empty
               and g.geom_type in ("Polygon", "MultiPolygon")]
    if len(indices) < 2:
        return result, 0
    polys = [result[i] for i in indices]
    if not all(g.is_valid for g in polys):
        # Invalid/overlapping source geometry needs a source-specific review;
        # don't silently reinterpret it as a different administrative area.
        return result, 0
    union = shapely.union_all(polys)
    holes = [Polygon(r) for p in _polygons(union) for r in p.interiors]
    candidates = [h for h in holes if 0 < h.area <= MAX_GAP_AREA
                  and h.length <= MAX_GAP_PERIMETER]
    if not candidates:
        return result, 0
    explicit = STRtree([Polygon(r) for g in polys for p in _polygons(g) for r in p.interiors])
    tree = STRtree(polys)
    additions = {}
    count = 0
    for hole in candidates:
        # Touching a shoreline at a point is OK; covering any of an existing
        # hole or a mapped lake is not. Keep all known water white.
        if any(hole.intersection(explicit.geometries[i]).area > 1e-14
               for i in explicit.query(hole, predicate="intersects")):
            continue
        if water is not None and any(hole.intersection(water.geometries[i]).area > 1e-14
                                     for i in water.query(hole, predicate="intersects")):
            continue
        if shapely.maximum_inscribed_circle(hole, tolerance=MAX_GAP_WIDTH / 20).length * 2 > MAX_GAP_WIDTH:
            continue
        neighbors = []
        for i in tree.query(hole, predicate="intersects"):
            length = hole.boundary.intersection(polys[i].boundary).length
            if length > 1e-9:
                neighbors.append((length, int(i)))
        if len(neighbors) < 2:
            continue
        if hole.area > min(polys[i].area for _, i in neighbors) * 0.02:
            continue
        # Stable for a stable feature order; the longest matching shore owns
        # the pinhole. The patch lies entirely outside every original fill.
        owner = max(neighbors, key=lambda pair: (pair[0], -pair[1]))[1]
        additions.setdefault(owner, []).append(hole)
        count += 1
    for owner, patches in additions.items():
        original = polys[owner]
        merged = shapely.union_all([original, *patches])
        clockwise = not next(_polygons(original)).exterior.is_ccw
        parts = [orient(p, sign=-1 if clockwise else 1) for p in _polygons(merged)]
        result[indices[owner]] = parts[0] if len(parts) == 1 else MultiPolygon(parts)
    return result, count


def simplify_coverage(geometries, tolerance, *, grid=None):
    """Simplify shared arcs together, preserving existing holes and islands.

    Overlapping source polygons are noded into non-overlapping faces first;
    each face keeps its original owners, including legitimate overlaps. This
    also lets imperfect sources be compressed without moving shared edges
    independently. Invalid individual polygons retain their source detail.
    """
    geometries = list(geometries)
    if not geometries:
        return geometries
    if shapely.coverage_is_valid(geometries):
        geometries = list(shapely.coverage_simplify(geometries, tolerance))
    elif all(g.is_valid and g.geom_type in ('Polygon', 'MultiPolygon') for g in geometries):
        lines = shapely.union_all([g.boundary for g in geometries])
        faces = list(shapely.get_parts(shapely.polygonize(shapely.get_parts(lines))))
        tree = STRtree(geometries)
        owners = [list(tree.query(face.representative_point(), predicate='covered_by')) for face in faces]
        # Empty faces are original gaps/lakes, not new administrative areas.
        occupied = [(face, ids) for face, ids in zip(faces, owners) if ids]
        if occupied:
            simplified = shapely.coverage_simplify([f for f, _ in occupied], tolerance)
            pieces = [[] for _ in geometries]
            for face, (_, ids) in zip(simplified, occupied):
                for owner in ids:
                    pieces[owner].append(face)
            geometries = [shapely.union_all(parts) if parts else original
                          for original, parts in zip(geometries, pieces)]
    if grid:
        geometries = list(shapely.set_precision(geometries, grid))
    return [_clockwise(g) for g in geometries]


def _clockwise(geometry):
    """Every exterior ring clockwise and every hole counter-clockwise, the winding d3 draws correctly. Polygons rebuilt from noded faces come back with either winding, and d3 reads a wrongly wound
    ring as "everything except this shape", which fills the whole map."""
    if geometry is None or geometry.is_empty:
        return geometry
    if geometry.geom_type == "Polygon":
        return orient(geometry, sign=-1.0)
    if geometry.geom_type == "MultiPolygon":
        return MultiPolygon([orient(part, sign=-1.0) for part in geometry.geoms])
    return geometry


def _atomic(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(body)
        staged.replace(path)
    finally:
        if staged:
            staged.unlink(missing_ok=True)


@lru_cache(maxsize=4)
def _prepared_geometry(source: str, water_stamp):
    signature = hashlib.sha256((VERSION + repr(water_stamp) + source).encode()).hexdigest()
    path = CACHE / (signature + ".json")
    try:
        cached = json.loads(path.read_bytes())
        return cached["geometries"], cached["stitched"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    document = json.loads(source)
    shapes = [shape(g) if g else None for g in document]
    geometries, _ = stitch_geometries(shapes, water=_water(*water_stamp))
    # Every polygon leaves wound the way d3 draws it (see _clockwise): a source or a stitched result with a counter-clockwise exterior would otherwise fill the whole map.
    changed, output = 0, []
    for original, source_shape, geometry in zip(document, shapes, geometries):
        wound = _clockwise(geometry) if geometry is not None else None
        if wound is None or (source_shape is not None and wound.equals_exact(source_shape, 0)):
            output.append(original)
        else:
            output.append(mapping(wound))
            changed += 1
    count = changed
    output = output if count else None
    try:
        _atomic(path, json.dumps({"geometries": output, "stitched": count}, separators=(",", ":")).encode())
    except OSError:
        pass  # read-only deployments still get a bounded process cache
    return output, count


def prepare_collection(document):
    if not isinstance(document, dict) or document.get("type") != "FeatureCollection":
        return document
    features = document.get("features")
    if not isinstance(features, list) or not all(isinstance(f, dict) for f in features):
        return document
    source = json.dumps([f.get("geometry") for f in features], separators=(",", ":"))
    geometries, count = _prepared_geometry(source, _water_stamp())
    if not count:
        return document
    return {**document, "features": [{**f, "geometry": g} for f, g in zip(features, geometries)]}


class GeometryJSONResponse(JSONResponse):
    """All map API paths, including both years and every subdivision mode."""
    def render(self, content):
        return super().render(prepare_collection(content))


@lru_cache(maxsize=192)
def _prepared_file(path: str, mtime: int, size: int, water_stamp):
    del mtime, size
    original = Path(path)
    raw = original.read_bytes()
    source_digest = hashlib.sha256((VERSION + repr(water_stamp)).encode() + raw).hexdigest()
    index = CACHE / ('file-' + source_digest + '.json')
    try:
        record = json.loads(index.read_bytes())
        if record['file'] is None:
            return None
        target = CACHE / record['file']
        if target.parent == CACHE and target.is_file() and target.with_suffix('.geojson.gz').is_file():
            return target, record['digest']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    document = json.loads(raw)
    prepared = prepare_collection(document)
    if prepared is document:
        try:
            _atomic(index, b'{"file":null}')
        except OSError:
            pass
        return None
    body = json.dumps(prepared, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hashlib.sha256((VERSION + repr(water_stamp)).encode() + body).hexdigest()
    target = CACHE / (digest + ".geojson")
    if not target.exists():
        _atomic(target, body)
    if not target.with_suffix('.geojson.gz').exists():
        _atomic(target.with_suffix(".geojson.gz"), gzip.compress(body, compresslevel=4, mtime=0))
    _atomic(index, json.dumps({'file': target.name, 'digest': digest}).encode())
    return target, digest


def prepared_file(path):
    """Resolve a static map to its display derivative; never rewrite its source."""
    stat = path.stat()
    return _prepared_file(str(path), stat.st_mtime_ns, stat.st_size, _water_stamp())
