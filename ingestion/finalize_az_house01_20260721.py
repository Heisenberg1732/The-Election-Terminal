"""Mark Arizona's 1st District July 21, 2026 primaries as called, for the two winners the AP called.

Bug this repairs: civicAPI's feed for AZ-01 stopped at 87.0% (D) and 85.1% (R) reporting on 2026-07-22 and never carried a winner flag
or is_final, so both races sat LIVE for months. Winners (AP calls): Amish Shah (D), https://wtop.com/national/2026/07/amish-shah-wins-democratic-congressional-primary-in-arizona-a-blow-to-the-party-establishment/
and Jay Feely IV (R), https://www.kjzz.org/elections/2026-07-21/jay-feely-wins-republican-primary-in-arizona-cd1-amish-shah-leads-for-democrats

Same repair as finalize_stale_primaries.py (flip winner/is_final on already-sourced rows, never alter a vote count), run for these two races because no
source ever flagged their winner. Final certified vote totals were not sourced, so the stored (partial-count) votes are left exactly as they were.

  python -m ingestion.finalize_az_house01_20260721
"""
from __future__ import annotations

from app.db import SessionLocal, init_db
from app.models.election import Candidate, Office, OfficeType, Race, ResultSnapshot, State
from app.services import race_calling_service

WINNERS = {"DEM": "Amish Shah", "REP": "Jay Feely IV"}


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        state = db.query(State).filter(State.abbr == "AZ").one()
        for party, winner in WINNERS.items():
            race = (
                db.query(Race).join(Office)
                .filter(Office.state_fips == state.fips, Office.type == OfficeType.HOUSE, Office.district == "01",
                        Race.election_type == "PRIMARY", Race.party == party)
                .one()
            )
            # Only the rows the source itself stored (votes present); the rest of the call rides on the winner flag.
            rows = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None), ResultSnapshot.votes.isnot(None)).all()
            names = {c.id: c.name for c in db.query(Candidate).filter(Candidate.race_id == race.id)}
            for s in rows:
                s.is_final = True
                s.winner = names[s.candidate_id] == winner
            db.flush()
            print(race.id, party, winner, race_calling_service.reconcile_status_from_sourced_results(db, race), race.status)
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    main()
