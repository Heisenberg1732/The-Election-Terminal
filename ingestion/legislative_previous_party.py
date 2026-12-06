"""Which party held each single-member state legislative district going into the 2026 election -- what makes a district's result a HOLD or a FLIP.

The flip shading, the "Dem flip" / "Rep flip" label and the "+FLIP" badge of every other U.S. office read `Office.previous_party` (election_night_summary.summarize_race); the state
legislative offices never had it. This fills it from the same source the chamber seat bars use (the Open States people repository: the member each district had ON ELECTION DAY, see
build_state_legislature_balance.load_members), and, for a district whose member has already been replaced in that data (a member sworn in the day after the election), from the
incumbent the November ballot itself lists. A district with two or more seats, with no member, or whose members are of different parties is left empty: no flip is ever guessed.

  python -m ingestion.legislative_previous_party build PATH_TO_OPENSTATES_PEOPLE     # writes ingestion/legislative_previous_party.json (reviewable, kept in the repository)
  python -m ingestion.legislative_previous_party apply [--dry-run]                    # sets Office.previous_party from that file (idempotent)

`apply` changes the database: **run it again on the server after a publish.**
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race
from app.services.polling_service import party_family
from app.services.wikipedia_legislative import norm_district_id
from ingestion.atomic_write import atomic_write_json
from ingestion.build_state_legislature_balance import GENERAL_DATE, family, load_members

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "ingestion" / "legislative_previous_party.json"
CODE = {"democratic": "DEM", "republican": "REP", "other": "OTHER"}
OFFICE_TYPES = {"upper": OfficeType.STATE_LEG_UPPER, "lower": OfficeType.STATE_LEG_LOWER}


def district_key(district: str) -> str:
    return norm_district_id(re.sub(r"^0+(?=[A-Za-z])", "", district or ""))


def build(people: Path) -> dict[str, str]:
    members = load_members(people)
    out: dict[str, str] = {}
    with SessionLocal() as db:
        for office in db.query(Office).filter(Office.type.in_([*OFFICE_TYPES.values(), OfficeType.STATE_HOUSE])).all():
            if (office.seats or 1) > 1 or not office.district:
                continue
            chamber = "upper" if office.type == OfficeType.STATE_LEG_UPPER else "lower"
            abbr = _abbr(db, office.state_fips)
            held = [fam for d, fam, _name in members.get((abbr, chamber), []) if d == district_key(office.district)]
            if len(held) == 1:
                out[f"{office.state_fips}_{chamber}_{district_key(office.district)}"] = CODE[held[0]]
                continue
            if len(held) > 1:
                continue
            incumbents = {party_family(p) for (p,) in db.query(Candidate.party).join(Race, Candidate.race_id == Race.id)
                          .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE, Candidate.incumbent.is_(True))}
            if len(incumbents) == 1:
                out[f"{office.state_fips}_{chamber}_{district_key(office.district)}"] = next(iter(incumbents))
    return out


_ABBRS: dict[str, str] = {}


def _abbr(db, fips: str) -> str:
    if not _ABBRS:
        from app.models.election import State
        _ABBRS.update({s.fips: s.abbr.lower() for s in db.query(State).all()})
    return _ABBRS.get(fips, "")


def apply(dry_run: bool = False) -> int:
    table = json.loads(FILE.read_text(encoding="utf-8"))
    changed = 0
    with SessionLocal() as db:
        for office in db.query(Office).filter(Office.type.in_([*OFFICE_TYPES.values(), OfficeType.STATE_HOUSE])).all():
            if not office.district:
                continue
            chamber = "upper" if office.type == OfficeType.STATE_LEG_UPPER else "lower"
            party = table.get(f"{office.state_fips}_{chamber}_{district_key(office.district)}")
            if party and office.previous_party != party:
                changed += 1
                if not dry_run:
                    office.previous_party = party
        if not dry_run:
            db.commit()
    return changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("people", type=Path)
    a = sub.add_parser("apply")
    a.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "build":
        table = build(args.people)
        atomic_write_json(FILE, dict(sorted(table.items())))
        print(f"{len(table)} districts with a known holder written to {FILE.name}")
        return 0
    print(f"{apply(args.dry_run)} office(s) updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
