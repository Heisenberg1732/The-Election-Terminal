"""Builds app/static/data/bulgaria_cities.json: Bulgaria's ten largest cities, the pins the presidential map shows.

Source: English Wikipedia's "List of cities and towns in Bulgaria" -- its ranked table, with the National Statistical Institute's 31 December 2024 official population for each town (the table's
last population column; the 2021 census is the one before it). The first ten rows of the ranking are the ten largest. Each city's coordinates are its own Wikipedia article's (MediaWiki
`coordinates` property), never typed in. Sofia is the capital.

Usage: python -m ingestion.build_bulgaria_cities
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "bulgaria_cities.json"
PAGE = "List of cities and towns in Bulgaria"
API = "https://en.wikipedia.org/w/api.php"
TOP = 10
USER_AGENT = "TheElectionTerminal/1.0 (election map; contact via repository)"


def parse_top_cities(wikitext: str, limit: int = TOP) -> list[dict]:
    """[{rank, title, name, population}] for the first `limit` ranked rows; the population is the table's last population column (2024 official)."""
    table = wikitext[wikitext.index("{|class=\"wikitable sortable\""):]
    out = []
    for row in re.split(r"\n\|-align=\"center\"\n", table)[1:]:
        row = re.sub(r"<ref.*?(</ref>|/>)", "", row, flags=re.S)
        row = re.sub(r"\[\[File:[^\]]*\]\]", "", row)
        rank = re.match(r"\s*\|\s*(\d+)\s*\|\|", row)
        link = re.search(r"'''\[\[([^\]|]+)(?:\|([^\]]+))?\]\]'''", row)
        numbers = [int(re.sub(r"\D", "", n)) for n in re.findall(r"\d{1,3}(?:,\d{3})+", row)]
        if not rank or not link or len(numbers) < 2:
            continue
        out.append({"rank": int(rank.group(1)), "title": link.group(1), "name": (link.group(2) or link.group(1)).split(",")[0].strip(), "population": numbers[-1]})
        if len(out) == limit:
            break
    return out


def coordinates(titles: list[str]) -> dict[str, tuple[float, float]]:
    resp = requests.get(API, params={"action": "query", "prop": "coordinates", "titles": "|".join(titles), "format": "json", "formatversion": 2, "redirects": 1},
                        headers={"User-Agent": USER_AGENT}, timeout=60)
    resp.raise_for_status()
    data = resp.json()["query"]
    redirected = {r["from"]: r["to"] for r in data.get("redirects", [])}
    found = {p["title"]: (p["coordinates"][0]["lat"], p["coordinates"][0]["lon"]) for p in data["pages"] if p.get("coordinates")}
    return {t: found[redirected.get(t, t)] for t in titles if redirected.get(t, t) in found}


def build(wikitext: str) -> list[dict]:
    cities = parse_top_cities(wikitext)
    if len(cities) < TOP:
        raise RuntimeError(f"only {len(cities)} ranked cities parsed")
    where = coordinates([c["title"] for c in cities])
    missing = [c["title"] for c in cities if c["title"] not in where]
    if missing:
        raise RuntimeError(f"no coordinates for {missing}")
    return [
        {"fips": f"BG-{c['name'].upper().replace(' ', '-')}", "name": c["name"], "lat": where[c["title"]][0], "lon": where[c["title"]][1], "population": c["population"],
         "is_capital": c["rank"] == 1, "cluster_rep": True}
        for c in cities
    ]


def main() -> None:
    wikitext = fetch_wikitext(PAGE)
    if not wikitext:
        raise RuntimeError("could not read the Wikipedia list")
    cities = build(wikitext)
    atomic_write_json(OUT, {"asOf": datetime.now(timezone.utc).date().isoformat(), "source": f"https://en.wikipedia.org/wiki/{PAGE.replace(' ', '_')}", "cities": cities})
    print(f"Wrote bulgaria_cities.json: {', '.join(c['name'] for c in cities)}")


if __name__ == "__main__":
    main()
