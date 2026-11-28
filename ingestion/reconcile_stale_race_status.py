"""Bring Race.status/call_basis in line with statewide ResultSnapshot data
that's already sitting in the DB, for races whose status never got updated
because no configured live results provider covers them.

Real, confirmed gap this closes (2026-08-22): live_updater.poll_once is the
ONLY place Race.status/call_basis ever change, and it only runs that logic
when a provider returns fresh matched records for that specific race THIS
poll. A race whose results were instead loaded once via a non-live path
(e.g. load_civicapi.py's historical/reference pull) can carry real
is_final=True statewide snapshots forever while Race.status stays stuck at
its initial UPCOMING -- confirmed live for every one of Oregon's 2026
primaries, which has no entry in ingestion/clarity_elections.csv or any
other configured provider (see app.services.results_provider.
get_results_provider) and so is never polled at all. A stuck UPCOMING
status is more than cosmetic -- it's what the national map itself reads to
decide gray/neutral vs. called-party-color styling.

The actual reconciliation rule lives in
app.services.race_calling_service.reconcile_status_from_sourced_results --
this is a thin whole-DB sweep wrapper, same convention as
finalize_stale_primaries.py and derive_general_candidates.py. Run
finalize_stale_primaries.py first if you suspect a race also has the
separate "is_final stuck False" bug that script repairs -- fixing that
first lets this sweep also pick up any race that only clears the bar once
that's fixed.

Usage:
  python -m ingestion.reconcile_stale_race_status
  python -m ingestion.reconcile_stale_race_status --dry-run
"""
from __future__ import annotations

import argparse

from app.db import SessionLocal, init_db
from app.models.election import Race, RaceStatus
from app.services import race_calling_service


def reconcile(db, dry_run: bool) -> list[tuple[Race, str, str]]:
    """Returns [(race, old_status, new_status), ...] for every race this
    touched (or would touch, under --dry-run). Always calls the real
    reconcile_status_from_sourced_results (never a separately-maintained
    copy of its decision logic, e.g. the HYPOTHETICAL_MARGIN exclusion --
    a second copy is exactly how that exclusion would silently go stale)
    -- --dry-run just rolls the session back afterward instead of
    committing, so nothing written here is ever persisted."""
    changed: list[tuple[Race, str, str]] = []
    races = db.query(Race).filter(Race.status != RaceStatus.CALLED).all()
    for race in races:
        old_status = race.status.value
        result = race_calling_service.reconcile_status_from_sourced_results(db, race)
        if result is not None:
            new_status, _call_basis = result
            changed.append((race, old_status, new_status.value))
    if dry_run:
        db.rollback()
    else:
        db.commit()
    return changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        changed = reconcile(db, args.dry_run)
        verb = "Would update" if args.dry_run else "Updated"
        print(f"{verb} {len(changed)} race(s):")
        for race, old_status, new_status in changed:
            state = race.office.state.abbr if race.office.state is not None else "??"
            print(f"  race {race.id} ({state} {race.office.type.value} {race.election_type.value}): {old_status} -> {new_status}")
    finally:
        db.close()
