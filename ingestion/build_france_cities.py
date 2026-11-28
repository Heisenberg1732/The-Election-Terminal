"""Builds app/static/data/france_cities.json: France's 10 most populous communes, for the city pins on the France
map (same "top 10 cities + capital" convention as the other country maps).

Source: geo.api.gouv.fr (the French government's geographic API), which serves INSEE's legal populations and each
commune's centre point. Ranking is by that population; Paris is flagged as the capital. Nothing is hardcoded:
re-run to refresh after INSEE publishes new populations.

Usage: python -m ingestion.build_france_cities
"""
from __future__ import annotations

from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "france_cities.json"
URL = "https://geo.api.gouv.fr/communes"
TOP_N = 10


def pick_top(communes: list[dict], n: int = TOP_N) -> list[dict]:
    ranked = sorted((c for c in communes if c.get("population") and c.get("centre")), key=lambda c: -c["population"])
    out = []
    for c in ranked[:n]:
        lon, lat = c["centre"]["coordinates"]
        out.append({"fips": f"FR-{c['code']}", "name": c["nom"], "lat": lat, "lon": lon, "population": c["population"],
                    "is_capital": c["nom"] == "Paris", "cluster_rep": True})
    return out


def main() -> None:
    r = requests.get(URL, params={"fields": "nom,code,population,centre", "format": "json", "geometry": "centre"}, timeout=120)
    r.raise_for_status()
    cities = pick_top(r.json())
    if len(cities) != TOP_N:
        raise RuntimeError(f"expected {TOP_N} cities, got {len(cities)}")
    atomic_write_json(OUT, {"sourceUrl": "https://geo.api.gouv.fr/communes (INSEE populations)", "cities": cities})
    print("Wrote france_cities.json:", ", ".join(c["name"] for c in cities))


if __name__ == "__main__":
    main()
