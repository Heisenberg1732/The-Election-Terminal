"""Adds a real, complete per-department total-votes figure to
app/static/data/peru_regions.geojson's own round1 properties -- the Tree
Map weight Round 1 was missing (see renderPeruCountry in map_app.js).

Peru's own real per-department candidate list (round1.candidates) ends in
an "others_pct" bucket never broken into individual real votes, so simply
summing those listed candidates would UNDERCOUNT a department's real
total (confirmed: Puno's own listed candidates sum to just 65.6% of its
real total). This app never infers a vote count from a bare percentage --
but a real, independently-published, COMPLETE total already exists on the
exact same English Wikipedia "2026 Peruvian general election" article
this app's own round1 candidate data was built from: its "By department"
results table's own real "Turnout" column (a raw voter count, not a
percentage). Confirmed internally consistent, not just trusted blindly:
Amazonas's own listed-candidate votes (163,482) + blank (36,318) +
invalid (15,329) sum to exactly 215,129 -- its own real Turnout figure.

"Lima Province" (PE-LMA*) gets the exact same real Lima total as "Lima"
(PE-LIM) -- not a guess, but matching the real duplication
peru_regions.geojson's own round1.candidates/others_pct already use for
these two features (both already carry byte-identical values: Lima
Province is a second cartographic shape for the one real "Lima"
department result, not a separate electoral unit with its own distinct
data).

User-reported, 2026-10-08: Peru's Tree Map tiles looked "even across the
board" in Round 1 (the real, honest Tier 3 equal-size fallback, since no
real complete total existed for it at the time) when real vote totals are
in fact drastically different department to department. This real Turnout
figure fixes that -- Round 1 now gets a real Tier 2 weight, same as Round
2 (which already had one: a real, complete 2-candidate sum with no hidden
bucket).

Usage:
  python -m ingestion.build_peru_round1_turnout
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import requests

API = "https://en.wikipedia.org/w/api.php"
PAGE_TITLE = "2026 Peruvian general election"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}
GEOJSON_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "peru_regions.geojson"


def fetch_by_department_table() -> str:
    resp = requests.get(API, params={
        "action": "parse", "page": PAGE_TITLE, "prop": "wikitext", "format": "json",
    }, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    wikitext = resp.json()["parse"]["wikitext"]["*"]
    idx = wikitext.find("By department")
    table_start = wikitext.find("{|", idx)
    table_end = wikitext.find("|}", table_start)
    if table_start == -1 or table_end == -1:
        raise RuntimeError("Could not find the real 'By department' results table on the live page")
    return wikitext[table_start:table_end]


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def parse_turnout_by_department(table_text: str) -> dict[str, int]:
    # Confirmed live: Tumbes's own Turnout cell uses "141&nbsp;754" (a
    # non-breaking-space thousands separator) instead of the comma every
    # other row/cell in this table uses -- normalized here so it parses as
    # the same real number, not truncated to just "754".
    table_text = table_text.replace("&nbsp;", ",")
    out: dict[str, int] = {}
    for row in table_text.split("|-"):
        m = re.search(r'! scope="row" \| (?:\[\[[^|\]]*\|([^\]]+)\]\]|\[\[([^\]]+)\]\]|(\S.*\S))\s*\n', row)
        if not m:
            continue
        name = (m.group(1) or m.group(2) or m.group(3)).strip()
        # Must start with a digit -- a bare "[\d,]+" can also match a lone
        # comma left behind once `name` is stripped out of a wikilink like
        # "[[Amazonas Department, Colombia|Amazonas]]" (confirmed live
        # while building this same technique for Colombia's own script).
        nums = [n for n in re.findall(r"\d[\d,]*\.?\d*%?", row.replace(name, "", 1)) if n]
        if len(nums) < 2:
            continue
        turnout_voters_raw, turnout_pct_raw = nums[-2], nums[-1]
        if "%" in turnout_voters_raw or "%" not in turnout_pct_raw:
            continue  # not a real department row (e.g. a leftover header fragment)
        out[name] = int(turnout_voters_raw.replace(",", ""))
    return out


def merge_into_geojson(turnout_by_name: dict[str, int]) -> int:
    turnout_by_name = dict(turnout_by_name)
    turnout_by_name.pop("Peruvians abroad", None)  # overseas vote -- not a peru_regions.geojson feature
    turnout_by_ascii_name = {strip_accents(k): v for k, v in turnout_by_name.items()}

    with open(GEOJSON_PATH, encoding="utf-8") as f:
        geojson = json.load(f)

    updated = 0
    missing = []
    for feature in geojson["features"]:
        name = feature["properties"]["name"]
        lookup_name = "Lima" if name == "Lima Province" else name
        total = turnout_by_ascii_name.get(strip_accents(lookup_name))
        if total is None:
            missing.append((feature["id"], name))
            continue
        feature["properties"]["round1"]["total_votes"] = total
        updated += 1

    if missing:
        raise RuntimeError(f"No real Turnout match found for: {missing} -- aborting rather than writing a partial/guessed total")

    with open(GEOJSON_PATH, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)
    return updated


if __name__ == "__main__":
    table = fetch_by_department_table()
    turnout = parse_turnout_by_department(table)
    updated = merge_into_geojson(turnout)
    print(f"Updated {updated}/{len(turnout) - 1} real departments with round1.total_votes (plus Lima Province's own duplicate)")
