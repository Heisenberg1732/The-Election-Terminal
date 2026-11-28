"""Mark New Hampshire's September 8, 2026 primaries as called for each race's clear vote leader.

Bug this repairs: civicAPI carried NH's primary votes but never a winner flag, is_final or a reporting percentage (0.0), so all seven Senate/Governor/House
primaries stayed LIVE for eight weeks. The seat-level status (calendar_service.overall_status_toward_seat) waits for every primary of an office to be
CALLED before it counts the November race, so NH had no poll-close time and no countdown on the map.

Each winner below is the plurality leader in the stored statewide votes AND the nominee already carried on the November ballot (NH has no primary runoff).
Same repair as finalize_stale_primaries.py: flips winner/is_final on already-sourced rows and never alters a vote count.

  python -m ingestion.finalize_nh_primaries_20260908
"""
from __future__ import annotations

from app.db import SessionLocal, init_db
from app.models.election import Candidate, Race, ResultSnapshot
from app.services import race_calling_service

WINNERS = {
    12: "Chris Pappas",              # Senate, D
    13: "John Sununu",               # Senate, R
    112: "Kelly Ayotte",             # Governor, R
    1523: "Stefany Shaheen",         # NH-1, D
    1524: "Anthony DiLorenzo",       # NH-1, R
    1525: "Maggie Goodlander",       # NH-2, D
    1526: "Lily Tang Williams",      # NH-2, R
}


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        for race_id, winner in WINNERS.items():
            race = db.get(Race, race_id)
            names = {c.id: c.name for c in db.query(Candidate).filter(Candidate.race_id == race_id)}
            rows = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None), ResultSnapshot.votes.isnot(None)).all()
            assert any(names[s.candidate_id] == winner for s in rows), (race_id, winner)
            for s in rows:
                s.is_final = True
                s.winner = names[s.candidate_id] == winner
            db.flush()
            print(race_id, winner, race_calling_service.reconcile_status_from_sourced_results(db, race), race.status)
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    main()
