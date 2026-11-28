"""Finds each GENERAL-election Senate/House candidate's real FEC
candidate_id, and records it as a FecCandidateMapping row (see
app/models/election.py). The actual fundraising totals are never stored
here -- see app/services/fec_service.py for the always-live fetch used at
request time.

FEC only regulates FEDERAL campaigns -- Governor and other statewide
offices are out of scope entirely (no FEC record exists for them), and
PRIMARY races are skipped too (a specific candidate's FEC identity doesn't
depend on which of this app's races they're attached to, and every
candidate who appears in a GENERAL race also appears -- same Candidate
row -- wherever else they're on the ballot, so matching only the GENERAL
race already covers every primary survivor).

Uses OpenFEC's public API (https://api.open.fec.gov/v1, no signup needed
for the DEMO_KEY, but see FEC_API_KEY in app/services/fec_service.py --
DEMO_KEY caps out at 40 requests/hour, a real key at 1,000/hour):
  GET /v1/candidates/?state=..&office=..&district=..&cycle=2026
      -- every FEC-registered candidate for one race's office+district,
      one request covers every candidate in that race at once.

Matching is deliberately conservative, per CLAUDE.md's no-fabrication
rule: only candidate_status == "C" (FEC's own "currently active this
cycle" flag -- filters out a perennial filer's stale prior-cycle
candidate_ids) rows are considered, matched to our own Candidate rows by
last name; when more than one FEC candidate shares a last name, party is
used to disambiguate, and a race that still can't be resolved to exactly
one FEC candidate per our Candidate row is simply left unmapped rather
than guessed at.

Usage:
  python -m ingestion.match_fec_candidates              # dry run, every GENERAL Senate/House race
  python -m ingestion.match_fec_candidates --commit      # actually write matches
  python -m ingestion.match_fec_candidates --race-id 19 --commit   # one race, for debugging
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone

import httpx

from app.db import SessionLocal, init_db
from app.models.election import ElectionType, FecCandidateMapping, Office, OfficeType, Race, State
from app.services.fec_service import FEC_CYCLE, api_key
from app.services.polymarket_service import last_name, party_family

FEC_BASE_URL = "https://api.open.fec.gov/v1"

_OFFICE_TO_FEC = {
    OfficeType.SENATE: "S",
    OfficeType.HOUSE: "H",
    OfficeType.HOUSE_SPECIAL: "H",
}


def _fec_last_name(fec_name: str) -> str:
    """FEC's own `name` field is "LASTNAME, FIRST MIDDLE SUFFIX" -- the
    surname is already isolated before the first comma, no suffix-stripping
    needed (unlike a "Firstname Lastname" source)."""
    return fec_name.split(",")[0].strip().lower()


def _fetch_fec_candidates(office: Office, state_abbr: str) -> list[dict]:
    # FEC's API takes the USPS 2-letter state abbreviation, not our own
    # Office.state_fips -- a real bug caught during testing: querying with
    # the raw FIPS code ("13") silently returns zero results rather than
    # an error, which would otherwise look identical to "no FEC candidates
    # exist for this race" and leave the whole feature quietly empty.
    params = {
        "api_key": api_key(),
        "state": state_abbr,
        "office": _OFFICE_TO_FEC[office.type],
        "cycle": FEC_CYCLE,
        "per_page": 100,
    }
    if office.type in (OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL):
        params["district"] = office.district
    resp = httpx.get(f"{FEC_BASE_URL}/candidates/", params=params, timeout=15.0)
    resp.raise_for_status()
    return resp.json().get("results") or []


def find_mappings_for_race(db, race: Race) -> dict[int, str]:
    """Returns {candidate_id: fec_candidate_id} for whichever of this
    race's candidates could be confidently matched. Prints its reasoning,
    since this is meant to be reviewed, not blindly trusted."""
    office = race.office
    candidates = [c for c in race.candidates if not c.withdrawn]
    if not candidates:
        return {}

    state = db.get(State, office.state_fips)
    try:
        fec_candidates = _fetch_fec_candidates(office, state.abbr)
    except httpx.HTTPError as exc:
        print(f"  [race {race.id}] {office.state_fips} {office.type.value} {office.district or ''}: search failed: {exc}")
        return {}

    active = [fc for fc in fec_candidates if fc.get("candidate_status") == "C"]
    by_last_name: dict[str, list[dict]] = {}
    for fc in active:
        by_last_name.setdefault(_fec_last_name(fc["name"]), []).append(fc)

    mapped: dict[int, str] = {}
    unmatched: list[str] = []
    for candidate in candidates:
        options = by_last_name.get(last_name(candidate.name))
        if not options:
            unmatched.append(candidate.name)
            continue
        if len(options) > 1:
            # Disambiguate by party family (DEM/REP/IND) when more than one
            # active FEC candidate this cycle shares this last name.
            options = [o for o in options if party_family(o.get("party")) == party_family(candidate.party)] or options
        if len(options) != 1:
            print(f"  [race {race.id}] {candidate.name}: ambiguous ({len(options)} active FEC candidates share this last name) -- skipped")
            continue
        mapped[candidate.id] = options[0]["candidate_id"]

    if mapped:
        matched_desc = ", ".join(
            f"{c.name} -> {mapped[c.id]}" for c in candidates if c.id in mapped
        )
        print(f"  [race {race.id}] {office.state_fips} {office.type.value} {office.district or ''}: {matched_desc}")
    if unmatched:
        print(f"  [race {race.id}] no active FEC candidate found for: {', '.join(unmatched)}")
    return mapped


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true", help="Write matches to the database (default: dry run)")
    parser.add_argument("--race-id", type=int, default=None, help="Only match this one race")
    parser.add_argument(
        "--office",
        choices=["SENATE", "HOUSE", "HOUSE_SPECIAL"],
        default=None,
        help="Only match races for this office type (e.g. --office SENATE to run the ~30 Senate races "
             "first on DEMO_KEY's 40/hour cap, before running the ~440 House races on a real key)",
    )
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        if args.race_id is not None:
            races = [r for r in [db.get(Race, args.race_id)] if r is not None]
        else:
            office_types = [OfficeType[args.office]] if args.office else [OfficeType.SENATE, OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL]
            races = (
                db.query(Race)
                .join(Office)
                .filter(
                    Race.election_type == ElectionType.GENERAL,
                    Office.type.in_(office_types),
                )
                .all()
            )

        print(f"Checking {len(races)} GENERAL Senate/House race(s) for FEC matches...")
        n_matched = 0
        for race in races:
            mapping = find_mappings_for_race(db, race)
            time.sleep(0.5)  # be polite to the public API, and stay well under DEMO_KEY's 40/hr cap
            if not mapping:
                continue
            n_matched += len(mapping)
            if args.commit:
                for candidate_id, fec_candidate_id in mapping.items():
                    existing = db.get(FecCandidateMapping, candidate_id)
                    if existing:
                        existing.fec_candidate_id = fec_candidate_id
                        existing.matched_at = datetime.now(timezone.utc)
                    else:
                        db.add(FecCandidateMapping(
                            candidate_id=candidate_id,
                            fec_candidate_id=fec_candidate_id,
                            matched_at=datetime.now(timezone.utc),
                        ))
        if args.commit:
            db.commit()
            print(f"Committed {n_matched} candidate mapping(s).")
        else:
            print(f"Dry run: {n_matched} candidate(s) would be mapped. Re-run with --commit to write them.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
