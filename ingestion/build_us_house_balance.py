"""Builds app/static/data/us_house_balance.json -- the real, current
pre-2026 US House balance-of-power context (see app/services/us_house_
balance_client.py's own module docstring for the full real source/scope
detail) used by the "seats up for grabs" bar on the US House national
map only, same role app/services/us_senate_balance_client.py's own
build script plays for the Senate's own bar.

Same "static/data/*.json, fetched directly by the frontend" convention
every international country map in this app already uses. Same JSON
shape as us_senate_balance.json too (plain "democratic"/"republican",
"notUp"/"up" per side, "seatsUp"/"totalSeats"/"majoritySeats") so both
chambers' bars share one render function in map_app.js -- the one real
structural difference this shape still faithfully captures: every real
House seat is up in 2026 (no real staggered-class system the way the
Senate has), so BOTH sides' own real "notUp" here is always 0 and
"seatsUp" is always the real full 435, never independently computed
per party the way the Senate's own real 22/13 split is.

Usage:
  python -m ingestion.build_us_house_balance
"""
from __future__ import annotations

import json
from pathlib import Path

from app.services import us_house_balance_client as client

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def build_and_write() -> dict | None:
    balance = client.fetch_house_balance()
    if balance is None:
        print("  WARNING: real House balance fetch/parse failed -- leaving any existing file in place, not overwriting with a guess")
        return None
    result = {
        "totalSeats": balance.total_seats,
        "seatsUp": balance.total_seats,
        "majoritySeats": balance.majority_seats,
        "republican": {
            "before": balance.republican_caucus_before,
            "up": balance.republican_caucus_before,
            "notUp": 0,
        },
        "democratic": {
            "before": balance.democratic_before,
            "up": balance.democratic_before,
            "notUp": 0,
        },
    }
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(STATIC_DATA_DIR / "us_house_balance.json", "w", encoding="utf-8") as f:
        json.dump(result, f)
    print(
        f"Wrote us_house_balance.json (R {balance.republican_caucus_before}, "
        f"D {balance.democratic_before}, majority {balance.majority_seats}, all {balance.total_seats} seats up)"
    )
    return result


if __name__ == "__main__":
    build_and_write()
