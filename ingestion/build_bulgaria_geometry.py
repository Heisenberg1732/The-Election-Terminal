"""Builds Bulgaria's map geometry: app/static/data/bulgaria_units.geojson (the 264 municipalities outside the capital plus Sofia's 24
districts), bulgaria_mmcs.geojson (the 31 multi-member constituencies) and bulgaria_country.geojson (the outline).

Shapes: OpenStreetMap's 265 municipalities (admin_level 5 relations, via Overpass; ODbL) for everything outside Sofia city, and its 24
Sofia districts (admin_level 6 relations inside the capital) for the capital, which the election splits into three constituencies made
of whole districts. (geoBoundaries' 2019 municipality layer was tried first and rejected: it lacks Sarnitsa and draws Sopot and
Chelopech as enclaves.) The raw Overpass answers are cached in data/bg_cik/ because the municipality query is ~50 MB.

The election's own units are tied to those shapes by where the polling stations are, not by name: every section of the CIK export
(ingestion/fetch_bulgaria_cik.py) has coordinates, and a unit's shape is the polygon that holds most of its stations. The build aborts
unless every municipality / district gets exactly one shape. A constituency's shape is the union of its units.

Usage: python -m ingestion.build_bulgaria_geometry
"""
from __future__ import annotations

import collections
import json
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import MultiPolygon, Point, Polygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.strtree import STRtree

from app.services import bulgaria_client as client
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
OVERPASS = "https://overpass-api.de/api/interpreter"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
SOFIA_QUERY = '[out:json][timeout:180];rel["boundary"="administrative"]["admin_level"="6"](42.5,23.1,42.9,23.6);out geom;'
MUNI_QUERY = '[out:json][timeout:900];area["ISO3166-1"="BG"]["admin_level"="2"]->.bg;rel(area.bg)["boundary"="administrative"]["admin_level"="5"];out geom;'
SIMPLIFY = 0.0008   # degrees (~80 m)
GRID = 1e-4


def close_gaps(geom):
    """Closes hairline gaps between neighbouring units, then re-simplifies the rounded corners the closing adds."""
    return geom.buffer(0.0006, resolution=2).buffer(-0.0006, resolution=2).simplify(SIMPLIFY, preserve_topology=True)


def clockwise(geom):
    polys = [geom] if isinstance(geom, Polygon) else [g for g in geom.geoms if isinstance(g, Polygon)]
    return MultiPolygon([orient(p, sign=-1.0) for p in polys if not p.is_empty])


def relation_polygon(rel: dict):
    """A relation's area from its outer and inner member ways (ways are joined end to end; inner rings are cut out)."""
    def rings(role):
        lines = [shapely.LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in rel.get("members", [])
                 if m.get("type") == "way" and m.get("role") == role and len(m.get("geometry") or []) > 1]
        if not lines:
            return None
        polys = shapely.polygonize([shapely.line_merge(shapely.union_all(lines))])
        return shapely.union_all(list(polys.geoms)) if len(polys.geoms) else None
    outer, inner = rings("outer"), rings("inner")
    if outer is None or outer.is_empty:
        return None
    poly = outer.buffer(0)
    return poly.difference(inner.buffer(0)) if inner is not None and not inner.is_empty else poly


def overpass(query: str, cache: Path) -> list[dict]:
    """The elements of an Overpass answer, cached on disk (the municipality answer is ~50 MB)."""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))["elements"]
    for attempt in range(10):
        resp = requests.post(OVERPASS, data={"data": query}, headers=HEADERS, timeout=1000)
        if resp.status_code == 200 and resp.text.startswith("{"):
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(resp.text, encoding="utf-8")
            return resp.json()["elements"]
        time.sleep(10 * (attempt + 1))
    raise RuntimeError("Overpass did not answer; keeping the existing geometry files")


def shapes_from(elements: list[dict]) -> list[tuple[str, object]]:
    out = []
    for rel in elements:
        poly = relation_polygon(rel)
        if poly is not None and not poly.is_empty:
            out.append((rel["tags"].get("name:en") or rel["tags"].get("name", ""), poly))
    return out


def assign(units_points: dict[str, list[Point]], shapes: dict[str, object], min_share: float = 0.0) -> dict[str, str]:
    """{unit key: shape key}: the shape holding most of the unit's polling stations."""
    names = list(shapes)
    tree = STRtree([shapes[n] for n in names])
    chosen = {}
    for unit, pts in units_points.items():
        counts = collections.Counter()
        for pt in pts:
            for i in tree.query(pt, predicate="within"):
                counts[names[i]] += 1
        if counts:
            best, n = counts.most_common(1)[0]
            if n / len(pts) >= min_share:
                chosen[unit] = best
    return chosen


def main() -> None:
    secs = [s for s in client.sections() if not s.abroad and s.lon is not None]
    points: dict[str, list[Point]] = collections.defaultdict(list)
    for s in secs:
        points[s.unit].append(Point(s.lon, s.lat))

    cik_cache = client.CACHE
    muni = shapes_from(overpass(MUNI_QUERY, cik_cache / "osm_municipalities.json"))
    muni_shapes = {str(i): poly for i, (_n, poly) in enumerate(muni)}
    muni_names = {str(i): name for i, (name, _p) in enumerate(muni)}

    # Municipalities: every non-Sofia unit takes the municipality shape holding most of its stations.
    non_sofia = {u: p for u, p in points.items() if len(u) == 4 and u[:2] not in client.SOFIA_MMCS}
    sofia_units = {u: p for u, p in points.items() if len(u) == 6}
    chosen = assign(non_sofia, muni_shapes)
    missing = set(non_sofia) - set(chosen)
    if missing:
        raise RuntimeError(f"no municipality shape for units {sorted(missing)}")
    dupes = [s for s, n in collections.Counter(chosen.values()).items() if n > 1]
    if dupes:
        raise RuntimeError(f"two units share one municipality shape: {[muni_names[d] for d in dupes]}")

    # The capital: the districts, tied to the district codes by their stations.
    districts = shapes_from(overpass(SOFIA_QUERY, cik_cache / "osm_sofia_districts.json"))
    candidates = {str(i): poly for i, (_name, poly) in enumerate(districts)}
    cand_names = {str(i): name for i, (name, _poly) in enumerate(districts)}
    by_code = assign(sofia_units, candidates, min_share=0.8)
    if len(by_code) != 24 or len(set(by_code.values())) != 24:
        raise RuntimeError(f"expected 24 Sofia districts, found {len(by_code)} (distinct shapes {len(set(by_code.values()))})")

    shapes_out: dict[str, tuple[str, object]] = {}   # unit key -> (name, geometry)
    for unit, key in chosen.items():
        shapes_out[unit] = (muni_names[key], muni_shapes[key])
    for unit, key in by_code.items():
        shapes_out[unit] = (cand_names[key], candidates[key])

    keys = sorted(shapes_out)
    simplified = dict(zip(keys, shapely.coverage_simplify([shapes_out[k][1] for k in keys], SIMPLIFY)))
    unit_features, by_mmc = [], collections.defaultdict(list)
    for key in keys:
        geom = clockwise(shapely.set_precision(simplified[key], GRID))
        by_mmc[key[:2]].append(geom)
        unit_features.append({"type": "Feature", "id": key, "properties": {"name": shapes_out[key][0], "mmc": key[:2]}, "geometry": mapping(geom)})
    mmc_features = []
    for mmc in sorted(by_mmc):
        union = close_gaps(shapely.union_all(by_mmc[mmc]))
        mmc_features.append({"type": "Feature", "id": mmc, "properties": {}, "geometry": mapping(clockwise(shapely.set_precision(union, GRID)))})
    country = clockwise(shapely.set_precision(close_gaps(shapely.union_all([g for gs in by_mmc.values() for g in gs])), GRID))
    if len(mmc_features) != 31:
        raise RuntimeError(f"expected 31 constituencies, built {len(mmc_features)}")
    for f in unit_features + mmc_features:
        assert shape(f["geometry"]).is_valid
    atomic_write_json(DATA / "bulgaria_units.geojson", {"type": "FeatureCollection", "features": unit_features})
    atomic_write_json(DATA / "bulgaria_mmcs.geojson", {"type": "FeatureCollection", "features": mmc_features})
    atomic_write_json(DATA / "bulgaria_country.geojson", {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "BGR", "properties": {"name": "Bulgaria"}, "geometry": mapping(country)}]})
    print(f"Wrote {len(unit_features)} units, {len(mmc_features)} constituencies")


if __name__ == "__main__":
    main()
