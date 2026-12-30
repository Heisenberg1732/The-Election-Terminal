"""Record which party held each seat going into the election (Office.previous_party), the basis for labelling a result a FLIP.

Source: NPR's election-results state files (apps.npr.org/2026-election-results/data/states/{ST}.json), whose every House / Senate / Governor contest carries a `previousParty`. Where
NPR has none, incumbent-candidate data and the reviewed, election-scoped
previous_office_parties_2026.json supply the pre-election party. The reviewed
file includes open seats and identifies each source and office explicitly.

  python -m ingestion.load_previous_party [--dry-run]
"""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
import time
import urllib.request

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, State
from app.services.election_night_summary import party_family

URL = "https://apps.npr.org/2026-election-results/data/states/{abbr}.json"
NPR_OFFICE = {"H": OfficeType.HOUSE, "S": OfficeType.SENATE, "G": OfficeType.GOVERNOR}
PARTY = {"dem": "DEM", "democratic": "DEM", "gop": "REP", "rep": "REP", "republican": "REP", "ind": "OTHER", "independent": "OTHER", "other": "OTHER"}   # the app's party families: DEM | REP | OTHER
FALLBACK_TYPES = (OfficeType.HOUSE, OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE, OfficeType.LIEUTENANT_GOVERNOR, OfficeType.OTHER_STATEWIDE)
REVIEWED = Path(__file__).with_name('previous_office_parties_2026.json')


def apply_reviewed(db, entries, dry_run=False):
    changed = 0
    for entry in entries:
        if entry['previous_party'] not in {'DEM', 'REP', 'OTHER'} or not entry['source_url'].startswith('https://'):
            raise ValueError('Invalid reviewed prior-party record')
        offices = db.query(Office).join(State).filter(
            State.abbr == entry['state'], Office.type == OfficeType(entry['office_type']),
            Office.title == entry.get('title'), Office.district == entry.get('district'),
            Office.races.any(election_date=entry['election_date'], election_type=ElectionType.GENERAL),
        ).all()
        if len(offices) != 1:
            raise ValueError(f'Reviewed office must match uniquely: {entry}')
        office = offices[0]
        if office.previous_party != entry['previous_party']:
            changed += 1
            if not dry_run:
                office.previous_party = entry['previous_party']
    return changed


def fetch(abbr: str) -> dict | None:
    for attempt in range(3):
        try:
            req = urllib.request.Request(URL.format(abbr=abbr), headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"})
            raw = urllib.request.urlopen(req, timeout=30).read()
            return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        except Exception:
            time.sleep(1 + attempt)
    return None


def main(dry_run: bool, skip_npr: bool = False) -> None:
    init_db()
    db = SessionLocal()
    set_npr = set_incumbent = 0
    try:
        for state in db.query(State).all():
            if skip_npr:
                break
            data = fetch(state.abbr)
            if not data:
                print(f"  {state.abbr}: NPR file unavailable")
                continue
            offices = db.query(Office).filter(Office.state_fips == state.fips).all()
            for row in data.get("results", []):
                if row.get("level") != "state" or row.get("office") not in NPR_OFFICE or row.get("type") not in ("General", "Special General", "Nonpartisan Election"):      # Louisiana's open contest is the latter
                    continue
                party = PARTY.get(str(row.get("previousParty") or "").strip().lower())
                if party is None:
                    continue
                kind = NPR_OFFICE[row["office"]]
                matches = [o for o in offices if o.type == kind]
                if kind == OfficeType.HOUSE:
                    seat = str(row.get("seatNumber") or "").strip()
                    districts = {o.district for o in matches}
                    want = "00" if len(districts) == 1 and "00" in districts else (f"{int(seat):02d}" if seat.isdigit() else None)
                    matches = [o for o in matches if o.district == want]
                elif len(matches) != 1:
                    continue
                for office in matches:
                    if office.previous_party != party:
                        set_npr += 1
                        if not dry_run:
                            office.previous_party = party
        for office in db.query(Office).filter(Office.type.in_(FALLBACK_TYPES), Office.previous_party.is_(None)).all():
            sitting = db.query(Candidate).join(Candidate.race).filter(Candidate.race.has(office_id=office.id), Candidate.incumbent.is_(True)).all()
            families = {party_family(c.party) for c in sitting}
            families.discard(None)
            if len(families) == 1:
                set_incumbent += 1
                if not dry_run:
                    office.previous_party = families.pop()
        set_reviewed = apply_reviewed(db, json.loads(REVIEWED.read_text(encoding='utf-8'))['offices'], dry_run) if REVIEWED.exists() else 0
        if not dry_run:
            db.commit()
        print(f"previous party set from NPR: {set_npr}; from incumbent data: {set_incumbent}; from reviewed sources: {set_reviewed}{' (dry run)' if dry_run else ''}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument('--skip-npr', action='store_true', help='Keep existing NPR baselines while filling other offices')
    args = parser.parse_args()
    main(args.dry_run, args.skip_npr)
