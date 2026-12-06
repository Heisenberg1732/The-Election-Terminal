"""Loads the districts of a state legislative chamber whose Wikipedia article has no per-district election boxes, only a summary table of who won each seat on the ballot.

Hawaii's and Oklahoma's Senates are the two such chambers (2026): their pages carry a "By district" / results table listing every seat that was up -- including the seats nobody
contested, which load_state_legislative_races.py (election boxes only) never saw. Without those seats the chamber's seat bar could not count the whole chamber.

What is written, per district of that table that the database has no November 2026 general-election race for: the office (if new) and a GENERAL race, CALLED on the source's own result
(CallBasis.PROVIDER_FINAL), whose candidates are the winner and any opponent the table names. NO vote counts are written -- the table has none -- so those districts show a winner with
no vote tally, never an invented one. Districts that already have a race are left exactly as they are.

Usage: python -m ingestion.load_summary_table_chambers [--dry-run]      (re-run on the server after a publish: it changes the database)
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

from app.db import SessionLocal
from app.models.election import CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus
from app.services.wikipedia_legislative import _party_code, norm_district_id

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "ingestion" / "wikipedia_cache"
GEO = ROOT / "app" / "static" / "data" / "legislative"
GENERAL_DATE = date(2026, 11, 3)
CHAMBERS = {"15_upper": "Hawaii", "40_upper": "Oklahoma"}


def _name(cell: str) -> str:
    m = re.search(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]", cell)
    return re.sub(r"'''|''|†|‡|†|‡|�", "", (m.group(1) if m else cell)).strip()


def _rows(text: str, start: str) -> list[list[str]]:
    seg = text[text.index(start):]
    seg = seg[:seg.index("\n|}")]
    return [[c.strip() for c in re.split(r"\n\|", "\n" + row.strip()) if c.strip()] for row in seg.split("\n|-")[1:]]


def _short_party(text: str) -> str:
    low = text.strip().lower()
    return "DEM" if low.startswith("dem") else "REP" if low.startswith("rep") else (_party_code(text) or "OTHER")


def hawaii(text: str) -> dict[str, list[tuple[str, str, bool]]]:
    """district number -> [(name, party code, won)] from the 'By district' table: the elected senator is the winner."""
    out: dict[str, list[tuple[str, str, bool]]] = {}
    for cells in _rows(text, "===By district==="):
        if len(cells) < 7 or not re.fullmatch(r"\d+(st|nd|rd|th)", cells[0]):
            continue
        number = re.sub(r"\D", "", cells[0])
        out[number] = [(_name(cells[4]), _short_party(cells[6]), True)]
    return out


def oklahoma(text: str) -> dict[str, list[tuple[str, str, bool]]]:
    """district number -> [(name, party code, won)] from the results table: candidates are the Plainlist entries, the winner carries {{aye}}; primary losers are not on the ballot."""
    out: dict[str, list[tuple[str, str, bool]]] = {}
    after = text[text.index("==Summary of elections=="):]
    for cells in _rows(after, "! colspan=4 | Incumbent"):
        if len(cells) < 6 or not re.fullmatch(r"\d+", cells[0]):
            continue
        listed = cells[-1]
        ballot = []
        for line in listed.split("\n"):
            if re.search(r"Eliminated in primary", line):
                break
            m = re.match(r"\*\s*\{\{Party stripe\|([^}]*)\}\}(.*)", line.strip())
            if m:
                ballot.append((_name(m.group(2)), _party_code(m.group(1)) or "OTHER", "{{aye}}" in m.group(2)))
        winners = [b for b in ballot if b[2]]
        if winners:
            out[cells[0]] = winners[:1]          # these seats had no general-election contest (a primary loser's name stays out of the ballot)
    return out


PARSERS = {"15_upper": hawaii, "40_upper": oklahoma}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        for key, state in CHAMBERS.items():
            fips = key.split("_")[0]
            ids = {norm_district_id(f["id"]): f["id"] for f in json.loads((GEO / f"{key}.geojson").read_text(encoding="utf-8"))["features"]}
            have = {norm_district_id(d) for (d,) in db.query(Office.district).join(Race, Race.office_id == Office.id)
                    .filter(Office.state_fips == fips, Office.type == OfficeType.STATE_LEG_UPPER, Race.election_type == ElectionType.GENERAL, Race.election_date == GENERAL_DATE)}
            table = PARSERS[key]((CACHE / f"{key}.txt").read_text(encoding="utf-8"))
            added = 0
            for number, ballot in sorted(table.items(), key=lambda kv: int(kv[0])):
                district = ids.get(norm_district_id(number))
                if district is None or norm_district_id(number) in have:
                    continue
                if not any(won for _, _, won in ballot):
                    continue
                added += 1
                print(f"{state} SD {number}: " + ", ".join(f"{n} ({p}){' *' if w else ''}" for n, p, w in ballot))
                if args.dry_run:
                    continue
                office = db.query(Office).filter(Office.state_fips == fips, Office.type == OfficeType.STATE_LEG_UPPER, Office.district == district).first()
                if office is None:
                    office = Office(state_fips=fips, type=OfficeType.STATE_LEG_UPPER, district=district)
                    db.add(office)
                    db.flush()
                race = Race(office_id=office.id, election_type=ElectionType.GENERAL, party=None, election_date=GENERAL_DATE, is_runoff=False, is_special=False,
                            status=RaceStatus.CALLED, call_basis=CallBasis.PROVIDER_FINAL, called_at=now)
                db.add(race)
                db.flush()
                for name, party, won in ballot:
                    db.add(Candidate(race_id=race.id, name=name, party=party, incumbent=False, withdrawn=False))
            print(f"{state}: {added} district(s) added")
        if not args.dry_run:
            db.commit()


if __name__ == "__main__":
    main()
