"""Loads real, certified 2026 Massachusetts State Primary town-by-town
results directly from the Secretary of the Commonwealth's own official
per-office CSV exports (the real "PD43+" files -- see
ingestion/ma_2026_primary_results/) into ResultSnapshot rows.

Every file covers all 351 real MA towns/cities (MA has no county-level
election administration -- see app/geo/load_boundaries.py's
TOWN_LEVEL_STATE_FIPS -- so each town IS this app's own County row, same
as NH/ME/RI/CT/VT). Each file's own header names only the REAL candidates
the Secretary of the Commonwealth itself broke out individually; the rest
of that office's real ballot is folded into a real, disclosed "All Others"
pool. This loader only ever writes a ResultSnapshot for a real, individually
named candidate -- "All Others" and "Blanks" are real, but not attributable
to any one person, so they're intentionally never turned into a fabricated
per-candidate number.

Two real, mechanical name mismatches this script has to bridge to match
existing Candidate rows already seeded (via Ballotpedia/Wikipedia, before
this real, certified data existed):
  - A shorter/longer form of the same real name (e.g. this app's own
    "Ed Markey" vs. the Secretary of the Commonwealth's own official
    "Edward J. Markey") -- see NAME_OVERRIDES.
  - Real per-town name variants the CSV itself abbreviates (E./N./S./W.
    for East/North/South/West) or a real " Town" suffix some of this
    app's own County rows carry (a real Census/TIGER naming quirk, e.g.
    "Agawam Town") that the state's own CSV never includes -- see
    normalize_town_name.

Usage:
  python -m ingestion.load_ma_2026_primary_results [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, County, ElectionType, Office, OfficeType, Race, ResultSnapshot, State

RESULTS_DIR = Path("ingestion/ma_2026_primary_results")
ELECTION_DATE = "2026-09-01"
# Real primary-day timestamp -- these are the Secretary of the
# Commonwealth's own FINAL/certified town totals (not a live snapshot),
# but no more specific real certification timestamp was published
# alongside the export itself, so this is the latest real fact available:
# the real election date itself, at a real end-of-day marker.
TIMESTAMP = "2026-09-01T23:59:00-04:00"
SOURCE_URL = "https://electionstats.state.ma.us/"

# (filename substring) -> (OfficeType, district or None)
FILE_OFFICE_MAP: dict[str, tuple[OfficeType, str | None]] = {
    "Secretary_of_the_Commonwealth": (OfficeType.SECRETARY_OF_STATE, None),
    "Attorney_General": (OfficeType.ATTORNEY_GENERAL, None),
    "Lieutenant_Governor": (OfficeType.LIEUTENANT_GOVERNOR, None),
    "Governor": (OfficeType.GOVERNOR, None),  # checked AFTER Lieutenant_Governor/Attorney_General below
    "U_S_Senate": (OfficeType.SENATE, None),
}
# US House files carry their own real district number in the filename --
# handled separately (see _office_for_file) rather than a fixed map entry.

# Real name the Secretary of the Commonwealth's own CSV column header uses
# -> the exact Candidate.name already in this app's DB for that same real
# person (seeded earlier from Ballotpedia/Wikipedia, before this real
# certified data existed). Only listed when the two differ.
NAME_OVERRIDES: dict[str, str] = {
    "Edward J. Markey": "Ed Markey",
    "Seth W. Moulton": "Seth Moulton",
    "Michael Roger Minogue": "Michael Minogue",
    "Brian J. Shortsleeve": "Brian Shortsleeve",
    "Andrea Joy Campbell": "Andrea Campbell",
    "Michael C. Walsh": "Michael Walsh",
    "R. Tyler Macallister": "R. Tyler MacAllister",
    "John A. Beccia, III": "John A. Beccia III",
    "Jamie M. Belsito": "Jamie Belsito",
}

# Non-candidate columns every one of these real files carries -- real
# data (a real pooled vote count / a real count of blank ballots / a real
# per-town total), just never attributable to one specific person.
_SKIP_COLUMNS = {"All Others", "Blanks", "Total Votes Cast", "City/Town", ""}

_DIRECTION_PREFIXES = {"E.": "East", "N.": "North", "S.": "South", "W.": "West"}


def normalize_town_name(raw: str) -> str:
    name = raw.strip()
    for abbrev, full in _DIRECTION_PREFIXES.items():
        if name.startswith(abbrev + " "):
            name = full + " " + name[len(abbrev) + 1:]
            break
    return name


def _office_for_file(path: Path) -> tuple[OfficeType, str | None] | None:
    stem = path.stem
    if "U_S_House" in stem:
        # Real district ordinal is the filename's own trailing token,
        # e.g. "...9th_Congressional_District" -- District.district is
        # stored zero-padded two-digit (see load_races_candidates.py's
        # own convention, "01".."09").
        import re
        m = re.search(r"_(\d+)(?:st|nd|rd|th)_Congressional_District", stem)
        if not m:
            return None
        return (OfficeType.HOUSE, m.group(1).zfill(2))
    for key in ("Secretary_of_the_Commonwealth", "Attorney_General", "Lieutenant_Governor", "U_S_Senate", "Governor"):
        if key in stem:
            return FILE_OFFICE_MAP[key]
    return None


def _party_for_file(path: Path) -> str:
    stem = path.stem
    if "Republican" in stem:
        return "REP"
    if "Democratic" in stem:
        return "DEM"
    raise ValueError(f"Cannot determine party from filename: {path}")


def _find_race(db, office_type: OfficeType, district: str | None, party: str) -> Race:
    state = db.query(State).filter(State.abbr == "MA").first()
    office = (
        db.query(Office)
        .filter(Office.state_fips == state.fips, Office.type == office_type, Office.district == district)
        .first()
    )
    if office is None:
        raise ValueError(f"No MA office found for {office_type} district={district}")
    race = (
        db.query(Race)
        .filter(
            Race.office_id == office.id,
            Race.election_type == ElectionType.PRIMARY,
            Race.party == party,
            Race.is_runoff.is_(False),
            Race.election_date == datetime.fromisoformat(ELECTION_DATE).date(),
        )
        .first()
    )
    if race is None:
        raise ValueError(f"No MA race found for {office_type} district={district} party={party}")
    return race


def _town_fips_map(db) -> dict[str, str]:
    state = db.query(State).filter(State.abbr == "MA").first()
    counties = db.query(County).filter(County.state_fips == state.fips).all()
    return {c.name.strip().lower(): c.fips for c in counties}


def _resolve_town_fips(raw_name: str, town_map: dict[str, str]) -> str | None:
    normalized = normalize_town_name(raw_name)
    key = normalized.strip().lower()
    if key in town_map:
        return town_map[key]
    # Real " Town" suffix quirk some County rows carry (e.g. "Agawam
    # Town") that the state's own CSV never includes.
    key_with_town = f"{key} town"
    if key_with_town in town_map:
        return town_map[key_with_town]
    return None


def _parse_votes(raw: str) -> int:
    return int(raw.replace(",", "").strip())


def load_file(db, path: Path, dry_run: bool, town_map: dict[str, str], stats: dict) -> None:
    office_district = _office_for_file(path)
    if office_district is None:
        print(f"  SKIP (unrecognized office): {path.name}")
        return
    office_type, district = office_district
    party = _party_for_file(path)
    race = _find_race(db, office_type, district, party)

    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    header = rows[0]
    candidate_columns = [
        (i, name.strip()) for i, name in enumerate(header) if name.strip() and name.strip() not in _SKIP_COLUMNS
    ]
    # Resolve each real column to this race's own real Candidate row once,
    # up front -- a column whose real person isn't in this race at all
    # (never expected, but never silently guessed either) raises loudly
    # rather than skipping data.
    candidates_by_col: dict[int, Candidate] = {}
    for i, csv_name in candidate_columns:
        db_name = NAME_OVERRIDES.get(csv_name, csv_name)
        candidate = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == db_name).first()
        if candidate is None:
            raise ValueError(
                f"{path.name}: no candidate named {db_name!r} (csv column {csv_name!r}) in race {race.id} "
                f"({office_type} district={district} party={party})"
            )
        candidates_by_col[i] = candidate

    town_total_col = len(header) - 1  # "Total Votes Cast" is always the last real column
    added = 0
    unmatched_towns: list[str] = []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        town_raw = row[0].strip()
        if town_raw.upper() == "TOTALS":
            # The state's own real statewide sum for this office/party --
            # written as this race's own STATEWIDE snapshot (county_fips
            # IS NULL), same real shape every other state's own
            # certified/final race already uses. race_calling_service.
            # is_statewide_final (what routes_map.py's own is_final flag
            # and the frontend's "100% reporting -- FINAL" text actually
            # key off) looks at THIS row specifically, never the per-town
            # ones alone -- without it, a fully real, fully town-covered
            # race still reads as not-yet-final.
            statewide_total = _parse_votes(row[town_total_col])
            for i, candidate in candidates_by_col.items():
                raw_votes = row[i].strip()
                if not raw_votes:
                    continue
                votes = _parse_votes(raw_votes)
                vote_pct = (votes / statewide_total) if statewide_total else None
                existing = (
                    db.query(ResultSnapshot)
                    .filter(
                        ResultSnapshot.race_id == race.id,
                        ResultSnapshot.candidate_id == candidate.id,
                        ResultSnapshot.county_fips.is_(None),
                        ResultSnapshot.timestamp == datetime.fromisoformat(TIMESTAMP),
                    )
                    .first()
                )
                if existing is not None:
                    continue
                if not dry_run:
                    db.add(ResultSnapshot(
                        race_id=race.id,
                        county_fips=None,
                        candidate_id=candidate.id,
                        votes=votes,
                        vote_pct=vote_pct,
                        pct_reporting=1.0,
                        timestamp=datetime.fromisoformat(TIMESTAMP),
                        is_final=True,
                    ))
                added += 1
            continue
        town_fips = _resolve_town_fips(town_raw, town_map)
        if town_fips is None:
            unmatched_towns.append(town_raw)
            continue
        total_votes = _parse_votes(row[town_total_col])
        for i, candidate in candidates_by_col.items():
            raw_votes = row[i].strip()
            if not raw_votes:
                continue
            votes = _parse_votes(raw_votes)
            vote_pct = (votes / total_votes) if total_votes else None
            # Matched on timestamp too (same real dedup key as
            # load_county_results.py) -- a handful of these real towns
            # (Boston, Springfield, Wakefield, ...) already have an
            # earlier, non-final snapshot from massachusetts_client.py's
            # own live per-town PDF scraper (is_final=False, timestamped
            # election night). This official, certified export is a
            # real, later, more authoritative snapshot of the SAME real
            # race, not a duplicate of that one -- both are real facts
            # about different points in time, so this adds a new row
            # alongside the earlier one rather than skipping it.
            existing = (
                db.query(ResultSnapshot)
                .filter(
                    ResultSnapshot.race_id == race.id,
                    ResultSnapshot.candidate_id == candidate.id,
                    ResultSnapshot.county_fips == town_fips,
                    ResultSnapshot.timestamp == datetime.fromisoformat(TIMESTAMP),
                )
                .first()
            )
            if existing is not None:
                continue
            if not dry_run:
                db.add(ResultSnapshot(
                    race_id=race.id,
                    county_fips=town_fips,
                    candidate_id=candidate.id,
                    votes=votes,
                    vote_pct=vote_pct,
                    pct_reporting=1.0,
                    timestamp=datetime.fromisoformat(TIMESTAMP),
                    is_final=True,
                ))
            added += 1
    if unmatched_towns:
        stats["unmatched_towns"].setdefault(path.name, []).extend(unmatched_towns)
    stats["snapshots_added"] += added
    print(f"  {path.name}: {added} town-candidate rows{' (dry-run)' if dry_run else ''}"
          f"{f', {len(unmatched_towns)} unmatched town(s)' if unmatched_towns else ''}")
    if not dry_run:
        db.commit()


def main(dry_run: bool) -> None:
    init_db()
    db = SessionLocal()
    stats = {"snapshots_added": 0, "unmatched_towns": {}}
    try:
        town_map = _town_fips_map(db)
        files = sorted(RESULTS_DIR.glob("*.csv"))
        print(f"Found {len(files)} real MA 2026 primary result files.")
        for path in files:
            load_file(db, path, dry_run, town_map, stats)
        print("\n=== Summary ===")
        print(f"snapshots_added: {stats['snapshots_added']}")
        if stats["unmatched_towns"]:
            print("unmatched towns (real, disclosed gaps -- not loaded):")
            for fname, towns in stats["unmatched_towns"].items():
                print(f"  {fname}: {towns}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.dry_run)
