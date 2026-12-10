"""Populate BALLOT_MEASURE Office/Race/Candidate rows (and, for already-
decided measures, statewide ResultSnapshot rows) from a curated reference
source.

Per CLAUDE.md, this must be real, cited data — never generated or
estimated by this app. Reuses the existing Office/Race/Candidate/
ResultSnapshot machinery rather than parallel infrastructure: each ballot
measure is one Office(type=BALLOT_MEASURE, district=<its real ballot
identifier, e.g. "Amendment 3", "Proposition 50">, title=..., description=...)
with one Race(GENERAL) and exactly two Candidate rows named "Yes"/"No"
(party="YES"/"NO", the two-key color family the frontend already knows how
to render) — so the county-choropleth/race-results/race-list UI needs zero
per-office-type special-casing beyond the YES/NO color family already added
to app/static/js/map_app.js.

CSV columns: state_abbr, ballot_id (the real ballot identifier — whatever
the state itself calls it), title, description, election_date (YYYY-MM-DD),
decided (true/false), yes_pct, no_pct (0-100 fractions, blank unless
decided), source_url, official_text (true/false — whether `description` is
the verbatim official ballot question/title, vs. an AI-paraphrased summary
used when no official text could be sourced), yes_votes, no_votes (real
certified/reported vote counts, blank when only a percentage was sourced —
never back-computed from a percentage, since that would just be a rounded
guess dressed up as a precise count).

Only statewide (county_fips NULL) results are loaded by this script — no
county-level breakdown was sourced for most measures, so the county map
honestly shows "data unavailable" at the county level rather than a
fabricated breakdown. A measure that DOES have real sourced county-level
results for some subset of counties gets those inserted by a separate
one-off script instead, rather than growing this CSV to a per-county grain
it wasn't designed for.

Re-running after adding/editing rows is idempotent: matched by
state+district, so a re-run updates title/description/results in place
rather than duplicating.

One file holds one election cycle (ballot_measures.csv: 2026; ballot_measures_2027.csv: 2027).

Usage:
  python -m ingestion.load_ballot_measures [path/to/ballot_measures.csv]
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import (
    Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State,
)

DEFAULT_CSV = Path(__file__).resolve().parent / "ballot_measures.csv"


def parse_bool(s: str) -> bool:
    return (s or "").strip().lower() in ("true", "1", "yes")


def main(csv_path: Path) -> None:
    init_db()
    db = SessionLocal()
    try:
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        # Every Race query is scoped to one election year (app/db.py): scope this run to the file's, or a later cycle's races are never found and are added again.
        years = {date.fromisoformat(r["election_date"].strip()).year for r in rows}
        if len(years) > 1:
            raise ValueError(f"{csv_path.name} mixes election years {sorted(years)}")
        if years:
            db.info["election_year"] = years.pop()

        state_by_abbr = {s.abbr: s for s in db.query(State).all()}
        n_offices, n_results, errors = 0, 0, []

        for row in rows:
            abbr = row["state_abbr"].strip().upper()
            state = state_by_abbr.get(abbr)
            if state is None:
                errors.append(f"{abbr}: unknown state")
                continue

            election_date = date.fromisoformat(row["election_date"].strip())
            offices = (
                db.query(Office)
                .filter(Office.state_fips == state.fips, Office.type == OfficeType.BALLOT_MEASURE,
                        Office.district == row["ballot_id"])
                .order_by(Office.id)
                .all()
            )
            # A state that reuses a number (Louisiana's May and November Amendment 1) has one office per vote: take the one voted on that day.
            office = next((o for o in offices if any(r.election_date == election_date for r in o.races)), offices[0] if offices else None)
            if office is None:
                office = Office(state_fips=state.fips, type=OfficeType.BALLOT_MEASURE, district=row["ballot_id"])
                db.add(office)
                db.flush()
            office.title = row["title"]
            office.description = row.get("description") or None
            office.official_text = parse_bool(row.get("official_text", ""))
            n_offices += 1

            race = (
                db.query(Race)
                .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL)
                .first()
            )
            if race is None:
                race = Race(office_id=office.id, election_type=ElectionType.GENERAL, party=None,
                            election_date=election_date)
                db.add(race)
                db.flush()
            else:
                race.election_date = election_date

            candidates = {c.party: c for c in db.query(Candidate).filter(Candidate.race_id == race.id).all()}
            if "YES" not in candidates:
                yes_cand = Candidate(race_id=race.id, name="Yes", party="YES", incumbent=False, withdrawn=False)
                db.add(yes_cand)
                db.flush()
                candidates["YES"] = yes_cand
            if "NO" not in candidates:
                no_cand = Candidate(race_id=race.id, name="No", party="NO", incumbent=False, withdrawn=False)
                db.add(no_cand)
                db.flush()
                candidates["NO"] = no_cand

            decided = parse_bool(row.get("decided", ""))
            if decided:
                yes_pct = row.get("yes_pct")
                no_pct = row.get("no_pct")
                if not yes_pct or not no_pct:
                    errors.append(f"{abbr} {row['ballot_id']}: marked decided but missing yes_pct/no_pct")
                else:
                    timestamp = datetime.combine(election_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
                    yes_votes = row.get("yes_votes")
                    no_votes = row.get("no_votes")
                    votes_by_party = {
                        "YES": int(yes_votes) if yes_votes else None,
                        "NO": int(no_votes) if no_votes else None,
                    }
                    for party, pct in (("YES", float(yes_pct) / 100.0), ("NO", float(no_pct) / 100.0)):
                        existing = (
                            db.query(ResultSnapshot)
                            .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.candidate_id == candidates[party].id,
                                    ResultSnapshot.county_fips.is_(None))
                            .first()
                        )
                        if existing is None:
                            db.add(ResultSnapshot(
                                race_id=race.id, county_fips=None, candidate_id=candidates[party].id,
                                votes=votes_by_party[party], vote_pct=pct, pct_reporting=1.0, timestamp=timestamp,
                                is_final=True, winner=(pct > 0.5),
                            ))
                            n_results += 1

        db.commit()
        print(f"{n_offices} ballot measures loaded/updated, {n_results} new result snapshots.")
        if errors:
            print(f"{len(errors)} issues:")
            for e in errors:
                print(" ", e)
    finally:
        db.close()


if __name__ == "__main__":
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV
    main(csv_path)
