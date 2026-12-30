"""Vote figures that were mistyped where they were read, each checked against the source once corrected. Safe to run again; run it on the server too.

    python -m ingestion.fix_vote_typos [--apply]
"""
from __future__ import annotations

import sys
from datetime import date

from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot

# (state, office type, district, election date, candidate, wrong votes, right votes, where the right figure is)
TYPOS = [
    ("06", OfficeType.STATE_LEG_LOWER, "013", date(2026, 6, 2), "Rhodesia Ransom", 400388, 40088,
     "Wikipedia, 2026 California State Assembly election, District 13 (corrected there; the box's 58.3% agrees)"),
]


def main(apply: bool) -> None:
    db = SessionLocal()
    try:
        for state, kind, district, day, name, wrong, right, source in TYPOS:
            races = db.query(Race).join(Office).filter(Office.state_fips == state, Office.type == kind, Office.district == district,
                                                       Race.election_date == day, Race.election_type == ElectionType.PRIMARY).all()
            for race in races:
                rows = db.query(ResultSnapshot).join(Candidate).filter(ResultSnapshot.race_id == race.id, Candidate.name == name,
                                                                       ResultSnapshot.county_fips.is_(None), ResultSnapshot.votes == wrong).all()
                for row in rows:
                    others = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None),
                                                             ResultSnapshot.timestamp == row.timestamp, ResultSnapshot.id != row.id).all()
                    total = right + sum(o.votes or 0 for o in others)
                    print(f"{state} {district} {name}: {wrong:,} -> {right:,}  ({source})")
                    if apply:
                        row.votes = right
                        for each in [row, *others]:
                            if each.votes is not None:
                                each.vote_pct = each.votes / total
        if apply:
            db.commit()
        else:
            print("dry run: add --apply to write")
    finally:
        db.close()


if __name__ == "__main__":
    main("--apply" in sys.argv[1:])
