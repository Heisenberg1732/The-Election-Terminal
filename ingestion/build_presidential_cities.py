"""Builds app/static/data/pres_<key>_cities.json: the largest cities of an upcoming presidential election's country (Burundi, Kyrgyzstan, Timor-Leste), with real
coordinates, for the map's city pins (same shape as the other maps: {fips, name, lat, lon, population, is_capital, cluster_rep}).

Sources (English Wikipedia; each city's coordinates come from its own article through the MediaWiki coordinates API):
  burundi     "List of cities in Burundi" -- the ranked table of the 10 largest cities and their populations.
  kyrgyzstan  "List of cities in Kyrgyzstan" -- the table's 2023 population column (statistics committee figures); the 10 largest.
  timor       "List of cities, towns and villages in Timor-Leste" -- the page gives a population for only a few places, so only those (at most 10) are
              pinned: no place is added to fill a quota.
Nothing is written unless every kept city has coordinates.

Usage: python -m ingestion.build_presidential_cities [key ...]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from app.services.france_polling_client import parse_grid
from ingestion.atomic_write import atomic_write_json
from ingestion.build_elsalvador_cities import coordinates
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
CAPITALS = {"southsudan": "Juba", "burundi": "Gitega", "kyrgyzstan": "Bishkek", "timor": "Dili"}       # Burundi's political capital is Gitega (Bujumbura is the economic capital)
SOURCES = {
    "southsudan": "https://en.wikipedia.org/wiki/List_of_cities_in_South_Sudan",
    "burundi": "https://en.wikipedia.org/wiki/List_of_cities_in_Burundi",
    "kyrgyzstan": "https://en.wikipedia.org/wiki/List_of_cities_in_Kyrgyzstan",
    "timor": "https://en.wikipedia.org/wiki/List_of_cities,_towns_and_villages_in_Timor-Leste",
}


def num(text: str) -> int | None:
    digits = re.sub(r"[^\d]", "", re.sub(r"<[^>]*>|\{\{[^}]*\}\}", "", text))
    return int(digits) if digits else None


def burundi() -> list[tuple[str, str, int]]:
    text = fetch_wikitext("List of cities in Burundi") or ""
    out = []
    for is_header, cells in parse_grid(text[text.find("{|"): text.find("|}") + 2]):
        if is_header or len(cells) < 3:
            continue
        m, pop = LINK.search(cells[1]), num(cells[2])
        if m and pop:
            out.append((m.group(1).strip(), (m.group(2) or m.group(1)).strip(), pop))
    return out


def kyrgyzstan() -> list[tuple[str, str, int]]:
    text = fetch_wikitext("List of cities in Kyrgyzstan") or ""
    table = text[text.find("{|"): text.find("|}") + 2]
    rows = list(parse_grid(table))
    header = next((cells for is_header, cells in rows if is_header and any("2023" in c for c in cells)), None)
    if header is None:
        return []
    col = next(i for i, c in enumerate(header) if "2023" in c)
    out = []
    for is_header, cells in rows:
        if is_header or len(cells) <= col:
            continue
        m, pop = LINK.search(cells[1]), num(cells[col])
        if m and pop:
            out.append((m.group(1).strip(), (m.group(2) or m.group(1)).strip(), pop))
    return out


def timor() -> list[tuple[str, str, int]]:
    text = fetch_wikitext("List of cities, towns and villages in Timor-Leste") or ""
    out = []
    for line in text.split("\n"):
        m = re.match(r"\*\*\s*\[\[([^\]|]+)(?:\|([^\]]+))?\]\]\s*([\d,]+)\s*$", line)
        if m:
            out.append((m.group(1).strip(), (m.group(2) or m.group(1)).strip(), num(m.group(3))))
    return out


def southsudan() -> list[tuple[str, str, int]]:
    text = fetch_wikitext("List of cities in South Sudan") or ""
    out = []
    for is_header, cells in parse_grid(text[text.find("{|"): text.rfind("|}") + 2]):
        if is_header or len(cells) < 2:
            continue
        m, pop = LINK.search(cells[0]), num(re.sub(r"\(.*?\)", "", cells[1]))
        if m and pop:
            out.append((m.group(1).strip(), re.sub(r"\s*\(.*", "", (m.group(2) or m.group(1))).strip(), pop))
    return out


PARSERS = {"southsudan": southsudan, "burundi": burundi, "kyrgyzstan": kyrgyzstan, "timor": timor}


def build(key: str) -> None:
    ranked = sorted(PARSERS[key](), key=lambda r: -r[2])
    if not ranked:
        raise RuntimeError(f"{key}: no cities parsed; keeping the existing file")
    # a city whose own article has no coordinates is skipped (the next-largest takes its place) -- a place is never pinned without real coordinates
    coords = coordinates([t for t, _n, _p in ranked[:16]])
    rows = [r for r in ranked[:16] if r[0] in coords][:10]
    if not rows:
        raise RuntimeError(f"{key}: no coordinates found; keeping the existing file")
    cities = [{"fips": f"{key[:2].upper()}-" + re.sub(r"[^A-Za-z]", "", name).upper()[:6], "name": re.sub(r",.*", "", name), "lat": coords[t][0], "lon": coords[t][1],
               "population": pop, "is_capital": name == CAPITALS[key], "cluster_rep": True} for t, name, pop in rows]
    atomic_write_json(DATA / f"pres_{key}_cities.json", {"sourceUrl": SOURCES[key], "cities": cities})
    print(f"{key}: {[(c['name'], c['population']) for c in cities]}", flush=True)


if __name__ == "__main__":
    for k in (sys.argv[1:] or list(PARSERS)):
        try:
            build(k)
        except Exception as exc:
            print(f"{k}: FAILED {exc}", flush=True)
