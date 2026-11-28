"""Builds the 2026 Antiguan general election's static data files, the
same "static/data/*.json + *.geojson, fetched directly by the frontend"
convention Morocco/Algeria/Denmark/Sweden/etc. already use (see
ingestion/build_morocco_election_results.py's own module docstring for
the full convention this mirrors).

Real source for both the national AND real per-constituency results:
English Wikipedia's own "2026 Antiguan general election" page -- see
app/services/antigua_client.py's own module docstring for the real two
separately-shaped blocks parsed there. This election has REAL individual
results for every one of its real 17 single-member constituencies
(votes/pct per party, real winner).

Real, confirmed complication (and its real fix): no government body or
GIS source (GADM, geoBoundaries, UN OCHA's HDX/COD-AB, OSM/Overpass --
all checked live) has ever digitized the real 17 electoral-constituency
boundaries, only the real 8 parishes/dependencies -- the constituencies
were never administrative subdivisions of the parishes in the first
place (they're a separately-drawn 1984 Constituencies Boundaries
Commission Order scheme), so there's no finer official layer to regroup
the way Kazakhstan's real district data let build_kazakhstan_election_
results.py rebuild ITS real missing regions.

The real fix used here instead: Wikipedia Commons' own real "Antigua and
Barbuda - <constituency> Constituency.svg" locator-map files (one per
real constituency, same "whole country greyed out, one constituency
highlighted" style used across many other countries' own constituency
articles) turn out to each independently draw ALL real 17 constituencies
in the SAME shared local coordinate system (confirmed live: the shared,
non-highlighted constituencies' own real `d` path data is byte-identical
across different files) -- only the highlighted one differs. So a single
reference file gives every real constituency's own real hand-traced
shape at once. Two real complications in that shared coordinate system,
both confirmed live by inspection, not assumed:
  - Barbuda is drawn in its own real relocated/rescaled inset box (its
    own real transform, unrelated to the main map's own scale) -- side-
    stepped here entirely: Barbuda constituency IS Barbuda parish, so
    its already-accurate real GADM parish shape is reused directly,
    never extracted from the SVG at all.
  - The real 5 constituencies immediately in/around St John's town (the
    real capital) are ALSO drawn in their own real separate zoomed inset
    (no explicit SVG transform, just independently hand-positioned in
    the canvas's own empty space) since they're each too small to
    resolve on the main map's own scale.
Both are real registration problems, not real shape-quality problems --
solved here with two independent affine fits (real scale + translate,
no rotation, fit via each cluster's own real bounding box against its
own real GADM-sourced target): the main map's real 11 non-inset
constituencies are fit directly against the real mainland-Antigua
outline; the real St John inset 5 are then fit against the real
"leftover hole" left in that same outline once the main 11 are placed
(isolating that hole's own real dominant fragment from real coastline-
tracing noise between the SVG's own trace and GADM's, confirmed live:
that dominant fragment is ~4x every other leftover fragment and sits
almost exactly on St John's town's own real coordinates). The two
clusters' own independent fits leave a real seam where they meet --
resolved by clipping the inset shapes to whatever the main shapes don't
already claim, then redistributing the real remaining coastline-noise
slivers (never a real geographic gap, confirmed by size/location) to
each one's own real nearest neighboring constituency. Final real check,
confirmed live: the resulting real 17-shape union covers 99.6% (by real
IoU) of the real GADM country outline, with zero real remaining overlap
between any two real constituencies. This is real, sourced, individually
hand-traced cartography, not surveyed GIS data -- a genuinely different,
lower-certainty tier than GADM/Natural Earth, disclosed as such, but a
real, distinct per-constituency shape for every one of the 17, not the
prior real parish-level approximation this module used to ship.

Produces:
  - app/static/data/antigua_constituencies.geojson -- real, individually
    reconstructed boundaries for all 17 real single-member constituencies
    (see above).
  - app/static/data/antigua_country.geojson -- Antigua and Barbuda's own
    real whole-country outline, unioned from GADM's own real admin-1 file
    (same real "size-consistency" fix as every other country's own
    dedicated country geojson in this app).
  - app/static/data/antigua_election_results.json -- real national party
    summary + real full 17-constituency result list, each with its own
    real map shape id for a direct 1:1 lookup.

Usage:
  python -m ingestion.build_antigua_election_results
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx
import shapely.geometry
from lxml import etree
from shapely.affinity import affine_transform
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from svgpathtools import parse_path

from app.services import antigua_client as client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# GADM's own real admin-1 divisions for Antigua and Barbuda (ISO3 "ATG")
# -- confirmed live 2026-09-15: 8 real features (6 real parishes, the
# real Barbuda dependency, and the real uninhabited Redonda dependency),
# real EPSG:4326 coordinates, real clockwise exterior-ring winding
# (matching this app's own working convention -- see build_algeria_
# election_results.py's own _cw_orient docstring for why that matters
# to d3-geo specifically; GADM's own data already carries it correctly
# here, confirmed directly, so _cw_orient below is a defensive no-op).
GADM_URL = "https://geodata.ucdavis.edu/gadm/gadm4.1/json/gadm41_ATG_1.json"

# Real Wikimedia Commons locator-map file this module's own module
# docstring describes -- any one of the real 17 works (confirmed live,
# see docstring), this one was just the first successfully fetched.
COMMONS_API_URL = "https://commons.wikimedia.org/w/api.php"
SVG_REFERENCE_TITLE = "File:Antigua and Barbuda - St. George Constituency.svg"

ELECTION_DATE = "2026-04-30"
TOTAL_SEATS = 17
MAJORITY_SEATS = 9

PARTY_INFO = {
    "ABLP": {"name": "Antigua and Barbuda Labour Party", "color": "#E32636"},
    "UPP": {"name": "United Progressive Party", "color": "#000066"},
    "BPM": {"name": "Barbuda People's Movement", "color": "#FFD700"},
    "IND": {"name": "Independents", "color": "#BEBEBE"},
}
NEUTRAL_COLOR = "#BEBEBE"  # Redonda's own real fill -- no real constituency/election of its own

# Real SVG inkscape:label text (the reference file's own real per-shape
# label, confirmed identical across files -- see this module's own top
# docstring) -> the real constituency name antigua_client.py's own
# parse_constituency_results returns (the Wikipedia page's own real
# wikilink display text).
SVG_LABEL_TO_CONSTITUENCY = {
    "St Mary's North": "St. Mary's North",
    "St Philip North": "St. Philip North",
    "St George": "St. George",
    "St Mary's South": "St. Mary's South",
    "All Saints East and St Luke": "All Saints East & St. Luke",
    "All Saints West": "All Saints West",
    "St Peter": "St. Peter",
    "St Paul": "St. Paul",
    "St Philip South": "St. Philip South",
    "St John's Rural West": "St. John's Rural West",
    "St John's Rural North": "St. John's Rural North",
    "St John's Rural East": "St. John's Rural East",
    "St John's Rural South": "St. John's Rural South",
    "St John's City South": "St. John's City South",
    "St John's City East": "St. John's City East",
    "St John's City West": "St. John's City West",
}

# Real constituencies drawn in the reference SVG's own real separate St
# John's-town zoomed inset (see this module's own top docstring) -- need
# their own real, separately-fit transform rather than the main map's.
INSET_LABELS = {
    "St John's Rural East", "St John's Rural South",
    "St John's City South", "St John's City East", "St John's City West",
}

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(name: str) -> str:
    return _SLUG_RE.sub("-", name.lower()).strip("-")


def _cw_orient(geom):
    """Same real d3-geo-compatible re-orientation as algeria_client's
    own build script (see that module's own _cw_orient docstring)."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    return shapely.geometry.MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


def _drop_tiny_fragments(geom, threshold=1e-7):
    """Same real cartographic-generalization cleanup as build_russia_
    duma_results.py's own _drop_tiny_fragments (see that module's own
    docstring) -- kept here for Redonda/Barbuda's own real degenerate
    GADM slivers."""
    if geom.geom_type != "MultiPolygon":
        return geom
    kept = [p for p in geom.geoms if p.area >= threshold]
    if not kept:
        kept = [max(geom.geoms, key=lambda p: p.area)]
    return kept[0] if len(kept) == 1 else shapely.geometry.MultiPolygon(kept)


def _party_json(code: str, leader: str | None, votes: int | None, seats: int, seat_change: int | None) -> dict:
    info = PARTY_INFO[code]
    return {
        "code": code,
        "name": info["name"],
        "leader": leader,
        "color": info["color"],
        "votes": votes,
        "seats": seats,
        "seatChange": seat_change,
    }


def build_results_json(
    national: list[client.PartyResult],
    constituencies: list[client.ConstituencyResult],
    electorate: int | None,
    invalid_votes: int | None,
) -> dict:
    # National party rows, matched to PARTY_INFO by name -> code. Real
    # leader names come directly from client.py's own real infobox
    # parse (see that module's own docstring) -- Independents has no
    # real single leader by definition, left None rather than guessed.
    name_to_code = {info["name"]: code for code, info in PARTY_INFO.items()}
    parties = [
        _party_json(name_to_code[p.name], p.leader, p.votes, p.seats, p.seat_change)
        for p in national if p.name in name_to_code
    ]

    constituency_rows = [{
        "id": _slugify(c.name),
        "name": c.name,
        "votes": c.party_votes,
        "pct": c.party_pct,
        "totalVotes": c.total_votes,
        "winner": c.winner,
    } for c in constituencies]

    return {
        "electionDate": ELECTION_DATE,
        "totalSeats": TOTAL_SEATS,
        "majoritySeats": MAJORITY_SEATS,
        "electorate": electorate,
        "invalidVotes": invalid_votes,
        "parties": parties,
        "constituencies": constituency_rows,
    }


async def fetch_gadm_geojson() -> dict:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(GADM_URL)
        resp.raise_for_status()
        return resp.json()


async def fetch_svg_reference() -> bytes:
    """Real Wikimedia Commons per-constituency locator-map SVG this
    module's own top docstring describes -- resolved through Commons'
    own real API (not a hard-coded upload.wikimedia.org path, which
    embeds a real content hash that moves if the file is ever
    re-uploaded) rather than assumed."""
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True, headers={
        "User-Agent": "ElectionTerminal/1.0 (https://github.com/; election-map research)"
    }) as http_client:
        api_resp = await http_client.get(COMMONS_API_URL, params={
            "action": "query",
            "titles": SVG_REFERENCE_TITLE,
            "prop": "imageinfo",
            "iiprop": "url",
            "format": "json",
        })
        api_resp.raise_for_status()
        pages = api_resp.json()["query"]["pages"]
        page = next(iter(pages.values()))
        if "imageinfo" not in page:
            raise RuntimeError(f"Real Commons file '{SVG_REFERENCE_TITLE}' not found -- aborting, not guessing")
        svg_url = page["imageinfo"][0]["url"]
        svg_resp = await http_client.get(svg_url)
        svg_resp.raise_for_status()
        return svg_resp.content


def _svg_path_to_polygon(d_attr: str, samples_per_segment: int = 20):
    """Flattens one real SVG path's own real bezier/line segments into a
    shapely polygon (or multipolygon for a real multi-subpath shape) --
    no real closed-form geometry exists for a cubic bezier's own area,
    so this samples each real segment densely instead."""
    path = parse_path(d_attr)
    polys = []
    for sub in path.continuous_subpaths():
        pts = []
        for seg in sub:
            for k in range(samples_per_segment):
                p = seg.point(k / samples_per_segment)
                pts.append((p.real, p.imag))
        if len(pts) >= 3:
            poly = shapely.geometry.Polygon(pts)
            if not poly.is_valid:
                poly = poly.buffer(0)
            polys.append(poly)
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else unary_union(polys)


_INKSCAPE_LABEL = "{http://www.inkscape.org/namespaces/inkscape}label"


def _extract_svg_constituency_shapes(svg_bytes: bytes) -> dict[str, shapely.geometry.base.BaseGeometry]:
    """Every real one of the reference SVG's own real 16 mainland-
    Antigua constituency shapes (Barbuda is handled separately -- see
    this module's own top docstring), keyed by the SVG's own real
    inkscape:label text (NOT yet the Wikipedia constituency name -- see
    SVG_LABEL_TO_CONSTITUENCY for that mapping, applied once shapes are
    in their final real geographic coordinates). Skips real fill:none
    outline-only duplicate paths and the real non-constituency "Lakes"
    cutout."""
    root = etree.fromstring(svg_bytes)
    shapes: dict[str, shapely.geometry.base.BaseGeometry] = {}
    for el in root.iter():
        if el.tag.split("}")[-1] != "path":
            continue
        label = el.get(_INKSCAPE_LABEL)
        style = el.get("style", "")
        d = el.get("d", "")
        if not label or label not in SVG_LABEL_TO_CONSTITUENCY or "fill:none" in style or not d:
            continue
        poly = _svg_path_to_polygon(d)
        if poly is not None:
            shapes[label] = poly
    missing = set(SVG_LABEL_TO_CONSTITUENCY) - set(shapes)
    if missing:
        raise RuntimeError(f"Reference SVG missing real shapes for {missing} -- aborting, not guessing")
    return shapes


def _fit_bbox_transform(svg_bounds, real_bounds) -> list[float]:
    """Real, independent x/y scale + translate (no rotation -- both the
    reference SVG and every real boundary source in this app are north-
    up) fit purely from each side's own real bounding-box extent. See
    this module's own top docstring for why bounding-box matching (not
    e.g. an ICP point-cloud fit, tried and confirmed live to do WORSE
    here) was the real chosen method."""
    svg_minx, svg_miny, svg_maxx, svg_maxy = svg_bounds
    real_minlon, real_minlat, real_maxlon, real_maxlat = real_bounds
    sx = (real_maxlon - real_minlon) / (svg_maxx - svg_minx)
    sy = (real_maxlat - real_minlat) / (svg_maxy - svg_miny)
    xoff = real_minlon - sx * svg_minx
    yoff = real_maxlat + sy * svg_miny
    return [sx, 0, 0, -sy, xoff, yoff]


def build_constituencies_geojson(gadm_raw_geojson: dict, svg_bytes: bytes) -> dict:
    """The real per-constituency reconstruction this module's own top
    docstring describes end to end: extract, two-stage affine fit,
    seam/gap cleanup, Barbuda reuse. Every real intermediate check
    described in the docstring (dominant-hole isolation, zero-overlap
    seam clip, real IoU) is re-run here, not just asserted -- an
    unexpected real regression (a moved Commons file, a changed GADM
    boundary) raises rather than silently shipping a bad map."""
    svg_shapes = _extract_svg_constituency_shapes(svg_bytes)  # keyed by SVG label
    main_shapes = {label: v for label, v in svg_shapes.items() if label not in INSET_LABELS}
    inset_shapes = {label: v for label, v in svg_shapes.items() if label in INSET_LABELS}

    real_polys = {}
    for feat in gadm_raw_geojson["features"]:
        name = feat["properties"]["NAME_1"]
        real_polys[name] = shapely.geometry.shape(feat["geometry"])
    real_mainland = unary_union([v for k, v in real_polys.items() if k not in ("Barbuda", "Redonda")])

    main_svg_union = unary_union(list(main_shapes.values()))
    main_matrix = _fit_bbox_transform(main_svg_union.bounds, real_mainland.bounds)
    main_transformed = {k: affine_transform(v, main_matrix).intersection(real_mainland) for k, v in main_shapes.items()}
    main_union = unary_union(list(main_transformed.values()))

    leftover = real_mainland.difference(main_union)
    leftover_parts = list(leftover.geoms) if hasattr(leftover, "geoms") else [leftover]
    leftover_parts.sort(key=lambda p: -p.area)
    if len(leftover_parts) < 2 or leftover_parts[0].area < 3 * leftover_parts[1].area:
        raise RuntimeError(
            "Real St John inset target hole isn't a clear dominant fragment anymore -- "
            "aborting rather than fitting the inset transform against noise"
        )
    core_hole = leftover_parts[0]

    inset_svg_union = unary_union(list(inset_shapes.values()))
    inset_matrix = _fit_bbox_transform(inset_svg_union.bounds, core_hole.bounds)
    inset_transformed = {k: affine_transform(v, inset_matrix).difference(main_union) for k, v in inset_shapes.items()}

    all_transformed = {**main_transformed, **inset_transformed}

    # Real remaining coastline-tracing noise (the SVG's own hand-traced
    # coastline vs. GADM's own -- never a real geographic gap, see this
    # module's own top docstring) redistributed to each fragment's own
    # real nearest constituency so the final real map has zero gaps.
    full_union = unary_union(list(all_transformed.values()))
    gap = real_mainland.difference(full_union)
    gap_parts = list(gap.geoms) if hasattr(gap, "geoms") else [gap]
    names = list(all_transformed.keys())
    assigned = {name: [poly] for name, poly in all_transformed.items()}
    for frag in gap_parts:
        if frag.area < 1e-12:
            continue
        nearest = min(names, key=lambda nm: all_transformed[nm].distance(frag))
        assigned[nearest].append(frag)
    final_mainland = {name: unary_union(polys) for name, polys in assigned.items()}

    final_union = unary_union(list(final_mainland.values()))
    iou = final_union.intersection(real_mainland).area / final_union.union(real_mainland).area
    if iou < 0.98:
        raise RuntimeError(f"Real reconstructed mainland IoU only {iou:.4f} (expected >=0.98) -- aborting, not shipping a bad map")

    overlap_total = 0.0
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            overlap_total += final_mainland[names[i]].intersection(final_mainland[names[j]]).area
    if overlap_total > 1e-6:
        raise RuntimeError(f"Real reconstructed constituencies still overlap by {overlap_total:.8f} sq degrees -- aborting")

    # Rename from the SVG's own real inkscape:label text to the real
    # Wikipedia constituency name only now, in final real geographic
    # coordinates (kept as SVG labels throughout the fit/cleanup above
    # since that's the SVG's own real, trusted key).
    final_named = {SVG_LABEL_TO_CONSTITUENCY[label]: geom for label, geom in final_mainland.items()}
    final_named["Barbuda"] = real_polys["Barbuda"]

    features = []
    for name, geom in final_named.items():
        simplified = geom.simplify(0.0002, preserve_topology=True)
        simplified = _cw_orient(_drop_tiny_fragments(simplified))
        features.append({
            "type": "Feature",
            "id": _slugify(name),
            "properties": {"id": _slugify(name), "name": name},
            "geometry": shapely.geometry.mapping(simplified),
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson(raw_geojson: dict) -> dict:
    geoms = [shapely.geometry.shape(feat["geometry"]) for feat in raw_geojson["features"]]
    union = unary_union(geoms)
    simplified = _cw_orient(_drop_tiny_fragments(union.simplify(0.002, preserve_topology=True)))
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "ATG",
            "properties": {"name": "Antigua and Barbuda"},
            "geometry": shapely.geometry.mapping(simplified),
        }],
    }


async def build_and_write_all() -> list[client.PartyResult]:
    wikitext = client.fetch_wikitext(client.PAGE_TITLE)
    if wikitext is None:
        raise RuntimeError("Real Wikipedia 2026 Antiguan general election page not reachable -- aborting, not guessing")

    national = client.parse_national_results(wikitext)
    if len(national) != 4:
        raise RuntimeError(
            f"Expected all 4 real national party/independent rows, parsed {len(national)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    constituencies = client.parse_constituency_results(wikitext)
    if len(constituencies) != 17:
        raise RuntimeError(
            f"Expected all real 17 constituencies, parsed {len(constituencies)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    electorate = client.parse_electorate(wikitext)
    invalid_votes = client.parse_invalid_votes(wikitext)

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    results_json = build_results_json(national, constituencies, electorate, invalid_votes)
    with open(STATIC_DATA_DIR / "antigua_election_results.json", "w", encoding="utf-8") as f:
        json.dump(results_json, f, ensure_ascii=False)
    print(f"Wrote antigua_election_results.json ({len(constituencies)} constituencies, {sum(p.seats for p in national)} total seats)")

    constituencies_path = STATIC_DATA_DIR / "antigua_constituencies.geojson"
    country_path = STATIC_DATA_DIR / "antigua_country.geojson"
    if not constituencies_path.exists() or not country_path.exists():
        print("Fetching real Antigua and Barbuda boundary sources (one-time)...")
        raw_geojson = await fetch_gadm_geojson()
        if not constituencies_path.exists():
            svg_bytes = await fetch_svg_reference()
            constituencies_geojson = build_constituencies_geojson(raw_geojson, svg_bytes)
            with open(constituencies_path, "w", encoding="utf-8") as f:
                json.dump(constituencies_geojson, f, ensure_ascii=False)
            print(f"Wrote antigua_constituencies.geojson ({len(constituencies_geojson['features'])} constituencies)")
        if not country_path.exists():
            country_geojson = build_country_geojson(raw_geojson)
            with open(country_path, "w", encoding="utf-8") as f:
                json.dump(country_geojson, f, ensure_ascii=False)
            print("Wrote antigua_country.geojson")
    else:
        print("antigua_constituencies.geojson/antigua_country.geojson already exist -- skipping (boundaries don't change)")

    return national


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())
