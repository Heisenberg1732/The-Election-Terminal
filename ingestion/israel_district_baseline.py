"""Each Israeli district's expected valid votes, from the previous Knesset election's own per-locality results (data.gov.il "votes-knesset", the newest published Knesset).

The CEC's 2026 export lists only the localities that have reported, so a district's total still to come is not in it. The baseline supplies the missing denominator: every locality of the previous election
joined by LOCALITY CODE to the CBS register's district (data/israel_locality_codes.json, the same crosswalk the live shading uses), summed to {district shape id: {eligible, cast, valid}}. The builder scales it by the
change in the national electorate, so a district's counted share is an ESTIMATE (ballots cast so far over the valid votes expected there), never a published figure.

  python -m ingestion.israel_district_baseline      # query data.gov.il, write data/israel_district_baseline.json
"""
from __future__ import annotations

import json
import sys

from ingestion.atomic_write import atomic_write_json
from ingestion.israel_locality_codes import canonical_code, election_roster
from ingestion.israel_locality_districts import CODES_PATH, ROOT

OUT = ROOT / "data" / "israel_district_baseline.json"


def build(roster: list[dict], codes: dict) -> dict:
    districts: dict[str, dict[str, int]] = {}
    national_eligible = national_cast = 0
    for row in roster:
        eligible, cast, valid = int(row.get("בזב") or 0), int(row.get("מצביעים") or 0), int(row.get("כשרים") or 0)
        national_eligible += eligible
        national_cast += cast
        entry = codes.get(canonical_code(row.get("סמל ישוב", "")))
        shape_id = entry.get("shapeId") if entry else None
        if shape_id:
            slot = districts.setdefault(shape_id, {"eligible": 0, "cast": 0, "valid": 0})
            slot["eligible"] += eligible
            slot["cast"] += cast
            slot["valid"] += valid
    return {"districts": districts, "nationalEligible": national_eligible, "nationalCast": national_cast}


def main() -> int:
    codes = json.loads(CODES_PATH.read_text(encoding="utf-8"))["localities"]
    table = build(election_roster(), codes)
    table["source"] = "data.gov.il votes-knesset, newest published Knesset, per locality (בזב, מצביעים), joined by locality code to the CBS district"
    atomic_write_json(OUT, table)
    print({k: v for k, v in table["districts"].items()}, table["nationalEligible"], table["nationalCast"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
