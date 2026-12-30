"""Build ingestion/early_vote_reference.json: what share of each Louisiana parish's votes was cast early, for app/services/early_first_estimate.py.

Early votes: app/static/data/early_vote.json (in person plus mail returned). Totals: the parish results held for the same election's U.S. Senate race.
`earlyVotesBeforeElection` (statewide early votes reported ahead of a later election, entered by hand with its source) is kept from the existing file.

    python -m ingestion.build_early_vote_reference
"""

from __future__ import annotations

import json
from datetime import date

from app.db import SessionLocal
from app.models.election import County, ElectionType, Office, OfficeType, Race, ResultSnapshot
from app.services import early_first_estimate, early_vote_service

ELECTION = date(2026, 11, 3)
FIPS, ABBR = "22", "LA"


def build() -> dict:
    db = SessionLocal()
    try:
        race = db.query(Race).join(Office).filter(Office.state_fips == FIPS, Office.type == OfficeType.SENATE, Race.election_type == ElectionType.GENERAL, Race.election_date == ELECTION).one()
        rows = (db.query(ResultSnapshot.county_fips, ResultSnapshot.candidate_id, ResultSnapshot.votes, ResultSnapshot.pct_reporting, ResultSnapshot.is_final, ResultSnapshot.timestamp)
                .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id))
        totals = {county: h["counted"] for county, h in early_first_estimate.parish_histories(rows).items()}
        parishes = [(c.fips, c.name) for c in db.query(County).filter(County.state_fips == FIPS)]
    finally:
        db.close()
    categories = early_vote_service.state_data_for(ABBR)["categories"]
    early: dict[str, int] = {}
    for category in ("inperson", "returned"):
        block = categories[category].get("counties") or {}
        matched = early_vote_service.match_counties(list(block), parishes)
        if len(matched) != len(parishes):
            raise SystemExit(f"{category}: {len(matched)} of {len(parishes)} parishes matched")
        for name, fips in matched.items():
            early[fips] = early.get(fips, 0) + sum(block[name].values())
    shares = {fips: round(early[fips] / totals[fips], 4) for fips in early if totals.get(fips)}
    if len(shares) != len(parishes) or not all(0.1 < value < 0.8 for value in shares.values()):
        raise SystemExit(f"shares look wrong: {len(shares)} parishes, {min(shares.values())} to {max(shares.values())}")
    return {"electionDate": ELECTION.isoformat(), "statewideEarlyVotes": sum(early.values()), "statewideShare": round(sum(early.values()) / sum(totals.values()), 4), "parishShares": dict(sorted(shares.items()))}


def main() -> None:
    path = early_first_estimate.REFERENCE_PATH
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entry = existing.get(FIPS, {})
    entry.update(build())
    entry.setdefault("earlyVotesBeforeElection", {"2026-12-12": 179353})
    entry["sources"] = ("Early votes: Louisiana Secretary of State figures held in early_vote.json; totals: parish results of the 3 November 2026 U.S. Senate race. "
                        "179,353 early votes before 12 December 2026: reported by WBRZ and Louisiana Illuminator, 7 December 2026.")
    existing[FIPS] = entry
    path.write_text(json.dumps(existing, indent=1) + "\n", encoding="utf-8")
    print(f"parishes {len(entry['parishShares'])}, statewide early share {entry['statewideShare']}, early votes {entry['statewideEarlyVotes']}")


if __name__ == "__main__":
    main()
