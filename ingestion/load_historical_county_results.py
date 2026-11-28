"""Populate HistoricalCountyResult rows — real, sourced county-level
President/Senate/Governor vote totals, 2000-present — from a curated CSV.
This is raw input data for app/services/margin_scenario_service.py's
Margin Map hypothetical-scenario calculation; it is never displayed
directly and never estimated (see CLAUDE.md's no-fabrication rule).

Generic across all three HistoricalOfficeType values, so Phase 2's future
Senate/Governor CSVs reuse this loader unchanged — only the CSV rows
differ, not the code.

CSV columns:
  state_abbr, county_fips, county_name, year, office_type
  (PRESIDENT/SENATE/GOVERNOR), race_label (blank for a normal single race;
  free text like "Special" for the rare same-year double Senate race),
  rep_votes, dem_votes, other_votes (blank/0 if genuinely unknown, never
  guessed), source_url.

Every row's county_fips is validated against the *live* County table
(scoped by the resolved state) rather than trusted as-is — a mismatch (e.g.
Connecticut's pre-2022 counties vs. today's post-2022 planning regions) is
loaded with a null FK and printed in the run summary, never silently
dropped or mis-joined to the wrong county.

Idempotent re-run: matched by (source_county_fips, office_type, year,
race_label), so re-running after fixing/extending the CSV updates rows in
place rather than duplicating them.

Usage:
  python -m ingestion.load_historical_county_results path/to/csv
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import County, HistoricalCountyResult, HistoricalOfficeType, State

# Real county FIPS reassignments the live County table can't resolve on
# its own: app/geo/load_boundaries.py seeds County straight from Census's
# CURRENT cb_* shapefile, which only ever carries a county's real, current
# code -- a source CSV row still citing a real, now-retired code (even one
# genuinely correct for the year it describes) would otherwise fall
# through to the unmatched/null-FK path below. Every entry here is a
# real, confirmed reassignment of the SAME real county, not a guess or a
# rename lookup table for hypothetical future cases:
#   46113 -> 46102: Shannon County, SD was renamed Oglala Lakota County
#   and reassigned this FIPS code by the Census Bureau effective 1 May
#   2015 (confirmed live 2026-09: the real countypres_2000-2024.csv
#   source itself is inconsistent about this exact county -- 2000-2012
#   rows correctly use 46113/"SHANNON" [real for those years], 2016/2020
#   correctly use 46102/"OGLALA LAKOTA", but the 2024 row uses the
#   updated name with the stale FIPS, which otherwise silently excluded
#   that one real row from every county-level calculation). Resolving
#   EVERY row for this same real county to 46102 here (not just 2024's)
#   is deliberate -- they all describe the same real place/population,
#   just under its two real names at different points in time.
_RETIRED_COUNTY_FIPS_CROSSWALK: dict[str, str] = {
    "46113": "46102",
}


def parse_int(s: str | None) -> int | None:
    s = (s or "").strip()
    return int(s) if s else None


def load_csv(db, csv_path: Path) -> tuple[int, list[str]]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    states_by_abbr = {s.abbr: s for s in db.query(State).all()}
    n_loaded = 0
    unmatched: list[str] = []

    for row in rows:
        abbr = row["state_abbr"].strip().upper()
        state = states_by_abbr.get(abbr)
        if state is None:
            unmatched.append(f"{abbr}: unknown state abbr, row skipped entirely")
            continue

        raw_county_fips = row["county_fips"].strip()
        lookup_fips = _RETIRED_COUNTY_FIPS_CROSSWALK.get(raw_county_fips, raw_county_fips)
        county = (
            db.query(County)
            .filter(County.state_fips == state.fips, County.fips == lookup_fips)
            .first()
            if lookup_fips
            else None
        )
        if county is None:
            unmatched.append(
                f"{abbr} {row.get('county_name', '')!r} (fips {raw_county_fips!r}, "
                f"{row['office_type']} {row['year']}): no matching live County row — "
                f"loaded with a null county_fips, excluded from lean/turnout calculations "
                f"until a crosswalk is sourced"
            )
        # A blank/unmatched county_fips would otherwise collide: every such
        # row in the same state/office/year/race_label would share the same
        # dedup key and silently overwrite each other, undercounting the
        # disclosed-gap audit trail even though it doesn't affect any
        # matched (real, usable) row. Fall back to the row's own county_name
        # to keep these distinguishable — only affects the dedup key, never
        # the actual county_fips FK (which stays None either way).
        source_county_fips = raw_county_fips or f"NONAME:{row.get('county_name', '').strip().upper()}"

        office_type = HistoricalOfficeType(row["office_type"].strip().upper())
        year = int(row["year"])
        race_label = (row.get("race_label") or "").strip()

        existing = (
            db.query(HistoricalCountyResult)
            .filter(
                HistoricalCountyResult.source_county_fips == source_county_fips,
                HistoricalCountyResult.office_type == office_type,
                HistoricalCountyResult.year == year,
                HistoricalCountyResult.race_label == race_label,
            )
            .first()
        )
        if existing is None:
            existing = HistoricalCountyResult(
                state_fips=state.fips,
                source_county_fips=source_county_fips,
                office_type=office_type,
                year=year,
                race_label=race_label,
            )
            db.add(existing)

        existing.county_fips = county.fips if county is not None else None
        existing.rep_votes = parse_int(row.get("rep_votes"))
        existing.dem_votes = parse_int(row.get("dem_votes"))
        existing.other_votes = parse_int(row.get("other_votes"))
        existing.source_url = row["source_url"].strip()
        n_loaded += 1

    db.commit()
    return n_loaded, unmatched


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n, unmatched = load_csv(db, Path(sys.argv[1]))
        print(f"Loaded/updated {n} historical county result rows.")
        if unmatched:
            print(f"{len(unmatched)} unmatched counties (loaded with null county_fips, excluded from calculations):")
            for line in unmatched:
                print(" ", line)
    finally:
        db.close()
