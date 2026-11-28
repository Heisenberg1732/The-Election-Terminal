"""Rebuilds app/static/data/russia_districts.geojson so each single-mandate district follows its real composition in Federal Law
107-FZ (23 May 2025, the scheme used for the 2026 State Duma election) instead of a fabricated area-bisection.

Inputs (all cached under data/ru_law/):
  * the law's appendix (garant_appendix.html, parsed by russia_law_districts.py): each district's municipal composition;
  * the municipal-raion / city shapes of every federal subject (raions/<region_id>.geojson, OSM-derived, the same files
    build_russia_duma_results.py draws district subdivisions from);
  * the 2016-scheme district shapes already matched by name (districts_before_law_rebuild.geojson, official GIS-Lab/CEC shapefile).

A region is rebuilt when it has a district that was fabricated (no shape) or whose 2016 shape contradicts the law (a municipality
the law puts in the district lies outside it). For each such region:
  1. every municipality the law gives to a district whole is that district's exact area (union of the municipality shapes);
  2. a municipality shared between districts (a city or raion split by intra-city districts / settlements) is divided: where a
     district's consistent 2016 shape covers part of it, that part is used; the rest is split by area among the districts that still
     need a share. These splits are approximate -- the law describes them by settlements / streets / precincts, which no public
     boundary file covers -- and the district is flagged "approximate": true;
  3. small gaps/overlaps between the independently-sourced shapes are closed (a gap goes to the neighbouring district it shares the
     longest border with), so the region is covered exactly once.
A region whose composition cannot be resolved to shapes (Moscow and St Petersburg list hundreds of municipal okrugs) keeps its existing
shapes. Each feature gets `boundary`: "law" (whole municipalities only), "law-split" (shared municipalities divided as above),
"2016" (official 2016 shape kept) or "fabricated" (still the old area-bisection).

Usage: python -m ingestion.rebuild_russia_districts_from_law
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry import box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from ingestion import russia_law_districts as law
from ingestion.atomic_write import atomic_write_json
from ingestion.build_russia_duma_results import _clean_polygon

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
LAW_DIR = ROOT / "data" / "ru_law"
BEFORE = LAW_DIR / "districts_before_law_rebuild.geojson"
RAION_DIR = LAW_DIR / "raions"
SIMPLIFY = 0.004

PRE = ["городской округ город-герой ", "городской округ город-курорт ", "городской округ зато город ", "городской округ зато ",
       "городской округ город ", "городской округ ", "муниципальный район ", "муниципальный округ город-курорт ",
       "муниципальный округ город ", "муниципальный округ ", "город-курорт ", "город-герой ", "город ", "зато ", "поселок ",
       "посёлок ", "федеральная территория ", "район "]
SUF = [" муниципальный район", " муниципальный округ", " городской округ", " район", " округ"]


def stem(name: str) -> str:
    s = name.strip().lower().replace("ё", "е").replace('"', "").replace("«", "").replace("»", "").strip()
    for p in PRE:
        p = p.replace("ё", "е")
        if s.startswith(p):
            s = s[len(p):]
            break
    for p in SUF:
        if s.endswith(p):
            s = s[: -len(p)]
    return re.sub(r"\s+", " ", s).strip(" -\"«»")


def weighted_split(geom, weights: list[float]) -> list:
    """Splits `geom` into len(weights) non-overlapping pieces with areas proportional to the weights (recursive guillotine cut)."""
    geom = _clean_polygon(geom)
    if len(weights) <= 1:
        return [geom]
    half = len(weights) // 2
    w1, w2 = sum(weights[:half]), sum(weights[half:])
    minx, miny, maxx, maxy = geom.bounds
    horizontal = (maxx - minx) >= (maxy - miny)
    target = geom.area * w1 / (w1 + w2)
    lo, hi = (minx, maxx) if horizontal else (miny, maxy)
    for _ in range(40):
        mid = (lo + hi) / 2
        left_box = box(minx - 1, miny - 1, mid, maxy + 1) if horizontal else box(minx - 1, miny - 1, maxx + 1, mid)
        if _clean_polygon(geom.intersection(left_box)).area < target:
            lo = mid
        else:
            hi = mid
    mid = (lo + hi) / 2
    if horizontal:
        lb, rb = box(minx - 1, miny - 1, mid, maxy + 1), box(mid, miny - 1, maxx + 1, maxy + 1)
    else:
        lb, rb = box(minx - 1, miny - 1, maxx + 1, mid), box(minx - 1, mid, maxx + 1, maxy + 1)
    return weighted_split(geom.intersection(lb), weights[:half]) + weighted_split(geom.intersection(rb), weights[half:])


def wind_for_d3(geom):
    """A valid MultiPolygon with clockwise exteriors (d3 reads the opposite winding as 'everything outside', which fills the whole map)."""
    geom = _clean_polygon(geom)
    polys = [geom] if isinstance(geom, Polygon) else list(getattr(geom, "geoms", []))
    return MultiPolygon([orient(p, sign=-1.0) for p in polys if not p.is_empty])


def load_region_polys() -> dict:
    g = json.loads((DATA / "russia_regions.geojson").read_text(encoding="utf-8"))
    return {f["id"]: _clean_polygon(shape(f["geometry"])) for f in g["features"]}


_raion_cache: dict[str, dict] = {}


def raions(rid: str) -> dict:
    if rid not in _raion_cache:
        g = json.loads((RAION_DIR / f"{rid}.geojson").read_text(encoding="utf-8"))
        m = collections.defaultdict(list)
        for f in g["features"]:
            n = (f["properties"].get("district") or f["properties"].get("name") or "")
            if n:
                m[stem(n)].append(shape(f["geometry"]))
        _raion_cache[rid] = {k: _clean_polygon(unary_union(v)) for k, v in m.items()}
    return _raion_cache[rid]


def hint_is_consistent(number: int, shp, ld: law.LawDistrict, rm: dict) -> bool:
    """A 2016 shape is trusted as a hint when the municipalities the law gives this district whole lie (mostly) inside it."""
    covs = []
    for item in ld.items:
        if item in ld.parts:
            continue
        p = rm.get(stem(item))
        if p is not None and p.area > 0:
            covs.append(p.intersection(shp).area / p.area)
    return all(c >= 0.7 for c in covs)


def nearest_key(geom, pool: dict):
    c = geom.representative_point()
    return min(pool, key=lambda k: pool[k].distance(c))


def rebuild_region(rid: str, districts: list[law.LawDistrict], hints: dict, region_poly) -> tuple[dict, dict] | None:
    rm = raions(rid)
    whole: dict[int, list] = {d.number: [] for d in districts}
    unresolved: dict[int, list] = {d.number: [] for d in districts}
    claims: dict[str, list] = collections.defaultdict(list)
    for d in districts:
        if not d.items and len(districts) == 1:
            whole[d.number].append(region_poly)       # the region is a single district: the whole region
        for item in d.items:
            s = stem(item)
            if item in d.parts:
                claims[s].append((d.number, len(d.parts[item]) or 1, item))
            elif s in rm:
                whole[d.number].append(rm[s])
            elif not d.parts:
                unresolved[d.number].append(item)
            # (an unresolved line in a district that takes parts of a municipality is most likely one of that municipality's
            # settlements, which the flat text of the law lists like a top-level item: it is covered by the municipality's share)
    wanted = sum(len(d.items) - sum(1 for i in d.items if i not in d.parts and stem(i) not in rm and d.parts) for d in districts)
    resolved_items = sum(len(v) for v in whole.values()) + sum(1 for s in claims if s in rm for _ in claims[s])
    if (wanted == 0 and not all(whole[d.number] for d in districts)) or (wanted and resolved_items / wanted < 0.75):
        return None          # composition can't be resolved to shapes: keep the existing ones

    shares: dict[int, list] = {d.number: [] for d in districts}
    split_districts: set[int] = set()
    for s, cl in claims.items():
        parent = rm.get(s)
        if parent is None:
            for n, _, item in cl:
                unresolved[n].append(item)
            continue
        if len(cl) == 1:
            shares[cl[0][0]].append(parent)          # nobody else takes any of it: the whole municipality is this district's
            continue
        assigned: dict[int, object] = {}
        used = None
        for n, _, _ in cl:
            h = hints.get(n)
            if h is None:
                continue
            part = _clean_polygon(h.intersection(parent))
            if used is not None:
                part = _clean_polygon(part.difference(used))
            if part.area > 0.05 * parent.area:
                assigned[n] = part
                used = part if used is None else _clean_polygon(used.union(part))
        rest = _clean_polygon(parent.difference(used)) if used is not None else parent
        weight_of: dict[int, float] = collections.defaultdict(float)
        for n, w, _ in cl:
            if n not in assigned:
                weight_of[n] += w
        free = list(weight_of.items())
        if free and not rest.is_empty:
            pieces = weighted_split(rest, [w for _, w in free])
            # give each piece to the free district whose own whole-municipality area is nearest to it
            anchors = {n: (unary_union(whole[n]) if whole[n] else region_poly) for n, _ in free}
            remaining = dict(anchors)
            for piece in sorted(pieces, key=lambda p: -p.area):
                if piece.is_empty:
                    continue
                key = nearest_key(piece, remaining)
                shares[key].append(piece)
                del remaining[key]
                split_districts.add(key)
        elif rest.area > 0 and assigned:
            key = nearest_key(rest, assigned)
            shares[key].append(rest)
        for n, part in assigned.items():
            shares[n].append(part)
        split_districts.update(n for n, _, _ in cl)

    geoms: dict[int, object] = {}
    for d in districts:
        parts = whole[d.number] + shares[d.number]
        if parts:
            geoms[d.number] = _clean_polygon(unary_union(parts).intersection(region_poly.buffer(0.02)))
    if len(geoms) < len(districts):
        return None          # a district with nothing resolvable: keep the region as it is

    # one cover: remove overlaps (earlier numbers win), then give each gap to the neighbouring district it borders longest
    ordered = sorted(geoms)
    seen = None
    for n in ordered:
        g = geoms[n] if seen is None else _clean_polygon(geoms[n].difference(seen))
        geoms[n] = g
        seen = g if seen is None else _clean_polygon(seen.union(g))
    gap = _clean_polygon(region_poly.difference(seen))
    pieces = list(gap.geoms) if hasattr(gap, "geoms") else ([gap] if not gap.is_empty else [])
    for piece in pieces:
        if piece.area < 1e-7:
            continue
        ring = piece.buffer(0.01)
        best = max(geoms, key=lambda n: ring.intersection(geoms[n]).area)
        geoms[best] = _clean_polygon(geoms[best].union(piece))
    info = {n: {"boundary": "law-split" if n in split_districts else "law", "unresolved": unresolved[n]} for n in geoms}
    return geoms, info


def main() -> None:
    before = json.loads(BEFORE.read_text(encoding="utf-8"))
    current = {f["properties"]["number"]: f for f in before["features"]}
    results = json.loads((DATA / "russia_duma_results.json").read_text(encoding="utf-8"))
    num2reg = {c["number"]: rid for rid, r in results["regions"].items() for c in r["constituencies"]}
    law_by_number = {d.number: d for d in law.load()}
    region_polys = load_region_polys()

    by_region: dict[str, list[law.LawDistrict]] = collections.defaultdict(list)
    for n, d in law_by_number.items():
        if n in num2reg:
            by_region[num2reg[n]].append(d)

    out_features: dict[int, dict] = {}
    report: dict[str, dict] = {}
    for rid, ds in sorted(by_region.items()):
        rm = raions(rid)
        hints, needs_rebuild = {}, len(ds) == 1      # a one-district region is the whole region: always take the region's own outline
        for d in ds:
            f = current.get(d.number)
            if f is None:
                continue
            shp = shape(f["geometry"])
            if f["properties"].get("approximate"):
                needs_rebuild = True
            elif hint_is_consistent(d.number, shp, d, rm):
                hints[d.number] = shp
            else:
                needs_rebuild = True
        built = rebuild_region(rid, ds, hints, region_polys[rid]) if needs_rebuild and rid in region_polys else None
        if built is None:
            for d in ds:
                f = current.get(d.number)
                if f is not None:
                    props = dict(f["properties"])
                    props["boundary"] = "fabricated" if props.get("approximate") else "2016"
                    out_features[d.number] = {"type": "Feature", "id": f["id"], "properties": props, "geometry": f["geometry"]}
            report[rid] = {"rebuilt": False, "needed": needs_rebuild}
            continue
        geoms, info = built
        for n, g in geoms.items():
            g = wind_for_d3(g.simplify(SIMPLIFY, preserve_topology=True))
            props = {"number": n, "regionId": rid, "approximate": info[n]["boundary"] != "law", "boundary": info[n]["boundary"]}
            out_features[n] = {"type": "Feature", "id": str(n), "properties": props, "geometry": mapping(g)}
        report[rid] = {"rebuilt": True, "districts": {str(n): info[n] for n in geoms}}

    features = [out_features[n] for n in sorted(out_features)]
    atomic_write_json(DATA / "russia_districts.geojson", {"type": "FeatureCollection", "features": features})
    (LAW_DIR / "rebuild_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = collections.Counter(f["properties"]["boundary"] for f in features)
    print(f"Wrote russia_districts.geojson: {len(features)} districts {dict(counts)}")
    print("regions rebuilt:", sorted(r for r, v in report.items() if v["rebuilt"]))
    print("regions needing a rebuild that could not be resolved:", sorted(r for r, v in report.items() if not v["rebuilt"] and v["needed"]))


if __name__ == "__main__":
    sys.exit(main())
