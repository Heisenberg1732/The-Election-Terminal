"""Loads official municipal results (township / city / town / borough) for the "Subdivision by: Municipality" maps (app/geo/municipal_boundaries.MUNICIPAL_STATES).

No state publishes these for all races in one place, so results arrive as official files (a county clerk's or a state's export) reduced to one CSV, one row per municipality and candidate:

    race_id, geoid, county, municipality, candidate, votes, pct_reporting, is_final, source_name, source_url

  * race_id        the app's race (a House race is one district's race), required;
  * geoid          the municipality's Census 10-digit GEOID -- OR leave it empty and give county + municipality names, matched exactly against the state's boundaries;
  * candidate      the candidate as printed in the source, matched to ONE of the race's candidates by name (accents, case and punctuation aside); a Yes/No question uses Yes / No -- OR
                   give candidate_id (the app's id), which skips the name match;
  * votes          the municipality's own count; vote shares are computed here from the file's rows for that municipality, never copied from anywhere else;
  * total_votes    optional: the municipality's votes for EVERY choice in the contest (write-ins and choices not in the app included), so shares are of all votes cast, as a source shows them;
  * pct_reporting  optional, 0-1 (default 1.0: a certified municipal file is complete); is_final optional (true/false);
  * source_name / source_url  who published it (shown on the map's note and kept for audit).

Strict by design: a row that cannot be tied to exactly one race, candidate AND municipality is rejected and reported, never guessed; a municipality missing a candidate of its race is rejected as a
whole (a partial set of candidates would make the shares wrong). Loading the same file again replaces its own rows (same race + source_name), so it is safe to re-run.

    python -m ingestion.load_municipal_results results.csv [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session, joinedload

from app.geo.municipal_boundaries import MUNICIPAL_STATES, state_path
from app.models.election import MunicipalSnapshot, Race

SUFFIXES = {"township", "twp", "city", "town", "borough", "village", "charter", "plantation"}


def fold(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def bare(text: str | None) -> str:
    """A municipality name without its type word ("Parsippany-Troy Hills Twp" -> "parsippany troy hills")."""
    return " ".join(w for w in fold(text).split() if w not in SUFFIXES)


class Crosswalk:
    """A state's municipalities by GEOID and by (county, name), read from the boundary file the map itself draws."""

    def __init__(self, state_fips: str):
        self.state_fips = state_fips
        self.by_geoid: dict[str, dict] = {}
        self.by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        collection = json.loads(state_path(state_fips).read_text(encoding="utf-8"))
        for feature in collection["features"]:
            props = feature["properties"]
            self.by_geoid[props["fips"]] = props
            county = bare(props["county_name"])
            for name in {bare(props["name"].split(" (")[0]), fold(props["name"].split(" (")[0])}:
                self.by_name[(county, name)].append(props["fips"])

    def resolve(self, geoid: str, county: str, municipality: str) -> tuple[str | None, str]:
        geoid = (geoid or "").strip()
        if geoid:
            return (geoid, "") if geoid in self.by_geoid else (None, f"unknown municipality GEOID {geoid}")
        hits = set(self.by_name.get((bare(county), bare(municipality)), [])) or set(self.by_name.get((bare(county), fold(municipality)), []))
        if len(hits) == 1:
            return next(iter(hits)), ""
        return None, (f"no municipality {municipality!r} in {county!r} County" if not hits else f"{municipality!r} in {county!r} County is ambiguous ({len(hits)} matches)")


def candidate_for(race: Race, printed: str):
    """The race's one active candidate whose name matches the source's, or None."""
    want = fold(printed)
    if want in {"yes", "for", "approve"}:
        hits = [c for c in race.candidates if not c.withdrawn and (c.party or "").upper() == "YES"]
    elif want in {"no", "against", "reject"}:
        hits = [c for c in race.candidates if not c.withdrawn and (c.party or "").upper() == "NO"]
    else:
        tokens = set(want.split())
        hits = [c for c in race.candidates if not c.withdrawn and set(fold(c.name).split()) == tokens]
    return hits[0] if len(hits) == 1 else None


def parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y", "final"}


def load_rows(db: Session, rows: list[dict], *, dry_run: bool = False, now: datetime | None = None) -> dict:
    """Validates and (unless dry_run) stores the rows. Returns {'loaded': n, 'municipalities': n, 'rejected': [reason, ...], 'races': [...]}."""
    now = now or datetime.now(timezone.utc)
    rejected: list[str] = []
    crosswalks: dict[str, Crosswalk] = {}
    races: dict[int, Race] = {}
    grouped: dict[tuple[int, str, str], dict] = {}                     # (race, source, geoid) -> {candidate_id: row}
    tainted: set[tuple[int, str]] = set()                              # (race, geoid) where ANY row was rejected: that municipality's remaining rows would give wrong shares
    for number, row in enumerate(rows, start=2):                       # line 1 of the CSV is the header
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
        if state not in MUNICIPAL_STATES:
            rejected.append(f"line {number}: {race.office.state_fips} has no municipal map")
            continue
        try:
            if state not in crosswalks:
                crosswalks[state] = Crosswalk(state)
            crosswalk = crosswalks[state]
        except OSError:
            rejected.append(f"line {number}: municipal boundaries for {state} are not built (python -m app.geo.municipal_boundaries {state})")
            continue
        geoid, why = crosswalk.resolve(row.get("geoid", ""), row.get("county", ""), row.get("municipality", ""))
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
            rejected.append(f"line {number}: {candidate.name} appears twice for the same municipality")
            tainted.add((race_id, geoid))
            continue
        slot["candidates"][candidate.id] = votes

    # A municipality needs every candidate the FILE carries for its race (the union over the file's municipalities): a municipality with only some of them would have wrong shares. Judged against
    # the file, not against every active row in the database, so a race with a duplicate candidate row (one person entered twice) can still load.
    carried: dict[tuple[int, str], set[int]] = defaultdict(set)
    for (race_id, source, _), slot in grouped.items():
        carried[(race_id, source)] |= set(slot["candidates"])
    stored: list[MunicipalSnapshot] = []
    for (race_id, source, geoid), slot in grouped.items():
        race = races[race_id]
        expected = carried[(race_id, source)]
        if (race_id, geoid) in tainted:
            rejected.append(f"race {race_id}, {geoid}: a row of this municipality was rejected, so none of it is loaded")
            continue
        if set(slot["candidates"]) != expected:
            names = {c.id: c.name for c in race.candidates}
            missing = sorted(names.get(cid, str(cid)) for cid in expected - set(slot["candidates"]))
            rejected.append(f"race {race_id}, {geoid}: missing {', '.join(missing) or 'none'}; a municipality needs every candidate the file carries for its race")
            continue
        total = sum(slot["candidates"].values())
        try:
            everyone = int(str(slot["total"] or "").replace(",", "").strip())                  # all votes cast in the contest here, write-ins and unlisted choices included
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
            stored.append(MunicipalSnapshot(
                race_id=race_id, municipality_geoid=geoid, candidate_id=candidate_id, votes=votes, vote_pct=(votes / total) if total else None, pct_reporting=pct_reporting, timestamp=now,
                is_final=final, winner=(True if final and votes == leader and total else None), source_name=source, source_url=slot["url"] or None))

    if not dry_run and stored:
        for race_id, source in {(s.race_id, s.source_name) for s in stored}:       # re-running a file replaces its own rows
            db.query(MunicipalSnapshot).filter(MunicipalSnapshot.race_id == race_id, MunicipalSnapshot.source_name == source).delete(synchronize_session=False)
        db.add_all(stored)
        db.commit()
    return {"loaded": len(stored), "municipalities": len({(s.race_id, s.municipality_geoid) for s in stored}), "rejected": rejected, "races": sorted({s.race_id for s in stored}), "dry_run": dry_run}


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
    print(f"{'would load' if args.dry_run else 'loaded'} {result['loaded']} rows for {result['municipalities']} municipalities in races {result['races']}")
    for reason in result["rejected"][:40]:
        print("  rejected:", reason)
    if len(result["rejected"]) > 40:
        print(f"  ... and {len(result['rejected']) - 40} more rejected")
    return 1 if result["rejected"] and not result["loaded"] else 0


if __name__ == "__main__":
    sys.exit(main())
