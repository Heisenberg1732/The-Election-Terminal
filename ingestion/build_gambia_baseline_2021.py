"""Reads the Independent Electoral Commission's own sheet of the 4 December 2021 presidential results into ingestion/gambia_2021_baseline.json:
electorate, ballots cast and every candidate's votes for each of the 53 constituencies. The sheet's printed national totals must equal the sum of the
rows, or nothing is written.

Usage:
  python -m ingestion.build_gambia_baseline_2021
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

OUT_PATH = Path(__file__).resolve().parent / "gambia_2021_baseline.json"
SOURCE_URL = "https://iec.gm/wp-content/uploads/2025/07/Presidential-Election-Results-4th-December-2021.pdf"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
COLUMNS = ("barrow", "darboe", "faal", "jammeh", "kandeh", "sallah")         # the sheet's candidate columns, left to right
NATIONAL = {"electorate": 962157, "cast": 859567}

# Each constituency (the id the live feed uses) and the administrative area the Commission counts it in.
AREA_OF = {key: area for area, keys in {
    "banjul": "banjul-south banjul-central banjul-north",
    "kanifing": "latrikunda-sabiji tallinding-kunjang bundungka-kunda serekunda serekunda-west jeshwang bakau",
    "brikama": "sanneh-mentereng old-yundum busumbala kombo-south brikama-north brikama-south kombo-east foni-brefet foni-bintang foni-kansala foni-bondali foni-jarrol",
    "kerewan": "lower-nuimi upper-nuimi jokadou lower-baddibu central-baddibu illiassa sabach-sanjal",
    "mansakonko": "jarra-west jarra-central jarra-east kiang-east kiang-central kiang-west",
    "janjanbureh": "niamina-dankunku niamina-west niamina-east lower-fulladu-west janjanbureh upper-fulladu-west lower-saloum upper-saloum nianija niani sami",
    "basse": "jimara basse tumana kantora sandu wulli-west wulli-east",
}.items() for key in keys.split()}

# NAME electorate cast turnout% then six (votes percent%) pairs
ROW = re.compile(r"^([A-Z][A-Z ]+?)\s+([\d,]+)\s+([\d,]+)\s+[\d.]+%\s+" + r"\s+".join([r"([\d,]+)\s+[\d.]+%"] * len(COLUMNS)) + r"\s*$")


def parse(text: str) -> dict:
    """{constituency id: {electorate, cast, votes: {candidate: n}}}. Area subtotal rows share a constituency's name (Janjanbureh), so a row is taken as
    a constituency only when its votes are not the sum of the rows already read for its area."""
    rows: dict[str, dict] = {}
    for line in text.splitlines():
        found = ROW.match(line.strip())
        if not found:
            continue
        name, *numbers = found.groups()
        key = name.strip().lower().replace(" ", "-")
        if key not in AREA_OF:
            continue
        electorate, cast, *votes = (int(v.replace(",", "")) for v in numbers)
        read = [r for k, r in rows.items() if AREA_OF[k] == AREA_OF[key]]
        if read and electorate == sum(r["electorate"] for r in read) and cast == sum(r["cast"] for r in read):
            continue                                                       # the area's subtotal
        rows[key] = {"electorate": electorate, "cast": cast, "votes": dict(zip(COLUMNS, votes))}
    if set(rows) != set(AREA_OF):
        raise ValueError(f"constituencies missing from the sheet: {sorted(set(AREA_OF) - set(rows))}")
    totals = {field: sum(r[field] for r in rows.values()) for field in ("electorate", "cast")}
    if totals != NATIONAL:
        raise ValueError(f"the rows add up to {totals}, the sheet prints {NATIONAL}")
    return rows


def main() -> None:
    from pypdf import PdfReader

    response = requests.get(SOURCE_URL, headers=HEADERS, timeout=90)
    response.raise_for_status()
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(response.content)).pages)
    rows = parse(text)
    atomic_write_json(OUT_PATH, {"electionDate": "2021-12-04", "source": SOURCE_URL, "constituencies": dict(sorted(rows.items()))})
    print(f"Wrote {OUT_PATH.name}: {len(rows)} constituencies, {sum(r['cast'] for r in rows.values()):,} ballots")


if __name__ == "__main__":
    main()
