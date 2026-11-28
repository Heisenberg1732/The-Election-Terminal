"""One-off correction for Alaska's real Governor General race (id 1925)
after a real, confirmed candidate shakeup in the days following the
Aug 18, 2026 top-four blanket primary -- none of this is derivable from
vote-count data (general_candidate_derivation.py's blanket-primary top-N
promotion is purely arithmetic on the primary's own real vote totals), so
it has to be recorded by hand from real reporting, same convention as
reconcile_stale_race_status.py/finalize_uncontested_primaries.py.

Real, sourced sequence of events (Anchorage Daily News, Alaska Beacon,
Alaska's News Source, Alaska Public Media, all Aug 28 - Sept 1, 2026):
  - Tom Begich (D), the real 2nd-place primary finisher, withdrew Aug 28
    and endorsed fellow Democrat Jonathan Kreiss-Tomkins, citing funding.
  - Begich's own withdrawal promoted 5th-place finisher Treg Taylor (R)
    into the real top-four -- but Alaska's Lt. Governor (the state's own
    certifying authority) declined to certify him Aug 31: a real campaign-
    finance violation (his financial disclosure didn't name his tenants).
  - Under Alaska law, a disqualified/withdrawn gubernatorial candidate's
    own running mate is next in line -- Taylor's running mate, Candice
    English, moved up from Lieutenant Governor candidate to Governor
    candidate (R), and filed a new running mate of her own (Treg Taylor's
    wife, Jodi Taylor) less than an hour before the Aug 31 deadline.
    Multiple outlets (juneauindependent.com, northernjournal.com)
    independently confirm English herself becoming the real 4th
    candidate as settled, not conditional -- the real remaining
    uncertainty is specifically about Jodi Taylor's OWN running-mate
    filing (a separate, real 30-day cure window under state law), which
    this app doesn't track as its own candidate row at all.
  - Separately, 6th-place finisher Click Bishop (R) also withdrew before
    the deadline -- never part of this app's real top-four roster to
    begin with, so no row needs touching for him.

Real, confirmed final Nov 3, 2026 general roster: Jonathan Kreiss-Tomkins
(D), Bernadette Wilson (R), Dave Bronson (R), Candice English (R).

Usage:
  python -m ingestion.fix_ak_governor_general_candidates
  python -m ingestion.fix_ak_governor_general_candidates --dry-run
"""
from __future__ import annotations

import argparse

from app.db import SessionLocal, init_db
from app.models.election import Candidate, OfficeType, Race, State

GENERAL_RACE_ID = 1925


def fix(db, dry_run: bool) -> None:
    race = db.get(Race, GENERAL_RACE_ID)
    if race is None:
        print(f"Race {GENERAL_RACE_ID} not found -- nothing to do.")
        return
    state = db.query(State).filter(State.fips == race.office.state_fips).first()
    if race.office.type != OfficeType.GOVERNOR or state is None or state.abbr != "AK":
        print(f"Race {GENERAL_RACE_ID} is not AK Governor as expected -- aborting, not touching it.")
        return

    begich = next((c for c in race.candidates if c.name == "Tom Begich"), None)
    if begich is None:
        print("Tom Begich not found on this race's roster -- already fixed, or roster changed.")
    elif begich.withdrawn:
        print("Tom Begich already marked withdrawn.")
    else:
        print(f"{'Would mark' if dry_run else 'Marking'} Tom Begich withdrawn (real, sourced Aug 28, 2026 withdrawal).")
        if not dry_run:
            begich.withdrawn = True

    english = next((c for c in race.candidates if c.name == "Candice English"), None)
    if english is not None:
        print("Candice English already on this race's roster.")
    else:
        print(f"{'Would add' if dry_run else 'Adding'} Candice English (R), the real, sourced 4th candidate as of Aug 31, 2026.")
        if not dry_run:
            db.add(Candidate(
                race_id=race.id, name="Candice English", party="REP", incumbent=False, withdrawn=False,
            ))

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
