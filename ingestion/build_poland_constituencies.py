"""Builds app/static/data/poland_constituencies.geojson: Poland's 41 Sejm constituencies (okregi wyborcze) with their seat counts,
simplified for the web.

Composition and seats: Polish Wikipedia's "Okregi wyborcze do Sejmu Rzeczypospolitej Polskiej" table, which transcribes the Electoral
Code's annex: for each of the 41 constituencies its seat (OKW) city, the powiats and cities with powiat rights it contains (or a whole
voivodeship) and the number of seats (460 in all; checked against the voivodeship totals the page gives). Boundaries: OpenStreetMap's
380 powiat / city-with-powiat-rights relations and 16 voivodeship relations (via Overpass; ODbL), cached under data/pl_osm/.

A powiat name such as "grodziski" exists in several voivodeships, so a constituency's powiats are looked up inside its voivodeship; the
voivodeship of each constituency follows from the annex's order (alphabetical by voivodeship) and the page's per-voivodeship seat totals.
The build aborts unless every named powiat is found exactly once, every powiat belongs to exactly one constituency, and the seats add up.
The next election is not yet called and boundaries may change before it is; re-run this builder if so.

Usage: python -m ingestion.build_poland_constituencies
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "poland_constituencies.geojson"
CACHE = ROOT / "data" / "pl_osm"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
OVERPASS = "https://overpass-api.de/api/interpreter"
POWIAT_QUERY = '[out:json][timeout:1200];area["ISO3166-1"="PL"]["admin_level"="2"]->.pl;rel(area.pl)["boundary"="administrative"]["admin_level"="6"];out geom;'
VOIV_QUERY = '[out:json][timeout:600];area["ISO3166-1"="PL"]["admin_level"="2"]->.pl;rel(area.pl)["boundary"="administrative"]["admin_level"="4"];out geom;'
WIKI_API = "https://pl.wikipedia.org/w/api.php"
WIKI_PAGE = "Okręgi wyborcze do Sejmu Rzeczypospolitej Polskiej"
SIMPLIFY = 0.002
GRID = 1e-4
TOTAL_SEATS = 460
NO_TERRITORY = {"zagranica", "statki"}
# The annex lists voivodeships alphabetically (Polish collation).
VOIV_ORDER = ["dolnośląskie", "kujawsko-pomorskie", "lubelskie", "lubuskie", "łódzkie", "małopolskie", "mazowieckie", "opolskie", "podkarpackie",
              "podlaskie", "pomorskie", "śląskie", "świętokrzyskie", "warmińsko-mazurskie", "wielkopolskie", "zachodniopomorskie"]


def cached(name: str, fetch) -> str:
    path = CACHE / name
    if path.exists():
        return path.read_text(encoding="utf-8")
    text = fetch()
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


def overpass(query: str) -> str:
    for attempt in range(12):
        resp = requests.post(OVERPASS, data={"data": query}, headers=HEADERS, timeout=1500)
        if resp.status_code == 200 and resp.text.startswith("{"):
            return resp.text
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("Overpass did not answer; keeping the existing geometry file")


def wiki_text() -> str:
    resp = requests.get(WIKI_API, params={"action": "parse", "page": WIKI_PAGE, "prop": "wikitext", "format": "json"}, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    return resp.json()["parse"]["wikitext"]["*"]


def parse_annex(text: str) -> list[dict]:
    """[{number, seat, area, seats}] from the "Wykaz okregow" table rows."""
    rows = []
    pattern = r"^\| \[\[[^\]|]*\|(\d+)\]\] \|\| \[\[([^\]|]+)(?:\|[^\]]*)?\]\] \|\| ([^|]*?) \|\| [\d&;nbsp \xa0]+ \|\| (\d+) \|\|"
    for m in re.finditer(pattern, text, re.M):
        rows.append({"number": int(m.group(1)), "seat": m.group(2).strip(), "area": m.group(3).strip(), "seats": int(m.group(4))})
    return rows


def voivodeship_totals(text: str) -> list[int]:
    """Seats per voivodeship, in VOIV_ORDER, from the page's own list."""
    found = dict(re.findall(r"\[\[województwo ([^\]|]+)\]\] – (\d+)", text))
    return [int(found[v]) for v in VOIV_ORDER]


def split_names(segment: str) -> list[str]:
    return [n.strip() for n in re.split(r",| i | oraz ", segment) if n.strip()]


def areas(area: str) -> tuple[str | None, list[str], list[str]]:
    """(whole voivodeship adjective or None, powiat adjectives, cities with powiat rights)."""
    m = re.fullmatch(r"województwo ([\w-]+)", area.strip())
    if m:
        return m.group(1), [], []
    powiats: list[str] = []
    cities: list[str] = []
    for seg in area.split(";"):
        label, sep, names = seg.partition(":")
        if not sep and seg.strip().startswith("powiat "):   # a single powiat is written "powiat poznański", without a colon
            label, names = "powiat", seg.strip()[len("powiat "):]
        label = label.strip().lower()
        target = cities if label.startswith("miast") else powiats if label.startswith("powiat") else None
        if target is None:
            raise RuntimeError(f"unrecognised segment {seg!r}")
        # Voters abroad and on ships are counted in constituency 19 (Warsaw); they have no territory.
        target.extend(re.sub(r"^miasto stołeczne ", "", n) for n in split_names(names) if n not in NO_TERRITORY)
    return None, powiats, cities


def main() -> None:
    text = cached("okregi_pl_wiki.txt", wiki_text)
    annex = parse_annex(text)
    if len(annex) != 41 or sum(a["seats"] for a in annex) != TOTAL_SEATS:
        raise RuntimeError(f"annex parse: {len(annex)} constituencies, {sum(a['seats'] for a in annex)} seats")

    # Voivodeship of each constituency from cumulative seats against the per-voivodeship totals.
    totals = voivodeship_totals(text)
    voiv_index, cum, vi = {}, 0, 0
    for a in annex:
        cum += a["seats"]
        voiv_index[a["number"]] = vi
        if cum == sum(totals[: vi + 1]):
            vi += 1
        elif cum > sum(totals[: vi + 1]):
            raise RuntimeError("constituency seats do not line up with the voivodeship totals")

    by_adj = {}
    for rel in json.loads(cached("voivodeships.json", lambda: overpass(VOIV_QUERY)))["elements"]:
        poly = relation_polygon(rel)
        if poly is not None:
            by_adj[rel["tags"].get("name", "").replace("województwo ", "")] = (rel["tags"].get("name:en", ""), poly)
    if set(VOIV_ORDER) - set(by_adj):
        raise RuntimeError(f"voivodeships missing from OSM: {sorted(set(VOIV_ORDER) - set(by_adj))}")

    powiats = []
    for rel in json.loads(cached("powiats.json", lambda: overpass(POWIAT_QUERY)))["elements"]:
        poly = relation_polygon(rel)
        if poly is None:
            continue
        pt = poly.representative_point()
        home = next((adj for adj in VOIV_ORDER if by_adj[adj][1].contains(pt)), None)
        powiats.append({"name": rel["tags"]["name"], "voiv": home, "poly": poly})
    if len(powiats) != 380:
        raise RuntimeError(f"expected 380 powiats, found {len(powiats)}")

    pieces: dict[int, list] = {}
    claimed: set[int] = set()
    for a in annex:
        voiv = VOIV_ORDER[voiv_index[a["number"]]]
        whole, powiat_names, city_names = areas(a["area"])
        if whole:
            idx = [i for i, p in enumerate(powiats) if p["voiv"] == whole]
        else:
            idx = []
            for osm_name, shown in [("powiat " + n, n) for n in powiat_names] + [(n, n) for n in city_names]:
                hits = [i for i, p in enumerate(powiats) if p["voiv"] == voiv and p["name"] == osm_name]
                if len(hits) != 1:
                    raise RuntimeError(f"constituency {a['number']} ({voiv}): {shown!r} matches {len(hits)} powiats")
                idx.extend(hits)
        dup = claimed & set(idx)
        if dup:
            raise RuntimeError(f"constituency {a['number']} re-claims powiats {[powiats[i]['name'] for i in dup]}")
        claimed |= set(idx)
        pieces[a["number"]] = [powiats[i]["poly"] for i in idx]
    if len(claimed) != 380:
        left = [p["name"] for i, p in enumerate(powiats) if i not in claimed]
        raise RuntimeError(f"{len(left)} powiats belong to no constituency: {left[:10]}")

    flat = [poly for a in annex for poly in pieces[a["number"]]]
    simplified = list(shapely.coverage_simplify(flat, SIMPLIFY))
    features, pos = [], 0
    for a in annex:
        count = len(pieces[a["number"]])
        parts = simplified[pos: pos + count]
        pos += count
        geom = shapely.union_all(parts).buffer(0.0005, resolution=2).buffer(-0.0005, resolution=2).simplify(SIMPLIFY, preserve_topology=True)
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        en = by_adj[VOIV_ORDER[voiv_index[a["number"]]]][0].replace(" Voivodeship", "")
        features.append({"type": "Feature", "id": str(a["number"]), "properties": {
            "id": str(a["number"]), "name": f"{a['seat']} (No. {a['number']})", "seat": a["seat"], "number": a["number"],
            "seats": a["seats"], "voivodeship": en}, "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} constituencies, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
