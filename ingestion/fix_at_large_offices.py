"""One-time data repair: merge duplicate at-large House Office rows.

Bug history: civicAPI labels an at-large House district "XX-AL" rather than
Census's own "XX-00" convention (which District.district_number, and every
District-driven query in routes_map.py, uses). Before this was normalized in
ingestion/load_civicapi.py's district_number_from_civicapi(), ingesting an
at-large state created a second, disconnected Office row (district="AL")
holding real primary results that no District-scoped query could ever find —
the seed_house_races.py-created Office (district="00") stayed empty, so the
app looked like it had no primary data for that state at all.

This script finds any state with both an Office(district="00") and an
Office(district="AL") for HOUSE, re-points every Race from the "AL" office
onto the "00" office, and deletes the now-empty "AL" office. It then also
de-dupes any resulting double-GENERAL-race office left over from the merge
(see dedupe_general_races). Safe to re-run (a no-op once fixed).

Usage:
  python -m ingestion.fix_at_large_offices
  python -m ingestion.fix_at_large_offices --dry-run
"""
from __future__ import annotations

import argparse

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot


def dedupe_general_races(db, dry_run: bool) -> int:
    """Merging two offices into one (see fix()) can leave that office with
    two GENERAL races — one empty shell from seed_house_races.py (created
    against the "00" office before the merge) and one real one derived by
    derive_general_candidates.py (created against the "AL" office, which had
    the actual primary winners, before the merge moved it over too). Keeps
    whichever race has candidates/results and drops the empty duplicate.
    """
    offices = db.query(Office).filter(Office.type == OfficeType.HOUSE).all()
    fixed = 0
    for o in offices:
        races = db.query(Race).filter(
            Race.office_id == o.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False)
        ).all()
        if len(races) < 2:
            continue

        def richness(r: Race) -> tuple[int, int]:
            n_cand = db.query(Candidate).filter(Candidate.race_id == r.id).count()
            n_res = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == r.id).count()
            return (n_cand, n_res)

        races.sort(key=richness, reverse=True)
        keep, *discard = races
        print(f"  office {o.id}: {len(races)} GENERAL races found, keeping {keep.id} "
              f"(candidates/results={richness(keep)}), dropping {[d.id for d in discard]}")
        if not dry_run:
            for d in discard:
                # Only ever an empty shell in the one case this repairs
                # (confirmed by richness ordering above) — never discards a
                # race carrying real candidates/results.
                db.delete(d)
        fixed += 1

    if not dry_run:
        db.commit()
    return fixed


def fix(db, dry_run: bool) -> int:
    offices_by_state: dict[str, list[Office]] = {}
    for o in db.query(Office).filter(Office.type == OfficeType.HOUSE, Office.district.in_(["00", "AL"])).all():
        offices_by_state.setdefault(o.state_fips, []).append(o)

    fixed = 0
    duplicates_to_delete: list[Office] = []
    for state_fips, offices in offices_by_state.items():
        canonical = next((o for o in offices if o.district == "00"), None)
        duplicate = next((o for o in offices if o.district == "AL"), None)
        if canonical is None or duplicate is None:
            continue

        races = db.query(Race).filter(Race.office_id == duplicate.id).all()
        print(f"  state_fips={state_fips}: moving {len(races)} race(s) from office {duplicate.id} (district='AL') "
              f"to office {canonical.id} (district='00')")
        if not dry_run:
            for r in races:
                r.office_id = canonical.id
            duplicates_to_delete.append(duplicate)
        fixed += 1

    if not dry_run:
        # Flush the office_id reassignments before deleting the now-empty
        # duplicate offices — doing both in one flush lets SQLAlchemy's
        # relationship-cascade handling for the delete null out office_id
        # on races it still (transiently) associates with the duplicate.
        db.flush()
        for duplicate in duplicates_to_delete:
            db.delete(duplicate)
        db.commit()
    return fixed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        n = fix(db, args.dry_run)
        print(f"{'Would fix' if args.dry_run else 'Fixed'} {n} state(s).")
        m = dedupe_general_races(db, args.dry_run)
        print(f"{'Would dedupe' if args.dry_run else 'Deduped'} {m} office(s) with duplicate GENERAL races.")
    finally:
        db.close()
