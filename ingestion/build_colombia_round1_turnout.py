"""Adds a real, complete per-department total-votes figure to
app/static/data/colombia_departments.geojson's own round1 properties --
the Tree Map weight Round 1 was missing (see renderColombiaCountry in
map_app.js).

Colombia's own real per-department candidate list (round1.candidates) ends
in an "others_pct" bucket never broken into individual real votes, so
simply summing those listed candidates would UNDERCOUNT a department's
real total (confirmed: Antioquia's own listed candidates + others_pct only
reach 98.1%). Unlike Peru's own equivalent table (see
build_peru_round1_turnout.py, which instead uses a separate real Turnout
column), Colombia's own English Wikipedia "2026 Colombian presidential
election" article's "By department" results table has no hidden bucket at
all once every one of its own 6 real metrics is included: the 4 named
candidates, "Others", AND "Invalid or Blank votes" EACH carry their own
real Votes count there, not just a percentage. Summing all 6 real counts
per department is therefore itself a real, complete total -- no inference
from a percentage needed (confirmed: Antioquia's own 6 real counts sum to
3,209,520).

User-reported, 2026-10-08: Colombia's Tree Map tiles looked "even across
the board" in Round 1 (the real, honest Tier 3 equal-size fallback, since
no real complete total existed for it at the time) when real vote totals
are in fact drastically different department to department. This real
summed total fixes that -- Round 1 now gets a real Tier 2 weight, same as
Round 2 (which already had one: a real, complete 2-candidate sum with no
hidden bucket).

Usage:
  python -m ingestion.build_colombia_round1_turnout
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import requests

API = "https://en.wikipedia.org/w/api.php"
PAGE_TITLE = "2026 Colombian presidential election"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}
GEOJSON_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "colombia_departments.geojson"

# The one real name mismatch between the Wikipedia table's own row label
# and this app's own geojson feature name (everything else matches once
# accents are stripped) -- both real names for the real same archipelago
# department (CO-SAP), confirmed by cross-referencing against
# COLOMBIA_INSET_REGIONS' own real CO-SAP id in map_app.js.
NAME_OVERRIDES = {"San Andrés": "San Andrés and Providencia"}


def fetch_by_department_table() -> str:
    resp = requests.get(API, params={
        "action": "parse", "page": PAGE_TITLE, "prop": "wikitext", "format": "json",
    }, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    wikitext = resp.json()["parse"]["wikitext"]["*"]
    idx = wikitext.find("=== By department ===")
    table_start = wikitext.find("{|", idx)
    table_end = wikitext.find("|}", table_start)
    if table_start == -1 or table_end == -1:
        raise RuntimeError("Could not find the real 'By department' results table on the live page")
    return wikitext[table_start:table_end]


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def parse_total_votes_by_department(table_text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in table_text.split("|-"):
        m = re.search(r'\| style="text-align:left;"\|(?:\[\[[^|\]]*\|([^\]]+)\]\]|\[\[([^\]]+)\]\])\s*\n', row)
        if not m:
            continue
        name = (m.group(1) or m.group(2)).strip()
        # Must start with a digit -- a bare "[\d,]+" also matches a lone
        # comma with no digit at all (confirmed live: stripping a display
        # name like "Amazonas" out of "[[Amazonas Department, Colombia|
        # Amazonas]]" leaves the first occurrence's own trailing comma,
        # "Department, Colombia|Amazonas]]", which [\d,]+ alone wrongly
        # matched as its own spurious 13th "number").
        nums = [n for n in re.findall(r"\d[\d,]*\.?\d*%?", row.replace(name, "", 1)) if n]
        if len(nums) != 12:  # 6 real Votes/% pairs
            continue
        vote_cells, pct_cells = nums[0::2], nums[1::2]
        if any("%" in v or "%" not in p for v, p in zip(vote_cells, pct_cells)):
            continue
        out[name] = sum(int(v.replace(",", "")) for v in vote_cells)
    return out


def merge_into_geojson(total_by_name: dict[str, int]) -> int:
    total_by_name = dict(total_by_name)
    total_by_name.pop("Consulates", None)  # overseas vote -- not a colombia_departments.geojson feature
    total_by_ascii_name = {strip_accents(k): v for k, v in total_by_name.items()}

    with open(GEOJSON_PATH, encoding="utf-8") as f:
        geojson = json.load(f)

    updated = 0
    missing = []
    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        lookup_name = NAME_OVERRIDES.get(name, name)
        total = total_by_ascii_name.get(strip_accents(lookup_name))
        if total is None:
            missing.append((feature["id"], name))
            continue
        feature["properties"]["round1"]["total_votes"] = total
        updated += 1

    if missing:
        raise RuntimeError(f"No real match found for: {missing} -- aborting rather than writing a partial/guessed total")

    with open(GEOJSON_PATH, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)
    return updated


if __name__ == "__main__":
    table = fetch_by_department_table()
    totals = parse_total_votes_by_department(table)
    updated = merge_into_geojson(totals)
    print(f"Updated {updated} real departments with round1.total_votes")
