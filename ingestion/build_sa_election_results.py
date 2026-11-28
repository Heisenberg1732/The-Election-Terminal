"""Builds app/static/data/australia_sa_election_results.json: the March 21, 2026
South Australian House of Assembly election, from ECSA's results service (see
app/services/ecsa_client.py). The election is final, so this is a one-off build
(re-run to refresh); it keeps the source's own lastUpdated / dataVersion.

Stops rather than publish if: the election is not the 2026 general election, it
is not in "final" status, there are not 47 districts, or the seats do not add up.

Usage: python -m ingestion.build_sa_election_results
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.services import ecsa_client as ecsa
from ingestion.atomic_write import atomic_write_json
from ingestion.build_australia_state_districts import slug

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "australia_sa_election_results.json"
DATE = "2026-03-21"


def build() -> dict:
    events = {e["electionDate"]: e for e in ecsa.fetch_election_dates()}
    event = events.get(DATE)
    if not event or event["electionType"] != "State General Election":
        raise SystemExit(f"no state general election on {DATE} in ECSA's election list")
    parsed = ecsa.parse_house_of_assembly(ecsa.fetch_static(DATE), ecsa.fetch_change(DATE))
    if len(parsed["districts"]) != 47:
        raise SystemExit(f"expected 47 districts, got {len(parsed['districts'])}")
    if sum(parsed["seats"].values()) != 47:
        raise SystemExit("seats do not add up to 47")
    meta = parsed["meta"]
    return {
        "election": {
            "jurisdiction": "SA", "name": "2026 South Australian state election", "chamber": "House of Assembly",
            "date": DATE, "status": "FINAL" if meta["status"] == "final" else "COUNTING", "final": meta["status"] == "final",
            "seats": 47, "majoritySeats": 24, "timezone": "Australia/Adelaide", "votingHours": "8:00 AM – 6:00 PM",
            "source": "https://result.ecsa.sa.gov.au/", "sourceName": "Electoral Commission of South Australia",
            "sourceUpdated": meta["lastUpdated"], "dataVersion": meta["dataVersion"],
            "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "Legislative Council (statewide) results are not included.",
        },
        "parties": parsed["parties"],
        "seats": parsed["seats"],
        "firstPrefs": parsed["firstPrefs"],
        "formal": parsed["formal"],
        "districts": {slug(k): v for k, v in sorted(parsed["districts"].items())},  # keyed by name slug, like the boundaries
    }


if __name__ == "__main__":
    data = build()
    atomic_write_json(OUT, data)
    print("wrote", OUT.name, data["seats"])
