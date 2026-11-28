"""The Israeli places the map labels: the largest localities of the CBS localities register (data.gov.il, the same register the district crosswalk uses), with its own population and coordinates.

The register gives every locality an English name, a 2023 population estimate and a coordinate in the Israeli Transverse Mercator grid (EPSG:2039: easting then northing, six digits each), converted here to
latitude/longitude. The ten largest are always labelled; the other thirty carry `cluster_rep: false`, so the map's label layer shows them only once the map is zoomed in (and never on top of each other). Judea and Samaria localities are included (they are drawn as the dashed district).

  python -m ingestion.build_israel_cities      # query data.gov.il, write app/static/data/israel_cities.json
"""
from __future__ import annotations

import sys
from pathlib import Path

from pyproj import Transformer

from ingestion.atomic_write import atomic_write_json
from ingestion.israel_locality_codes import canonical_code, fetch_records

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "israel_cities.json"
COUNT = 40
ALWAYS_SHOWN = 10                       # the ten largest are always labelled; the rest appear only when the map is zoomed in (the label layer's own zoom rule)
POPULATION = "סך הכל אוכלוסייה 2023 - ארעי"
# The names the map already used, kept for the same places (the register spells them differently).
DISPLAY_NAMES = {"Tel Aviv - Yafo": "Tel Aviv-Yafo", "Petah Tiqwa": "Petah Tikva", "Rishon LeZiyyon": "Rishon LeZion", "Bene Beraq": "Bnei Brak", "Be'er Sheva": "Beersheba",
                 "Bet Shemesh": "Beit Shemesh", "Qiryat Gat": "Kiryat Gat", "Bat Yam": "Bat Yam", "Ramat Gan": "Ramat Gan"}
CAPITAL = "Jerusalem"


def build(records: list[dict]) -> list[dict]:
    to_wgs = Transformer.from_crs(2039, 4326, always_xy=True)
    rows = []
    for rec in records:
        population = rec.get(POPULATION)
        grid = str(rec.get("קואורדינטות") or "")
        english = str(rec.get("שם יישוב באנגלית") or "").strip()
        if not population or len(grid) != 12 or not english or not grid.isdigit():
            continue
        lon, lat = to_wgs.transform(int(grid[:6]), int(grid[6:]))
        if not (29 < lat < 34 and 34 < lon < 36):
            continue
        rows.append({"code": canonical_code(rec.get("סמל יישוב", "")), "name": DISPLAY_NAMES.get(english, english.title() if english.isupper() else english), "population": int(population), "lat": round(lat, 5), "lon": round(lon, 5)})
    rows.sort(key=lambda r: -r["population"])
    return [{"fips": f"IL-{r['code']}", "name": r["name"], "lat": r["lat"], "lon": r["lon"], "population": r["population"], "is_capital": r["name"] == CAPITAL, "cluster_rep": i < ALWAYS_SHOWN} for i, r in enumerate(rows[:COUNT])]


def main() -> int:
    records, vintage, url = fetch_records()
    cities = build(records)
    atomic_write_json(OUT, {"source": f"CBS localities register ({vintage}), data.gov.il: English name, 2023 population, ITM coordinates", "cities": cities})
    print(f"{len(cities)} cities -> {OUT}: " + ", ".join(c["name"] for c in cities[:14]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
