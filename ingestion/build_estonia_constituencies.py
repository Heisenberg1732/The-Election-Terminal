"""Builds app/static/data/estonia_constituencies.geojson: Estonia's 12 Riigikogu electoral districts with their seat counts, simplified for the web.

Composition and seats: English Wikipedia's "Electoral districts of Estonia" table (number, area covered, seats; 101 in all, the allocation the
National Electoral Committee made for the last election -- it re-allocates before each one, so re-run this builder when it does). An area is
written with links to the counties and Tallinn city districts it contains, with "(excl. Tallinn)" / "(excl. Tartu)" for the two counties the
capital and Tartu are carved out of; the districts below are built from exactly those links. Boundaries: OpenStreetMap's 15 county relations,
the 8 Tallinn city-district (linnaosa) relations and the Tartu city (linn) relation (via Overpass; ODbL), cached under data/ee_osm/. OSM's
administrative areas run out into territorial waters, so each district is clipped to Estonia's land outline (geoBoundaries gbOpen EST ADM0,
itself derived from OpenStreetMap; also ODbL).

The build aborts unless every county, Tallinn district and Tartu city is claimed by exactly one electoral district, the districts are 12 and
the seats add up to 101.

Usage: python -m ingestion.build_estonia_constituencies
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping, shape

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "estonia_constituencies.geojson"
CACHE = ROOT / "data" / "ee_osm" / "units.json"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
PAGE_TITLE = "Electoral districts of Estonia"
TALLINN_DISTRICTS = ["Haabersti", "Põhja-Tallinn", "Kristiine", "Kesklinn", "Lasnamäe", "Pirita", "Mustamäe", "Nõmme"]
OSM_DISTRICT_NAME = {"Põhja-Tallinn": "Põhja-Tallinna linnaosa", "Kesklinn": "Kesklinna linnaosa"}   # the others are "<name> linnaosa"
QUERY = ('[out:json][timeout:600];area["ISO3166-1"="EE"]["admin_level"="2"]->.ee;('
         'rel(area.ee)["boundary"="administrative"]["admin_level"="6"];'
         'rel(area.ee)["boundary"="administrative"]["admin_level"="9"]["name"~"^(' + "|".join(OSM_DISTRICT_NAME.get(d, d + " linnaosa") for d in TALLINN_DISTRICTS) + ')$"];'
         'rel(area.ee)["boundary"="administrative"]["admin_level"="7"]["name"="Tartu linn"];);out geom;')
LAND_URL = "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/EST/ADM0/geoBoundaries-EST-ADM0.geojson"
LAND_CACHE = ROOT / "data" / "ee_osm" / "land.geojson"
SIMPLIFY = 0.001
GRID = 1e-4
TOTAL_SEATS = 101
ROW_RE = re.compile(r"!\s*scope=row\s*\|\s*\[\[[^\]|]*\|(\d+)\]\]\s*\n\|\s*(.*?)\s*\|\|\s*(\d+)\s*(?:\n|$)", re.S)


def elements() -> list[dict]:
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))["elements"]
    for attempt in range(12):
        resp = requests.post("https://overpass-api.de/api/interpreter", data={"data": QUERY}, headers=HEADERS, timeout=900)
        if resp.status_code == 200 and resp.text.startswith("{"):
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(resp.text, encoding="utf-8")
            return resp.json()["elements"]
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("Overpass did not answer; keeping the existing geometry file")


def land():
    """Estonia's land outline (mainland and islands) as one shapely geometry."""
    if not LAND_CACHE.exists():
        resp = requests.get(LAND_URL, headers=HEADERS, timeout=300)
        resp.raise_for_status()
        LAND_CACHE.parent.mkdir(parents=True, exist_ok=True)
        LAND_CACHE.write_bytes(resp.content)
    geoms = [shape(f["geometry"]) for f in json.loads(LAND_CACHE.read_text(encoding="utf-8"))["features"]]
    return shapely.union_all(geoms).simplify(0.0002, preserve_topology=True).buffer(0)


def plain(cell: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|<ref[^>]*>.*?</ref>|<ref[^>]*/>|'''|''", lambda m: m.group(1) or "", cell)).strip()


def parse_districts(wikitext: str) -> list[dict]:
    """[{number, area (plain text), links (article titles), excl, seats}] from the districts table."""
    rows = []
    for block in re.split(r"^\|-[^\n]*\n", wikitext, flags=re.M):
        m = ROW_RE.match(block.strip())
        if m:
            area = m.group(2)
            rows.append({"number": int(m.group(1)), "area": plain(area), "links": [t.strip() for t in re.findall(r"\[\[([^\]|]+)", area)],
                         "excl": re.findall(r"excl\.\s*(Tallinn|Tartu)", area), "seats": int(m.group(3))})
    return rows


def main() -> None:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the electoral districts article")
    districts = parse_districts(text)
    if len(districts) != 12 or sum(d["seats"] for d in districts) != TOTAL_SEATS:
        raise RuntimeError(f"districts table: {len(districts)} districts, {sum(d['seats'] for d in districts)} seats")

    counties, tallinn, tartu = {}, {}, None
    for rel in elements():
        tags = rel.get("tags", {})
        poly = relation_polygon(rel)
        if poly is None:
            continue
        name = tags.get("name", "")
        if tags.get("admin_level") == "6":
            counties[name.replace(" maakond", "")] = poly
        elif tags.get("admin_level") == "9":
            tallinn[name.replace(" linnaosa", "").replace("Põhja-Tallinna", "Põhja-Tallinn").replace("Kesklinna", "Kesklinn")] = poly
        elif name == "Tartu linn":
            tartu = poly
    if len(counties) != 15 or len(tallinn) != 8 or tartu is None:
        raise RuntimeError(f"OSM units: {len(counties)} counties, {len(tallinn)} Tallinn districts, Tartu city {tartu is not None}")
    tallinn_city = shapely.union_all(list(tallinn.values()))

    claimed: list[str] = []
    shapes = []
    capital: list[bool] = []         # a district made only of Tallinn city districts (drawn again, enlarged, in the map's Tallinn inset)
    for d in districts:
        parts = []
        for link in d["links"]:
            link = re.sub(r", Tallinn$", "", link)
            if link in tallinn:
                parts.append(tallinn[link])
                claimed.append("T:" + link)
            elif link.endswith(" County") and link[:-7] in counties:
                geom = counties[link[:-7]]
                if "Tallinn" in d["excl"] and link == "Harju County":
                    geom = geom.difference(tallinn_city)
                if "Tartu" in d["excl"] and link == "Tartu County":
                    geom = geom.difference(tartu)
                parts.append(geom)
                claimed.append("C:" + link[:-7])
            elif link == "Tartu":
                parts.append(tartu)
                claimed.append("Tartu city")
        capital.append(all(re.sub(r", Tallinn$", "", link) in tallinn or link == "Tallinn" for link in d["links"]))
        if not parts:
            raise RuntimeError(f"district {d['number']} ({d['area']!r}) matched no OSM unit")
        shapes.append(shapely.union_all(parts))
    if len(claimed) != len(set(claimed)) or set(claimed) != {"T:" + t for t in tallinn} | {"C:" + c for c in counties} | {"Tartu city"}:
        raise RuntimeError(f"units not claimed exactly once: {sorted(claimed)}")

    outline = land()
    shapes = [shapely.union_all([g for g in shapely.get_parts(c.intersection(outline)) if g.geom_type in ("Polygon", "MultiPolygon")]) for c in shapes]
    simplified = list(shapely.coverage_simplify(shapes, SIMPLIFY))
    features = []
    for d, geom, in_tallinn in zip(districts, simplified, capital):
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        n = d["number"]
        features.append({"type": "Feature", "id": str(n), "properties": {
            "id": str(n), "name": f"Electoral District {n}", "number": n, "area": d["area"], "seats": d["seats"], "tallinn": in_tallinn}, "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} electoral districts, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
