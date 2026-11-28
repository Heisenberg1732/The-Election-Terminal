"""One-off correction for Alaska's real Senate General race (id 1924)
after a real, confirmed candidate change following the Aug 18, 2026
top-four blanket primary -- not derivable from vote-count data
(general_candidate_derivation.py's blanket-primary top-N promotion is
purely arithmetic on the primary's own real vote totals, so it can't
react to a real-world post-primary withdrawal), so it's recorded by
hand, same convention as fix_ak_governor_general_candidates.py.

Real, sourced sequence of events (Anchorage Daily News, NBC News, Alaska
Public Media/Alaska Beacon, all Sept 1, 2026):
  - David Leslie (D), a democratic-socialist Fairbanks candidate who
    finished 4th in the real Aug 18 primary (~1.1% of the vote), withdrew
    Sept 1, 2026 -- hours before Alaska's candidate-withdrawal deadline --
    citing pressure from Democratic Party leadership to consolidate
    behind Mary Peltola.
  - Leslie's withdrawal elevated real 5th-place finisher Gerald Heikes
    (R, also ~1.1% of the vote, just 109 votes behind Leslie) into the
    real top-four under Alaska's own succession rule.
  - No disqualification/running-mate complication this time (contrast
    the real Governor race's own shakeup, see
    fix_ak_governor_general_candidates.py) -- Heikes simply and cleanly
    takes the vacated 4th slot.

Two real, sourced actions, not one: adds Gerald Heikes (elevated) AND
marks David Leslie withdrawn (Leslie's own real withdrawal is the reason
Heikes was elevated in the first place -- leaving his Candidate row
un-withdrawn would show 5 names on a race with 4 real ballot slots).

Real, confirmed final Nov 3, 2026 general roster: Mary Peltola (D), Dan
S. Sullivan (R, incumbent), Daniel J. Sullivan Jr. (R), Gerald Heikes (R).

Usage:
  python -m ingestion.fix_ak_senate_general_candidates
  python -m ingestion.fix_ak_senate_general_candidates --dry-run
"""
from __future__ import annotations

import argparse

from app.db import SessionLocal, init_db
from app.models.election import Candidate, OfficeType, Race, State

GENERAL_RACE_ID = 1924


def fix(db, dry_run: bool) -> None:
    race = db.get(Race, GENERAL_RACE_ID)
    if race is None:
        print(f"Race {GENERAL_RACE_ID} not found -- nothing to do.")
        return
    state = db.query(State).filter(State.fips == race.office.state_fips).first()
    if race.office.type != OfficeType.SENATE or state is None or state.abbr != "AK":
        print(f"Race {GENERAL_RACE_ID} is not AK Senate as expected -- aborting, not touching it.")
        return

    heikes = next((c for c in race.candidates if c.name == "Gerald Heikes"), None)
    if heikes is not None:
        print("Gerald Heikes already on this race's roster.")
    else:
        print(f"{'Would add' if dry_run else 'Adding'} Gerald Heikes (R), real 5th-place finisher elevated after David Leslie's (D) Sept 1, 2026 withdrawal.")
        if not dry_run:
            db.add(Candidate(
                race_id=race.id, name="Gerald Heikes", party="REP", incumbent=False, withdrawn=False,
            ))

    leslie = next((c for c in race.candidates if c.name == "David Leslie"), None)
    if leslie is None:
        print("David Leslie not on this race's roster (nothing to withdraw).")
    elif leslie.withdrawn:
        print("David Leslie already marked withdrawn.")
    else:
        print(f"{'Would mark' if dry_run else 'Marking'} David Leslie (D) withdrawn -- real Sept 1, 2026 withdrawal, is the whole reason Heikes was elevated above.")
        if not dry_run:
            leslie.withdrawn = True

    if not dry_run:
        db.commit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        fix(db, args.dry_run)
    finally:
        db.close()
