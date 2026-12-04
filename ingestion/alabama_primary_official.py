"""Alabama's two 19 May 2026 governor primaries from the Secretary of State's certified county figures. The Democratic race kept an election-night
statewide total (Doug Jones 64,034 of a certified 287,106), and both governor primaries and the Secretary of State primary listed some people twice
("Tommy Tuberville" / "Thomas Tubberville"). Duplicates are folded into the first row, a State Auditor candidate listed for Secretary of State is
marked off that race, and the certified figures are added as final rows. Safe to run again.

    python -m ingestion.alabama_primary_official            # compare only
    python -m ingestion.alabama_primary_official --apply
"""
from __future__ import annotations

import argparse
import io
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

import httpx
import openpyxl

from app.db import SessionLocal
from app.models.election import Candidate, County, ElectionType, Office, OfficeType, Race, ResultSnapshot
from app.services import race_calling_service
from ingestion import merge_duplicate_candidates as merging
from ingestion.illinois_primary_official import letters, match

BASE = "https://www.sos.alabama.gov/sites/default/files/"
DEMOCRATIC = BASE + "election-2026/2026%20Democratic%20Primary%20Election%20Results.xlsx"
REPUBLICAN = BASE + "05-29-2026/GOP%20Results.xlsx"
SOURCE = "Alabama Secretary of State"
COUNTIES = 67
# (office, party, kept name, listed again as)
DUPLICATES = [
    (OfficeType.GOVERNOR, "REP", "Tommy Tuberville", "Thomas Tubberville"),
    (OfficeType.GOVERNOR, "DEM", "Yolanda Rochelle Flowers", "Yolanda Flowers"),
    (OfficeType.GOVERNOR, "DEM", "Jamel Brown", "Jamel J. Brown"),
    (OfficeType.SECRETARY_OF_STATE, "REP", "Glenda Jackson", "Glenda S. Jackson"),
]
WRONG_RACE = [(OfficeType.SECRETARY_OF_STATE, "REP", "Andrew Sorrell")]  # ran for State Auditor


def download(url: str) -> openpyxl.Workbook:
    answer = httpx.get(url, timeout=90, follow_redirects=True, headers={"User-Agent": "election-data-check"})
    answer.raise_for_status()
    return openpyxl.load_workbook(io.BytesIO(answer.content), read_only=True, data_only=True)


def democratic_governor(book: openpyxl.Workbook) -> dict[str, Counter]:
    """{county name letters: Counter(candidate name)} from the one-sheet table with a column per county."""
    rows = book.worksheets[0].iter_rows(values_only=True)
    header = [str(cell or "").strip() for cell in next(rows)]
    counties: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        if row[0] != "Governor":
            continue
        for column, value in zip(header[4:], row[4:]):
            if column.upper() != "TOTAL" and isinstance(value, (int, float)):
                counties[letters(column)][str(row[3]).strip()] += int(value)
    return counties


def republican_governor(book: openpyxl.Workbook) -> dict[str, Counter]:
    """The same from the Republican workbook, which has a sheet per county that opens with the governor's race."""
    counties: dict[str, Counter] = {}
    for sheet in book.worksheets:
        if sheet.title.strip().lower() == "summary":
            continue
        votes: Counter = Counter()
        inside = False
        for row in sheet.iter_rows(values_only=True):
            name = str(row[0] or "").strip()
            if name.lower() in ("govenor", "governor"):
                inside = True
            elif inside:
                if not name or name == "Total":
                    break
                votes[name.replace('"Alabama" ', "")] += int(row[1] or 0)
        if votes:
            counties[letters(sheet.title)] = votes
    return counties


def find_race(db, office: OfficeType, party: str) -> Race:
    return (db.query(Race).join(Office).filter(Office.state_fips == "01", Office.type == office, Race.party == party,
                                               Race.election_type == ElectionType.PRIMARY, Race.election_date == date(2026, 5, 19)).one())


def fold_duplicates(db, apply: bool) -> None:
    for office, party, kept, again in DUPLICATES:
        race = find_race(db, office, party)
        by_name = {c.name: c.id for c in race.candidates}
        if kept not in by_name or again not in by_name:
            continue
        keep, other = by_name[kept], by_name[again]
        print(f"race {race.id}: {again!r} is {kept!r} listed twice: fold {other} into {keep}")
        if not apply:
            continue
        db.commit()
        con = sqlite3.connect(merging.DB, timeout=120, isolation_level=None)
        con.executemany("update candidates set party=? where id=?", [(party, keep), (party, other)])
        summary = merging.plan(con, keep, other)
        merging.REPORTS.mkdir(parents=True, exist_ok=True)
        (merging.REPORTS / f"merge_{keep}_{other}.json").write_text(json.dumps(summary, default=str), encoding="utf-8")
        merging.apply(con, keep, other, kept, None, summary)
        con.close()
        db.expire_all()
    for office, party, name in WRONG_RACE:
        race = find_race(db, office, party)
        for candidate in db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name, Candidate.withdrawn.isnot(True)):
            print(f"race {race.id}: {name} does not belong to this race; marked off it")
            if apply:
                candidate.withdrawn = True
                db.commit()


def main(apply: bool) -> None:
    official = {"DEM": democratic_governor(download(DEMOCRATIC)), "REP": republican_governor(download(REPUBLICAN))}
    db = SessionLocal()
    try:
        fold_duplicates(db, apply)
        known = {letters(c.name): c.fips for c in db.query(County).filter(County.state_fips == "01")}
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for party, counties in official.items():
            race = find_race(db, OfficeType.GOVERNOR, party)
            label = f"race {race.id} governor {party}"
            if len(counties) != COUNTIES or set(counties) - set(known):
                print(f"{label}: expected {COUNTIES} counties, read {len(counties)}; unknown {sorted(set(counties) - set(known))}; left alone")
                continue
            statewide: Counter = sum(counties.values(), Counter())
            total = sum(statewide.values())
            ids = match(race, set(statewide))
            if not ids or sum(v for n, v in statewide.items() if n not in ids) > 0.01 * total:
                print(f"{label}: candidates do not match the official list; left alone ({[c.name for c in race.candidates]} / {sorted(statewide)})")
                continue
            figures = {(None, cid): (statewide[name], statewide[name] / total) for name, cid in ids.items()}
            for county, votes in counties.items():
                county_total = sum(votes.values())
                for name, cid in ids.items():
                    if county_total:
                        figures[(known[county], cid)] = (votes[name], votes[name] / county_total)
            latest = race_calling_service.latest_snapshot_map(db, race.id)
            differing = [key for key, value in figures.items() if key not in latest or latest[key].votes != value[0]]
            if not differing:
                continue
            before = sum(row.votes or 0 for (county, _c), row in latest.items() if county is None)
            print(f"{label}: statewide {before:,} -> {total:,}; {len(differing)} figures differ")
            if not apply:
                continue
            for (county, cid), (votes, share) in figures.items():
                prior = latest.get((county, cid))
                db.add(ResultSnapshot(race_id=race.id, county_fips=county, candidate_id=cid, votes=votes, vote_pct=share, pct_reporting=1.0,
                                      timestamp=now, is_final=True, source_provider=SOURCE,
                                      winner=None if prior is None else prior.winner, advanced=None if prior is None else prior.advanced))
            db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
