"""Builds the New South Wales 2027 state election map, in the shape the South Australian and Victorian maps use:

  app/static/data/australia_nsw_districts.geojson          the 93 Legislative Assembly districts
  app/static/data/australia_nsw_election_results.json      the election, its parties and leaders; no results and no earlier results
  app/static/data/leg_australia_nsw_parties.json           what the shared polling builder matches poll columns against

Boundaries: the "StateElectoralDistrict" layer of NSW Spatial Services' Administrative Boundaries Theme (© State of New South Wales (Spatial Services),
Creative Commons Attribution) -- the districts of the 2021 redistribution, in force since the 2023 election.
Parties and leaders come from australia_nsw_2027_parties.json (hand-checked, each with its source); portraits only from the portrait manifest.
Nominations have not opened, so there are no candidates, and no results source is wired yet.

Usage: python -m ingestion.build_nsw_2027 --work WORK_DIR [--refresh]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient

from app.services.nsw_state_election import ARTICLE, DATE, KEY, MAJORITY, SEATS
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.build_australia_state_districts import _features

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
PARTIES = Path(__file__).with_name("australia_nsw_2027_parties.json")
LAYER = "https://portal.spatial.nsw.gov.au/server/rest/services/NSW_Administrative_Boundaries_Theme/FeatureServer/4/query"
QUERY = {"where": "1=1", "outFields": "districtname", "outSR": "4326", "maxAllowableOffset": "0.0001", "geometryPrecision": "5", "f": "geojson"}
UA = {"User-Agent": "election-map-builder/1.0"}


def download(work: Path, refresh: bool = False) -> dict:
    path = work / "nsw_districts_source.geojson"
    if refresh or not path.exists():
        response = requests.get(LAYER, params=QUERY, headers=UA, timeout=300)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    return json.loads(path.read_text(encoding="utf-8"))


def districts(source: dict) -> list[dict]:
    names = {f["properties"]["districtname"].casefold(): f["properties"]["districtname"].title() for f in source["features"]}
    features = _features(source["features"], lambda p: p["districtname"], "NSW", names)
    # simplification can leave a self-touching ring on a fiddly coast; repair it and keep d3's ring direction
    for feature in features:
        geometry = shape(feature["geometry"])
        if not geometry.is_valid:
            parts = [p for p in getattr(geometry.buffer(0), "geoms", [geometry.buffer(0)]) if isinstance(p, Polygon)]
            feature["geometry"] = mapping(MultiPolygon([orient(p, sign=-1.0) for p in parts]))
    if len(features) != SEATS or len({f["id"] for f in features}) != SEATS:
        raise SystemExit(f"expected {SEATS} districts, found {len(features)}")
    return features


def parties(table: dict) -> dict[str, dict]:
    out = {}
    for row in table["parties"]:
        entry = {"name": row["name"], "color": row["color"]}
        if row.get("leader"):
            entry["leader"] = row["leader"]
            photo = portrait_manifest.canonical_for(row["leader"])
            if photo:
                entry["photo"] = photo
        if "abbr" in row:
            entry["abbr"] = row["abbr"]
        out[row["id"]] = entry
    return out


def results(features: list[dict], table: dict) -> dict:
    return {
        "election": {"jurisdiction": "NSW", "name": ARTICLE, "chamber": "Legislative Assembly", "date": DATE, "status": "SCHEDULED", "final": False,
                     "seats": SEATS, "majoritySeats": MAJORITY, "timezone": "Australia/Sydney", "pollClose": "18:00",
                     "source": "https://elections.nsw.gov.au/", "sourceName": "NSW Electoral Commission"},
        "districtList": [{"id": f["id"], "name": f["properties"]["name"]} for f in features],
        "parties": parties(table),
        "districts": {},
        "firstPrefs": [],
    }


def poll_parties(table: dict) -> dict:
    rows = [{"name": p["name"], "abbr": p.get("abbr", p["id"]) or p["name"], "color": p["color"], "leader": p.get("leader"),
             "photo": portrait_manifest.canonical_for(p["leader"]) if p.get("leader") else None, "article": p["article"]}
            for p in table["parties"] if p.get("article")]
    # the pollsters give the Liberals and Nationals one figure
    for row in rows:
        if row["abbr"] == "LIB":
            row["abbr"], row["name"] = "L/NP", "Liberal–National Coalition"
    return {"sourceUrl": f"https://en.wikipedia.org/wiki/{ARTICLE.replace(' ', '_')}", "sourceTitle": ARTICLE, "checked": table["checked"], "parties": rows}


def build(work: Path, refresh: bool = False) -> None:
    table = json.loads(PARTIES.read_text(encoding="utf-8"))
    features = districts(download(work, refresh))
    atomic_write_json(DATA / "australia_nsw_districts.geojson", {"type": "FeatureCollection", "features": features})
    atomic_write_json(DATA / "australia_nsw_election_results.json", results(features, table))
    atomic_write_json(DATA / f"leg_{KEY}_parties.json", poll_parties(table))
    size = (DATA / "australia_nsw_districts.geojson").stat().st_size
    print(f"wrote {len(features)} districts ({size // 1024} KB) and {len(table['parties'])} parties")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    build(args.work, args.refresh)


if __name__ == "__main__":
    main()

