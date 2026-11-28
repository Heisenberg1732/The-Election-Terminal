"""Builds app/static/data/state_legislature_balance.json -- the pre-election balance of power of every partisan state legislative chamber with seats up in 2026, for the
"seats up for grabs" bar on a state's chamber map (the state counterpart of us_senate_balance.json / us_house_balance.json, same field names so one bar draws all of them).

Sources (nothing here is estimated):
  - Who holds each seat now: the Open States people repository (https://github.com/openstates/people, `data/<state>/legislature/*.yml`; public domain), one file per sitting legislator
    with chamber, district and party. Clone it (sparse: `git sparse-checkout set --no-cone '/data/*/legislature/*.yml'`) and pass the path.
  - Which seats are up: the database's own November 2026 general-election offices for that chamber (the same rows the chamber map draws); a chamber that is entirely up needs none.
  - Seats and seats up per chamber: the NCSL manifest already in app/static/data/legislative/manifest.json.

A chamber is written ONLY when its books reconcile: every seat up is accounted for as a sitting member in an up district or a vacancy, and no party's not-up seats go negative.
Otherwise it is left out and the page draws no bar for it (never a guessed one). Vacant seats and independents sit in `other`. Nebraska's nonpartisan Legislature is skipped.

Usage: python -m ingestion.build_state_legislature_balance PATH_TO_OPENSTATES_PEOPLE
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

from app.db import SessionLocal
from app.models.election import ElectionType, Office, OfficeType, Race
from app.services.wikipedia_legislative import norm_district_id
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
NONPARTISAN = {"31"}                                  # Nebraska
GENERAL_DATE = "2026-11-03"


def family(party: str | None) -> str:
    p = (party or "").lower()
    if p.startswith("democratic"):
        return "democratic"
    if p.startswith("republican"):
        return "republican"
    return "other"


def load_members(people: Path) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """(state abbr lower, 'upper'|'lower') -> [(normalised district, party family)]. Only roles with no end date count (the sitting members)."""
    out: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for path in sorted(people.glob("data/*/legislature/*.yml")):
        abbr = path.parts[-3]
        person = yaml.safe_load(path.read_text(encoding="utf-8"))
        roles = [r for r in person.get("roles", []) if r.get("type") in ("upper", "lower") and not r.get("end_date")]
        if not roles:
            continue
        role = roles[-1]
        party = (person.get("party") or [{}])[-1].get("name")
        out.setdefault((abbr, role["type"]), []).append((norm_district_id(str(role.get("district", ""))), family(party)))
    return out


def up_districts(db, fips: str, chamber: str) -> set[str]:
    office_type = (OfficeType.STATE_HOUSE if fips == "02" else OfficeType.STATE_LEG_LOWER) if chamber == "lower" else OfficeType.STATE_LEG_UPPER
    rows = (
        db.query(Office.district)
        .join(Race, Race.office_id == Office.id)
        .filter(Office.state_fips == fips, Office.type == office_type, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE)
        .distinct()
        .all()
    )
    return {norm_district_id(r[0]) for r in rows if r[0]}


def build(people: Path) -> dict:
    manifest = json.loads((DATA / "legislative" / "manifest.json").read_text(encoding="utf-8"))
    members = load_members(people)
    out: dict[str, dict] = {}
    skipped: dict[str, str] = {}
    with SessionLocal() as db:
        for state in manifest["states"]:
            fips, abbr = state["fips"], state["abbr"].lower()
            if fips in NONPARTISAN:
                continue
            for c in state["chambers"]:
                key, up, total = c["key"], c["seats_up"], c["seats_total"]
                tag = f"{state['abbr']} {key}"
                if not up or key not in ("upper", "lower"):
                    continue
                seated = members.get((abbr, key), [])
                if not seated or len(seated) > total:
                    skipped[tag] = f"{len(seated)} sitting members for {total} seats"
                    continue
                vacant = total - len(seated)
                before = {"democratic": 0, "republican": 0, "other": vacant}
                for _, fam in seated:
                    before[fam] += 1
                if up == total:
                    held_up = dict(before)
                else:
                    districts = up_districts(db, fips, key)
                    held_up = {"democratic": 0, "republican": 0, "other": 0}
                    for district, fam in seated:
                        if district in districts:
                            held_up[fam] += 1
                    shortfall = up - sum(held_up.values())
                    # Seats up with no sitting member are vacancies; more members than seats up means the up districts could not be matched.
                    if shortfall < 0 or shortfall > vacant:
                        skipped[tag] = f"up districts do not reconcile ({sum(held_up.values())} sitting members in {len(districts)} up districts for {up} seats up, {vacant} vacant)"
                        continue
                    held_up["other"] += shortfall
                not_up = {k: before[k] - held_up[k] for k in before}
                if min(not_up.values()) < 0 or sum(not_up.values()) != total - up:
                    skipped[tag] = f"not-up seats do not reconcile {not_up}"
                    continue
                out[f"{fips}_{key}"] = {
                    "totalSeats": total, "seatsUp": up, "majoritySeats": total // 2 + 1,
                    "democratic": {"before": before["democratic"], "up": held_up["democratic"], "notUp": not_up["democratic"]},
                    "republican": {"before": before["republican"], "up": held_up["republican"], "notUp": not_up["republican"]},
                    "other": {"before": before["other"], "up": held_up["other"], "notUp": not_up["other"]},
                    "vacantSeats": vacant,
                }
    print(f"{len(out)} chambers written; {len(skipped)} left out:")
    for tag, why in sorted(skipped.items()):
        print(f"  - {tag}: {why}")
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    result = build(Path(sys.argv[1]))
    atomic_write_json(DATA / "state_legislature_balance.json", result)
