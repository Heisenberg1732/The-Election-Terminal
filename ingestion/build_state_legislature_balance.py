"""Builds app/static/data/state_legislature_balance.json -- the pre-election balance of power of every partisan state legislative chamber with seats up in 2026, for the
"seats up for grabs" bar on a state's chamber map (the state counterpart of us_senate_balance.json / us_house_balance.json, same field names so one bar draws all of them).

Sources (nothing here is estimated):
  - Who holds each seat now: the Open States people repository (https://github.com/openstates/people, `data/<state>/legislature/*.yml`; public domain), one file per sitting legislator
    with chamber, district and party. Clone it (sparse: `git sparse-checkout set --no-cone '/data/*/legislature/*.yml'`) and pass the path.
  - Which seats are up: the database's own November 2026 general-election offices for that chamber (the same rows the chamber map draws); a chamber that is entirely up needs none.
  - Seats and seats up per chamber: the NCSL manifest already in app/static/data/legislative/manifest.json.

Seats up are read from the database's own November 2026 offices (the districts the chamber map draws), not from the NCSL count, whenever the two differ: a special election on the
same ballot (Colorado, Florida, Wyoming, North Dakota) is a real seat up, and the NCSL figure leaves it out. In a district that elects fewer seats than it has members (West Virginia's
two-senator districts) the seat up is the member of the party that holds both seats, or -- when the two senators are of different parties -- the one the ballot lists as the incumbent.

A chamber is written ONLY when its books reconcile: every seat up is accounted for as a sitting member in an up district or a vacancy, and no party's not-up seats go negative.
Otherwise it is left out and the page draws no bar for it (never a guessed one). Vacant seats and independents sit in `other`. Nebraska's nonpartisan Legislature is skipped.

Usage: python -m ingestion.build_state_legislature_balance PATH_TO_OPENSTATES_PEOPLE
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

from app.db import SessionLocal
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race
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


ELECTION_DAY = "2026-11-03"
NON_VOTING = re.compile(r"tribe|band of|nation|indians", re.I)       # Maine's tribal representatives sit in the House but hold no vote


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return re.sub(r"[^a-z ]", "", "".join(ch for ch in text if not unicodedata.combining(ch)).lower()).strip()


def load_members(people: Path) -> dict[tuple[str, str], list[tuple[str, str, str]]]:
    """(state abbr lower, 'upper'|'lower') -> [(normalised district, party family, name)] of the members holding a seat ON ELECTION DAY: a role that began by then and has not
    ended (a member sworn in after the election, or one who left before it, does not count). Non-voting tribal delegates are left out."""
    out: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    for path in sorted(people.glob("data/*/legislature/*.yml")):
        abbr = path.parts[-3]
        person = yaml.safe_load(path.read_text(encoding="utf-8"))
        roles = [r for r in person.get("roles", []) if r.get("type") in ("upper", "lower")
                 and str(r.get("start_date") or "0000") <= ELECTION_DAY and (not r.get("end_date") or str(r["end_date"]) > ELECTION_DAY)]
        if not roles:
            continue
        role = roles[-1]
        if NON_VOTING.search(str(role.get("district", ""))):
            continue
        party = (person.get("party") or [{}])[-1].get("name")
        out.setdefault((abbr, role["type"]), []).append((norm_district_id(str(role.get("district", ""))), family(party), person.get("name") or ""))
    return out


def wikipedia_before(fips: str, key: str, total: int) -> dict[str, int] | None:
    """The chamber's composition going into the election as its own Wikipedia infobox states it (`seats_before1..3` beside `party1..3`), for a chamber where Open States has already
    replaced members who left office on election night (Nevada's new Assembly members are listed from 4 Nov, their predecessors are gone). None unless Democrats and Republicans are named
    and the figures fit the chamber."""
    path = ROOT / "ingestion" / "wikipedia_cache" / f"{fips}_{key}.txt"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    before = {"democratic": 0, "republican": 0}
    for n in (1, 2, 3):
        party = re.search(rf"^\|\s*party{n}\s*=\s*(.+)$", text, re.M)
        seats = re.search(rf"^\|\s*seats_before{n}\s*=\s*\W*(\d+)", text, re.M)
        if party and seats:
            fam = family(re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", party.group(1)))
            if fam in before:
                before[fam] += int(seats.group(1))
    return before if before["democratic"] > 0 and before["republican"] > 0 and total - 3 <= sum(before.values()) <= total else None


def wikipedia_up_holders(fips: str, key: str) -> set[str]:
    """Folded names of the members whose seats the chamber's Wikipedia page lists as being contested (`before_election = [[Name]]` in each contest's box) -- the seat-up holder even when
    that member is retiring and so is not an incumbent on the ballot."""
    path = ROOT / "ingestion" / "wikipedia_cache" / f"{fips}_{key}.txt"
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return {fold(m) for m in re.findall(r"^\|\s*before_election\s*=\s*\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", text, re.M)}


def up_districts(db, fips: str, chamber: str) -> dict[str, tuple[int, set[str]]]:
    """Normalised district -> (seats up there, folded names of the incumbents on that ballot) for the chamber's November 2026 general-election contests."""
    office_type = (OfficeType.STATE_HOUSE if fips == "02" else OfficeType.STATE_LEG_LOWER) if chamber == "lower" else OfficeType.STATE_LEG_UPPER
    rows = (
        db.query(Office.id, Office.district, Office.seats)
        .join(Race, Race.office_id == Office.id)
        .filter(Office.state_fips == fips, Office.type == office_type, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE)
        .distinct()
        .all()
    )
    out: dict[str, tuple[int, set[str]]] = {}
    for office_id, district, seats in rows:
        if not district:
            continue
        names = {fold(n) for (n,) in db.query(Candidate.name).join(Race, Candidate.race_id == Race.id)
                 .filter(Race.office_id == office_id, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE, Candidate.incumbent.is_(True))}
        key = norm_district_id(re.sub(r"^0+(?=[A-Za-z])", "", district))      # Alaska's lettered districts are stored as '00A'
        previous = out.get(key, (0, set()))
        out[key] = (previous[0] + (seats or 1), previous[1] | names)
    return out


def seats_up_by_party(seated: list[tuple[str, str, str]], districts: dict[str, tuple[int, set[str]]], contested: frozenset[str] | set[str] = frozenset()) -> tuple[dict[str, int], int] | None:
    """({party family: seats up held by it}, seats up with no sitting member) or None when a district's seat up cannot be told from its other member."""
    held = {"democratic": 0, "republican": 0, "other": 0}
    vacancies = 0
    for district, (up, incumbents) in districts.items():
        members = [(fam, name) for d, fam, name in seated if d == district]
        if len(members) <= up:
            for fam, _ in members:
                held[fam] += 1
            vacancies += up - len(members)
            continue
        families = {fam for fam, _ in members}
        if len(families) == 1:                                         # both members are of one party: whichever seat is up, that party holds it
            held[next(iter(families))] += up
            continue
        running = [fam for fam, name in members if fold(name) in incumbents or fold(name) in contested]
        if len(running) != up:
            return None
        for fam in running:
            held[fam] += 1
    return held, vacancies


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
                for _, fam, _name in seated:
                    before[fam] += 1
                if up == total and vacant >= 3:
                    sourced = wikipedia_before(fips, key, total)
                    if sourced:
                        before = {**sourced, "other": total - sum(sourced.values())}
                        vacant = before["other"]
                if up == total:
                    held_up = dict(before)
                else:
                    districts = up_districts(db, fips, key)
                    counted = seats_up_by_party(seated, districts, wikipedia_up_holders(fips, key))
                    if counted is None or not districts:
                        skipped[tag] = f"seats up cannot be told apart ({len(districts)} districts with contests for {up} seats up)"
                        continue
                    held_up, shortfall = counted
                    up = sum(held_up.values()) + shortfall
                    if not 0 <= up - c["seats_up"] <= 4 or shortfall > vacant:
                        skipped[tag] = f"up districts do not reconcile ({sum(held_up.values())} sitting members in {len(districts)} up districts for {c['seats_up']} seats up, {vacant} vacant)"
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


def build_control(people: Path, balance: dict) -> dict:
    """app/static/data/state_legislature_control.json: who controlled every legislative chamber going into the 2026 election, for the national map that colours each state by control
    of its legislature -- INCLUDING a chamber with no seat up this year (it keeps the control it had) and Nebraska's nonpartisan Legislature (`nonpartisan`: no party control).
    A chamber the seat bar already reconciled takes that baseline's `before` figures; any other is counted from the members Open States lists on election day, and left out unless that
    count fits the chamber."""
    manifest = json.loads((DATA / "legislative" / "manifest.json").read_text(encoding="utf-8"))
    members = load_members(people)
    out: dict[str, dict] = {}
    for state in manifest["states"]:
        for c in state["chambers"]:
            if c["key"] not in ("upper", "lower"):
                continue
            key, total = f"{state['fips']}_{c['key']}", c["seats_total"]
            if state["fips"] in NONPARTISAN:
                out[key] = {"totalSeats": total, "majoritySeats": total // 2 + 1, "nonpartisan": True}
                continue
            if key in balance:
                b = balance[key]
                counts = {"democratic": b["democratic"]["before"], "republican": b["republican"]["before"], "other": b["other"]["before"]}
            else:
                seated = members.get((state["abbr"].lower(), c["key"]), [])
                if not seated or len(seated) > total:
                    continue
                counts = {"democratic": 0, "republican": 0, "other": total - len(seated)}
                for _, fam, _name in seated:
                    counts[fam] += 1
            out[key] = {"totalSeats": total, "majoritySeats": total // 2 + 1, **counts}
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    result = build(Path(sys.argv[1]))
    atomic_write_json(DATA / "state_legislature_balance.json", result)
    control = build_control(Path(sys.argv[1]), result)
    atomic_write_json(DATA / "state_legislature_control.json", control)
    print(f"{len(control)} chambers' pre-election control written")
