"""Builds app/static/data/switzerland_cantons.geojson: Switzerland's 26 cantons with their National Council and Council of States seats for the
federal election of 24 October 2027, simplified for the web.

Each canton is one National Council constituency (proportional representation; a single-seat canton elects by majority). Seats: the Federal
Council's own table "Die Sitzverteilung nach Kantonen fuer die Nationalratswahlen 2027" (ordinance of 27 August 2025, from the end-2024 resident
population; Zurich 36 ... 200 in all), read from the PDF the Federal Chancellery published with it. The Council of States has 2 seats per canton
and 1 per half-canton (Obwalden, Nidwalden, Basel-Stadt, Basel-Landschaft, Appenzell Ausserrhoden, Appenzell Innerrhoden), 46 in all
(Art. 150 of the Federal Constitution). Boundaries: OpenStreetMap's admin_level 4 relations for Switzerland (via Overpass; ODbL), cached under
data/ch_osm/. A canton is matched to its seat row by its German name; the build aborts unless all 26 match and the seats add up.

Usage: python -m ingestion.build_switzerland_cantons
"""
from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path

import pdfplumber
import requests
import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "switzerland_cantons.geojson"
CACHE = ROOT / "data" / "ch_osm" / "cantons.json"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
QUERY = '[out:json][timeout:600];area["ISO3166-1"="CH"]["admin_level"="2"]->.ch;rel(area.ch)["boundary"="administrative"]["admin_level"="4"];out geom;'
SEATS_PDF = "https://cms.news.admin.ch/fileservice/sdweb-docs-prod-nsbcch-files/files/2025/08/27/0aa79283-cf20-4567-bf61-0183b0bb4734.pdf"
HALF_CANTONS = {"CH-OW", "CH-NW", "CH-BS", "CH-BL", "CH-AR", "CH-AI"}
SIMPLIFY = 0.002
GRID = 1e-4


def norm(name: str) -> str:
    return re.sub(r"[\s.]+", "", name).lower()


def national_council_seats() -> dict[str, int]:
    """{normalised German canton name: seats} from the Federal Council's allocation PDF (the row's last number is the total)."""
    resp = requests.get(SEATS_PDF, headers=HEADERS, timeout=120)
    resp.raise_for_status()
    seats: dict[str, int] = {}
    with pdfplumber.open(io.BytesIO(resp.content)) as pdf:
        for line in (pdf.pages[1].extract_text() or "").splitlines():
            m = re.fullmatch(r"([A-Za-zÀ-ÿ. -]+?)((?:\s+\d+)+)", line.strip())
            if m and not m.group(1).lower().startswith(("total", "kanton", "die ")):
                seats[norm(m.group(1))] = int(m.group(2).split()[-1])
    if len(seats) != 26 or sum(seats.values()) != 200:
        raise RuntimeError(f"seat table: {len(seats)} cantons, {sum(seats.values())} seats")
    return seats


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


def main() -> None:
    seats = national_council_seats()
    cantons = []
    for rel in elements():
        tags = rel.get("tags", {})
        code = tags.get("ISO3166-2", "")
        poly = relation_polygon(rel)
        if poly is None or not code.startswith("CH-"):
            continue
        german = tags.get("name:de") or tags.get("name", "")
        if norm(german) not in seats:
            raise RuntimeError(f"{code} ({german}) has no row in the seat table")
        english = tags.get("name:en") or german
        cantons.append((code, english, german, seats[norm(german)], poly))
    if len(cantons) != 26:
        raise RuntimeError(f"expected 26 cantons, found {len(cantons)}")
    cantons.sort()
    simplified = shapely.coverage_simplify([c[-1] for c in cantons], SIMPLIFY)
    features = []
    for (code, english, german, n, _), geom in zip(cantons, simplified):
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        features.append({"type": "Feature", "id": code, "properties": {
            "id": code, "name": english, "nameGerman": german, "seats": n, "councilOfStates": 1 if code in HALF_CANTONS else 2},
            "geometry": mapping(geom)})
    assert sum(f["properties"]["seats"] for f in features) == 200 and sum(f["properties"]["councilOfStates"] for f in features) == 46
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} cantons, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
