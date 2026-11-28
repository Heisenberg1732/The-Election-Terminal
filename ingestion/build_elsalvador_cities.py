"""Builds app/static/data/elsalvador_cities.json: the 10 largest cities of El Salvador (with coordinates) for the presidential map's city pins.

Source: the "Cities" table of English Wikipedia's "List of cities in El Salvador" (populations from World Population Review, 2024); each city's
coordinates come from its own Wikipedia article through the MediaWiki coordinates API. The 10 cities with the largest population are kept, in
the shape the other maps' city pins use ({fips, name, lat, lon, population, is_capital, cluster_rep}). Nothing is written unless 10 cities with
coordinates were found.

Usage: python -m ingestion.build_elsalvador_cities
"""
from __future__ import annotations

import re
from pathlib import Path

import requests

from app.services.france_polling_client import parse_grid
from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "elsalvador_cities.json"
PAGE_TITLE = "List of cities in El Salvador"
API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
TOP_N = 10


def parse_cities(wikitext: str) -> list[tuple[str, str, int]]:
    """[(article title, display name, population)] from the Cities table."""
    start = wikitext.find("==Cities==")
    end = wikitext.find("==Towns==", start)
    section = wikitext[start:end]
    out = []
    for is_header, cells in parse_grid(section[section.find("{|"): section.rfind("|}") + 2]):
        if is_header or len(cells) < 2:
            continue
        link = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", cells[0])
        pop = re.sub(r"[^\d]", "", cells[1])
        if not link or not pop:
            continue
        title = link.group(1).strip()
        shown = re.sub(r"'''|\[\[|\]\]", "", link.group(2) or title)
        out.append((title, re.sub(r",\s*El Salvador$", "", shown).strip(), int(pop)))
    return out


def coordinates(titles: list[str]) -> dict[str, tuple[float, float]]:
    resp = requests.get(API, params={"action": "query", "prop": "coordinates", "titles": "|".join(titles), "redirects": 1, "coprimary": "all",
                                     "colimit": "max", "format": "json"}, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    q = resp.json()["query"]
    rename = {m["from"]: m["to"] for k in ("normalized", "redirects") for m in q.get(k, [])}
    found = {p["title"]: (p["coordinates"][0]["lat"], p["coordinates"][0]["lon"]) for p in q["pages"].values() if p.get("coordinates")}
    out = {}
    for t in titles:
        final = rename.get(rename.get(t, t), rename.get(t, t))
        if final in found:
            out[t] = found[final]
    return out


def main() -> None:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the El Salvador city list")
    cities = sorted(parse_cities(text), key=lambda c: -c[2])[:TOP_N]
    coords = coordinates([t for t, _n, _p in cities])
    result = [{"fips": "SV-" + re.sub(r"[^A-Za-z]", "", name).upper()[:6], "name": name, "lat": coords[t][0], "lon": coords[t][1], "population": pop,
               "is_capital": name == "San Salvador", "cluster_rep": True} for t, name, pop in cities if t in coords]
    if len(result) != TOP_N:
        raise RuntimeError(f"found {len(result)} of {TOP_N} cities with coordinates; keeping the existing elsalvador_cities.json")
    atomic_write_json(OUT, {"sourceUrl": "https://en.wikipedia.org/wiki/List_of_cities_in_El_Salvador", "cities": result})
    print("Wrote", [(c["name"], c["population"]) for c in result])


if __name__ == "__main__":
    main()
