"""Loads official precinct results for the "Subdivision by: Precinct" map (every state without the municipal map; see app/geo/precinct_boundaries.py).

A precinct file is one CSV, one row per precinct and candidate (the same strict contract as ingestion/load_municipal_results.py):

    race_id, geoid, county, precinct, candidate, votes, pct_reporting, is_final, source_name, source_url

  * race_id        the app's race (a House race is one district's race), required;
  * geoid          the precinct's Census voting-district GEOID (state + county + the state's precinct code) -- OR leave it empty and give county + precinct (the state's own precinct code, or its
                   printed name), matched exactly against the state's boundary file; "county" may be the county's name or its 5-digit FIPS;
  * candidate      the candidate as printed in the source, matched to ONE of the race's candidates by name -- OR candidate_id (the app's id);
  * votes          the precinct's own count; shares are computed here from the file's rows for that precinct, never copied from anywhere else;
  * total_votes    optional: all votes cast in the contest in that precinct (write-ins and unlisted choices included);
  * pct_reporting  optional, 0-1 (default 1.0); is_final optional (true/false); source_name (required) / source_url: who published it.

A row that cannot be tied to exactly one race, candidate AND precinct is rejected and reported, never guessed; a precinct missing a candidate of its race is rejected as a whole. Re-loading the same
file replaces its own rows (same race + source_name).

    python -m ingestion.load_precinct_results results.csv [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session, joinedload

from app.geo.precinct_boundaries import PRECINCT_STATES, state_path
from app.models.election import PrecinctSnapshot, Race
from ingestion.load_municipal_results import candidate_for, fold, parse_bool


class Crosswalk:
    """A state's precincts by GEOID, by (county, code) and by (county, name), read from the boundary file the map itself draws."""

    def __init__(self, state_fips: str):
        self.by_geoid: dict[str, dict] = {}
        self.by_code: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        collection = json.loads(state_path(state_fips).read_text(encoding="utf-8"))
        for feature in collection["features"]:
            props = feature["properties"]
            self.by_geoid[props["fips"]] = props
            for county in {fold(props["county_name"]), props["county_fips"]}:
                self.by_code[(county, fold(props["code"]))].append(props["fips"])
                self.by_name[(county, fold(props["name"].split(" (")[0]))].append(props["fips"])

    def resolve(self, geoid: str, county: str, precinct: str) -> tuple[str | None, str]:
        geoid = (geoid or "").strip()
        if geoid:
            return (geoid, "") if geoid in self.by_geoid else (None, f"unknown precinct GEOID {geoid}")
        key = (fold(county) if not (county or "").strip().isdigit() else county.strip(), fold(precinct))
        hits = set(self.by_code.get(key, [])) or set(self.by_name.get(key, []))
        if len(hits) == 1:
            return next(iter(hits)), ""
        return None, (f"no precinct {precinct!r} in {county!r}" if not hits else f"{precinct!r} in {county!r} is ambiguous ({len(hits)} matches)")


def load_rows(db: Session, rows: list[dict], *, dry_run: bool = False, now: datetime | None = None) -> dict:
    """Validates and (unless dry_run) stores the rows. Returns {'loaded': n, 'precincts': n, 'rejected': [reason, ...], 'races': [...]}."""
    now = now or datetime.now(timezone.utc)
    rejected: list[str] = []
    crosswalks: dict[str, Crosswalk] = {}
    races: dict[int, Race] = {}
    grouped: dict[tuple[int, str, str], dict] = {}
    tainted: set[tuple[int, str]] = set()
    for number, row in enumerate(rows, start=2):
        try:
            race_id = int(row["race_id"])
        except (KeyError, ValueError):
            rejected.append(f"line {number}: no race_id")
            continue
        race = races.get(race_id) or db.get(Race, race_id, options=[joinedload(Race.candidates), joinedload(Race.office)])
        if race is None:
            rejected.append(f"line {number}: unknown race {race_id}")
            continue
        races[race_id] = race
        state = race.office.state_fips
        if state not in PRECINCT_STATES:
            rejected.append(f"line {number}: {state} has no precinct map")
            continue
        try:
            crosswalk = crosswalks.setdefault(state, Crosswalk(state))
        except OSError:
            rejected.append(f"line {number}: precinct boundaries for {state} are not built (python -m app.geo.precinct_boundaries {state})")
            continue
        geoid, why = crosswalk.resolve(row.get("geoid", ""), row.get("county", ""), row.get("precinct", ""))
        if geoid is None:
            rejected.append(f"line {number}: {why}")
            continue
        explicit = str(row.get("candidate_id") or "").strip()
        candidate = next((c for c in race.candidates if str(c.id) == explicit and not c.withdrawn), None) if explicit else candidate_for(race, row.get("candidate", ""))
        if candidate is None:
            rejected.append(f"line {number}: {(explicit and 'candidate_id ' + explicit) or repr(row.get('candidate'))} is not exactly one candidate of race {race_id}")
            tainted.add((race_id, geoid))
            continue
        try:
            votes = int(str(row.get("votes", "")).replace(",", "").strip())
        except ValueError:
            rejected.append(f"line {number}: votes {row.get('votes')!r} is not a number")
            tainted.add((race_id, geoid))
            continue
        source = (row.get("source_name") or "").strip()
        if not source:
            rejected.append(f"line {number}: source_name is required (who published it)")
            tainted.add((race_id, geoid))
            continue
        slot = grouped.setdefault((race_id, source, geoid), {"candidates": {}, "url": (row.get("source_url") or "").strip(), "pct": row.get("pct_reporting"), "final": row.get("is_final"), "total": row.get("total_votes")})
        if candidate.id in slot["candidates"]:
            rejected.append(f"line {number}: {candidate.name} appears twice for the same precinct")
            tainted.add((race_id, geoid))
            continue
        slot["candidates"][candidate.id] = votes

    carried: dict[tuple[int, str], set[int]] = defaultdict(set)
    for (race_id, source, _), slot in grouped.items():
        carried[(race_id, source)] |= set(slot["candidates"])
    stored: list[PrecinctSnapshot] = []
    for (race_id, source, geoid), slot in grouped.items():
        race = races[race_id]
        expected = carried[(race_id, source)]
        if (race_id, geoid) in tainted:
            rejected.append(f"race {race_id}, {geoid}: a row of this precinct was rejected, so none of it is loaded")
            continue
        if set(slot["candidates"]) != expected:
            names = {c.id: c.name for c in race.candidates}
            missing = sorted(names.get(cid, str(cid)) for cid in expected - set(slot["candidates"]))
            rejected.append(f"race {race_id}, {geoid}: missing {', '.join(missing) or 'none'}; a precinct needs every candidate the file carries for its race")
            continue
        total = sum(slot["candidates"].values())
        try:
            everyone = int(str(slot["total"] or "").replace(",", "").strip())
            total = everyone if everyone >= total else total
        except ValueError:
            pass
        try:
            pct_reporting = float(slot["pct"]) if str(slot["pct"] or "").strip() else 1.0
        except ValueError:
            pct_reporting = 1.0
        final = parse_bool(slot["final"])
        leader = max(slot["candidates"].values())
        for candidate_id, votes in slot["candidates"].items():
            stored.append(PrecinctSnapshot(
                race_id=race_id, precinct_geoid=geoid, candidate_id=candidate_id, votes=votes, vote_pct=(votes / total) if total else None, pct_reporting=pct_reporting, timestamp=now,
                is_final=final, winner=(True if final and votes == leader and total else None), source_name=source, source_url=slot["url"] or None))

    if not dry_run and stored:
        for race_id, source in {(s.race_id, s.source_name) for s in stored}:       # re-running a file replaces its own rows
            db.query(PrecinctSnapshot).filter(PrecinctSnapshot.race_id == race_id, PrecinctSnapshot.source_name == source).delete(synchronize_session=False)
        db.add_all(stored)
        db.commit()
    return {"loaded": len(stored), "precincts": len({(s.race_id, s.precinct_geoid) for s in stored}), "rejected": rejected, "races": sorted({s.race_id for s in stored}), "dry_run": dry_run}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="validate everything, write nothing")
    args = parser.parse_args(argv)
    from app.db import SessionLocal, init_db

    init_db()
    with args.csv_file.open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    db = SessionLocal()
    try:
        result = load_rows(db, rows, dry_run=args.dry_run)
    finally:
        db.close()
    print(f"{'would load' if args.dry_run else 'loaded'} {result['loaded']} rows for {result['precincts']} precincts in races {result['races']}")
    for reason in result["rejected"][:40]:
        print("  rejected:", reason)
    if len(result["rejected"]) > 40:
        print(f"  ... and {len(result['rejected']) - 40} more rejected")
    return 1 if result["rejected"] and not result["loaded"] else 0


if __name__ == "__main__":
    sys.exit(main())
