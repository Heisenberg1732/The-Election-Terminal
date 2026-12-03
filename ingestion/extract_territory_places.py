"""Cities and villages of the three territories electing a governor in 2026, for the map's city pins (the U.S. rule: a state shows its ten most populous places and its capital).

The Census Bureau's gazetteer and population estimates the state pins use leave Guam, the Virgin Islands and the Northern Marianas out, so the figures are the 2020 Island Areas census counts as
Wikipedia reports them: Guam's village table, and each town's own article (its infobox population) for the other two. A town whose article states no population or position is left out, never guessed.
Guam's pins stand at a point inside each village's Census boundary.

Writes ingestion/territory_data/places.json; load_territory_governors loads it. Run: python -m ingestion.extract_territory_places
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ingestion" / "territory_data" / "places.json"
UA = "ElectionTerminal/1.0 (territory city pins)"
GUAM_TABLE = "Villages_of_Guam"
CAPITALS = {"66": "Hagåtña", "78": "Charlotte Amalie", "69": "Capitol Hill"}
TOWNS = {          # state FIPS -> {shown name: article title}
    "78": {"Charlotte Amalie": "Charlotte Amalie, U.S. Virgin Islands", "Christiansted": "Christiansted, U.S. Virgin Islands", "Frederiksted": "Frederiksted, U.S. Virgin Islands",
           "Cruz Bay": "Cruz Bay, U.S. Virgin Islands"},
    "69": {"Garapan": "Garapan", "Capitol Hill": "Capitol Hill, Saipan", "Chalan Kanoa": "Chalan Kanoa", "San Antonio": "San Antonio, Saipan", "Kagman": "Kagman",
           "Koblerville": "Koblerville", "Susupe": "Susupe, Saipan", "San Jose": "San Jose, Tinian", "Songsong": "Songsong Village", "San Vicente": "San Vicente, Saipan"},
}


def wikitext(title: str) -> str | None:
    url = "https://en.wikipedia.org/w/index.php?" + urllib.parse.urlencode({"title": title.replace(" ", "_"), "action": "raw"})
    for wait in (0, 5, 20):
        time.sleep(1.5 + wait)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as response:
                text = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            continue
        redirect = re.match(r"#REDIRECT\s*:?\s*\[\[([^\]#|]+)", text, re.I)
        return wikitext(redirect.group(1)) if redirect else text
    return None


def coordinates(text: str) -> tuple[float, float] | None:
    m = re.search(r"\{\{[Cc]oord\|([^}]*)\}\}", text)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split("|")]
    numbers, out = [], []
    for part in parts:
        if re.fullmatch(r"-?\d+(\.\d+)?", part):
            numbers.append(float(part))
        elif part in ("N", "S", "E", "W"):
            value = sum(n / 60 ** i for i, n in enumerate(numbers)) if numbers else None
            if value is None:
                return None
            out.append(-value if part in ("S", "W") else value)
            numbers = []
        else:
            break
    if len(out) == 2:
        return out[0], out[1]
    return (numbers[0], numbers[1]) if len(numbers) >= 2 and not out else None


def infobox_population(text: str) -> int | None:
    m = re.search(r"\|\s*population_total\s*=\s*([\d,]+)", text)
    return int(m.group(1).replace(",", "")) if m else None


def fold(name: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()


def guam() -> list[dict]:
    import geopandas as gpd

    text = wikitext(GUAM_TABLE) or ""
    table = text[text.index("{|"):]
    populations = {}
    for row in table.split("\n|-"):
        link = re.search(r"\[\[(?:[^\]|]*\|)?([^\]|]+)\]\]", row)
        cells = [c.strip() for c in re.split(r"\|\||\n\|", row)]
        figures = [c for c in cells if re.fullmatch(r"\d{1,3}(,\d{3})+|\d+", c)]
        if link and figures:
            populations[fold(link.group(1))] = int(figures[0].replace(",", ""))          # the first whole number of a row is the 2020 count (the areas are decimals)
    shapes = gpd.read_file(next((ROOT / "data" / "boundaries" / "cb_us_cousub_500k").glob("*.shp"))).to_crs(4326)
    out = []
    for _, row in shapes[shapes.STATEFP == "66"].iterrows():
        name = row["NAME"]
        found = [populations[fold(name)]] if fold(name) in populations else [v for k, v in populations.items() if k.startswith(fold(name)[:5])]
        if len(found) != 1:
            raise RuntimeError(f"Guam village {name!r}: {len(found)} table rows match")
        point = row.geometry.representative_point()
        out.append({"name": name, "lat": round(point.y, 5), "lon": round(point.x, 5), "population": found[0], "source": f"https://en.wikipedia.org/wiki/{GUAM_TABLE}"})
    return out


def towns(state_fips: str) -> list[dict]:
    out = []
    for name, title in TOWNS[state_fips].items():
        text = wikitext(title)
        position, population = (coordinates(text), infobox_population(text)) if text else (None, None)
        if not position or not population:
            print("  left out (no stated population or position):", name)
            continue
        out.append({"name": name, "lat": round(position[0], 5), "lon": round(position[1], 5), "population": population, "source": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))})
    return out


if __name__ == "__main__":
    data = {"capitals": CAPITALS, "places": {"66": guam(), "78": towns("78"), "69": towns("69")}}
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    for fips, places in data["places"].items():
        print(fips, len(places), sorted(((p["population"], p["name"]) for p in places), reverse=True)[:4])
