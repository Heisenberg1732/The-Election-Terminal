"""Code-first crosswalk: Israeli locality code -> the program's district shape, from the Central Bureau of Statistics' own locality register (improvements.txt, "ISRAEL: RELIABLE GEOGRAPHIC RESULTS").

The CEC's locality results carry the locality code (`סמל ישוב`), the same code the CBS register publishes (`סמל יישוב`) together with the locality's OFFICIAL district. Joining on the code is exact and needs no
names or coordinates. The CBS file used is data.gov.il's "localities in Israel" register (the newest vintage, recorded in the output), read through its datastore.

CBS district codes -> the existing shape ids (the meaning of each code is read from the register's own district-name column, not assumed from the number):
    1 Jerusalem -> ISR-3058   2 Northern -> ISR-3056   3 Haifa -> ISR-3054   4 Central -> ISR-3055   5 Tel Aviv -> ISR-3057   6 Southern -> ISR-3053
    7 Judea and Samaria -> ISR-JS, the West Bank shape drawn with a dashed disputed-territory border
A locality in the register but absent from the CEC's election roster, or the reverse, is reported (see coverage), not guessed.

  python -m ingestion.israel_locality_codes      # fetch the register, write data/israel_locality_codes.json and print the coverage against the previous Knesset's locality results
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "israel_locality_codes.json"
PACKAGE = "https://data.gov.il/api/3/action/package_show?id=localities-in-israel"
DATASTORE = "https://data.gov.il/api/3/action/datastore_search"
USER_AGENT = "TheElectionTerminal/1.0 (public election map; locality register; contact via the repository owner)"

# CBS district code -> (district name as the register spells it in Hebrew, shape id). The name is checked against the file, so a renumbering cannot silently remap a district.
DISTRICTS = {
    1: ("ירושלים", "ISR-3058"),
    2: ("הצפון", "ISR-3056"),
    3: ("חיפה", "ISR-3054"),
    4: ("המרכז", "ISR-3055"),
    5: ("תל אביב", "ISR-3057"),
    6: ("הדרום", "ISR-3053"),
    7: ("אזור יהודה ושומרון", "ISR-JS"),
}
OUTSIDE: dict[int, str] = {}                  # every CBS district is drawn (7, Judea and Samaria, as a disputed-territory shape: ingestion/build_israel_west_bank.py)
COL_CODE, COL_NAME, COL_EN = "סמל יישוב", "שם יישוב", "שם יישוב באנגלית"
COL_DISTRICT_CODE, COL_DISTRICT_NAME = "סמל מחוז", "שם מחוז"


def canonical_code(value) -> str:
    """Locality codes are identifiers: digits only, no leading zeros, kept as text."""
    text = str(value).strip().split(".")[0]
    return str(int(text)) if text.isdigit() else text


def build_table(records: list[dict], vintage: str, source_url: str) -> dict:
    localities: dict[str, dict] = {}
    for rec in records:
        code = canonical_code(rec.get(COL_CODE, ""))
        if not code or code in localities:
            continue
        district = rec.get(COL_DISTRICT_CODE)
        entry = {"name": str(rec.get(COL_NAME, "")).strip(), "en": rec.get(COL_EN), "officialDistrictCode": district, "officialDistrictName": rec.get(COL_DISTRICT_NAME), "subDistrict": rec.get("סמל נפה"), "naturalRegion": rec.get("אזור טבעי"), "shapeId": None, "reason": None}
        if district in DISTRICTS:
            expected_name, shape_id = DISTRICTS[district]
            if str(rec.get(COL_DISTRICT_NAME, "")).strip() == expected_name:
                entry["shapeId"] = shape_id
            else:
                entry["reason"] = f"district code {district} is named {rec.get(COL_DISTRICT_NAME)!r}, not {expected_name!r}: not mapped"
        elif district in OUTSIDE:
            entry["reason"] = OUTSIDE[district]
        else:
            entry["reason"] = f"no official district code ({district!r})"
        localities[code] = entry
    return {"source": "CBS localities register (data.gov.il)", "sourceUrl": source_url, "vintage": vintage, "districtShapes": {str(k): v[1] for k, v in DISTRICTS.items()}, "localities": localities}


def fetch_records() -> tuple[list[dict], str, str]:
    package = requests.get(PACKAGE, headers={"User-Agent": USER_AGENT}, timeout=60).json()["result"]
    resources = [r for r in package["resources"] if "היישובים" in r["name"] and r.get("datastore_active")]
    newest = max(resources, key=lambda r: int("".join(ch for ch in r["name"] if ch.isdigit()) or 0))
    records, offset = [], 0
    while True:
        page = requests.get(DATASTORE, params={"resource_id": newest["id"], "limit": 1000, "offset": offset}, headers={"User-Agent": USER_AGENT}, timeout=60).json()["result"]["records"]
        if not page:
            return records, newest["name"], newest.get("url", "")
        records += page
        offset += 1000


def election_roster(knesset_number: int | None = None) -> list[dict]:
    """The locality rows (code, name, valid votes) of the newest published Knesset per-locality results: a previous election's roster is a seed to check coverage against, not the current roster."""
    package = requests.get("https://data.gov.il/api/3/action/package_show?id=votes-knesset", headers={"User-Agent": USER_AGENT}, timeout=60).json()["result"]
    named = [r for r in package["resources"] if "ישובים" in r["name"] and "לפי" in r["name"]]
    newest = max(named, key=lambda r: int("".join(ch for ch in r["name"].split("ה-")[1][:3] if ch.isdigit())))
    rows, offset = [], 0
    while True:
        page = requests.get(DATASTORE, params={"resource_id": newest["id"], "limit": 1000, "offset": offset}, headers={"User-Agent": USER_AGENT}, timeout=60).json()["result"]["records"]
        if not page:
            return rows
        rows += page
        offset += 1000


def coverage(table: dict, roster: list[dict]) -> dict:
    """How much of a roster's valid votes (and how many of its localities) the table maps to a district, with the reason for every kind of non-mapping. Disjoint categories, each row counted once."""
    buckets = {"mapped": [0, 0], "outside_footprint": [0, 0], "not_in_register": [0, 0], "special_or_no_code": [0, 0]}
    unknown: list[tuple[int, str]] = []
    for row in roster:
        votes = int(row.get("כשרים") or 0)
        code = canonical_code(row.get("סמל ישוב", ""))
        entry = table["localities"].get(code)
        if entry is None:
            key = "special_or_no_code" if "מעטפות" in str(row.get("שם ישוב", "")) or not code or code == "0" else "not_in_register"
            if key == "not_in_register":
                unknown.append((votes, row.get("שם ישוב")))
        elif entry["shapeId"]:
            key = "mapped"
        else:
            key = "outside_footprint"
        buckets[key][0] += 1
        buckets[key][1] += votes
    total = sum(v for _, v in buckets.values())
    return {"localities": {k: v[0] for k, v in buckets.items()}, "validVotes": {k: v[1] for k, v in buckets.items()}, "mappedShareOfValidVotes": (buckets["mapped"][1] / total) if total else None,
            "largestUnregistered": sorted(unknown, reverse=True)[:12]}


def main() -> int:
    records, vintage, url = fetch_records()
    table = build_table(records, vintage, url)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
    report = coverage(table, election_roster())
    print(f"{len(table['localities'])} localities from {vintage}; against the previous Knesset's roster: {json.dumps(report, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
