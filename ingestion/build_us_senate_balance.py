"""Builds app/static/data/us_senate_balance.json -- the real, current
pre-2026 US Senate balance-of-power context (see app/services/us_senate_
balance_client.py's own module docstring for the full real source/scope
detail) used by the "seats up for grabs" bar on the US Senate national
map only (see app/api/routes_map.py's own caller).

Same "static/data/*.json, fetched directly by the frontend" convention
every international country map in this app already uses -- this file
just happens to describe the US Senate's own real starting composition
rather than a foreign election.

Usage:
  python -m ingestion.build_us_senate_balance
"""
from __future__ import annotations

import json
from pathlib import Path

from app.services import us_senate_balance_client as client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def build_and_write() -> dict | None:
    balance = client.fetch_senate_balance()
    if balance is None:
        print("  WARNING: real Senate balance fetch/parse failed -- leaving any existing file in place, not overwriting with a guess")
        return None
    result = {
        "totalSeats": balance.total_seats,
        "seatsUp": balance.seats_up,
        "majoritySeats": balance.majority_seats,
        # Plain "democratic"/"republican" (not "democraticCaucus") --
        # matches app/static/data/us_house_balance.json's own field
        # names (see build_us_house_balance.py) so both chambers' JSON
        # share one render function in map_app.js. Each side is already
        # real caucus-adjusted at this ingestion step: the Senate's 2
        # real independents both caucus Democratic (see us_senate_
        # balance_client.py's own docstring), so that real adjustment
        # lives in the "democratic" total here; the House's own real
        # independent caucuses Republican instead (see us_house_balance_
        # client.py's own docstring), so ITS real adjustment lives in
        # ITS OWN "republican" total instead -- never both, never
        # neither, per each chamber's own real, current, cited fact.
        "republican": {
            "before": balance.republican_before,
            "up": balance.republican_up,
            "notUp": balance.republican_not_up,
        },
        "democratic": {
            "before": balance.democratic_caucus_before,
            "up": balance.democratic_caucus_up,
            "notUp": balance.democratic_caucus_not_up,
        },
    }
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATIC_DATA_DIR / "us_senate_balance.json", "w", encoding="utf-8") as f:
        json.dump(result, f)
    print(
        f"Wrote us_senate_balance.json (R {balance.republican_before} [{balance.republican_up} up], "
        f"D-caucus {balance.democratic_caucus_before} [{balance.democratic_caucus_up} up], "
        f"majority {balance.majority_seats})"
    )
    return result


if __name__ == "__main__":
    build_and_write()
