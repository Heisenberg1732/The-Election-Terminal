"""Adds the county results of Tennessee's 3 November 2026 constitutional amendments from the Secretary of State's "Results by County" PDF.

Amendments 1 (bail) and 3 (victims' rights) had statewide totals only, so their county maps had nothing to shade. The Secretary of State's site refuses automated downloads, so the file is
saved by hand in a browser and passed with --file. Each amendment's counties must add up exactly to the file's own STATE TOTALS line, and each amendment is matched to the race whose stored
statewide Yes and No are those totals. A race that already has county results from another source (Amendment 2) is only compared with the file, never changed.

    python -m ingestion.load_tennessee_amendment_counties --file PATH            # check the file, write nothing
    python -m ingestion.load_tennessee_amendment_counties --file PATH --apply    # add the county rows (safe to re-run; run it on the server too)
"""
from __future__ import annotations

import argparse
import re
from datetime import date

import pdfplumber

from app.models.election import County, Office, OfficeType, Race, ResultSnapshot

PROVIDER = "tnsos:2026-11-03-county-report"
ELECTION_DATE = date(2026, 11, 3)
HEADING = re.compile(r"Constitutional Amendment # (\d+)")
ROW = re.compile(r"^(.*?) ([\d,]+) ([\d,]+)$")


def _slug(name: str) -> str:
    return re.sub("[^a-z]", "", name.lower())


def _number(text: str) -> int:
    return int(text.replace(",", ""))


def amendment_votes(pages: list[str], counties: set[str]) -> dict[int, tuple[dict[str, tuple[int, int]], tuple[int, int]]]:
    """amendment number -> ({county slug: (Yes, No)}, the file's own statewide (Yes, No)). `counties` are the county slugs to expect; any other line is a page header."""
    found: dict[int, dict[str, tuple[int, int]]] = {}
    totals: dict[int, tuple[int, int]] = {}
    for text in pages:
        heading = HEADING.search(text)
        if not heading:
            continue
        number = int(heading.group(1))
        if "1.Yes" not in text or "2.No" not in text:
            raise ValueError(f"amendment {number}: the columns are not 1 = Yes, 2 = No")
        for line in text.splitlines():
            row = ROW.match(line.strip())
            if not row:
                continue
            name, votes = row.group(1), (_number(row.group(2)), _number(row.group(3)))
            if name == "STATE TOTALS":
                totals[number] = votes
            elif _slug(name) in counties:
                if _slug(name) in found.setdefault(number, {}):
                    raise ValueError(f"amendment {number}: {name} is listed twice")
                found[number][_slug(name)] = votes
    if not found or set(found) != set(totals):
        raise ValueError(f"amendments with counties {sorted(found)}, with statewide totals {sorted(totals)}")
    for number, rows in found.items():
        summed = (sum(v[0] for v in rows.values()), sum(v[1] for v in rows.values()))
        if set(rows) != counties or summed != totals[number]:
            raise ValueError(f"amendment {number}: {len(rows)} of {len(counties)} counties adding to {summed}, the file's total is {totals[number]}")
    return {number: (rows, totals[number]) for number, rows in found.items()}


def _latest(rows) -> dict:
    """(county_fips, candidate_id) -> the newest of those rows."""
    newest: dict = {}
    for row in sorted(rows, key=lambda r: (r.timestamp, r.id)):
        newest[(row.county_fips, row.candidate_id)] = row
    return newest


def load(db, amendments, fips: dict[str, str], apply: bool) -> list[str]:
    races = (db.query(Race).join(Office)
             .filter(Office.state_fips == "47", Office.type == OfficeType.BALLOT_MEASURE, Race.election_date == ELECTION_DATE).all())
    report = []
    for number, (votes, total) in sorted(amendments.items()):
        matches = []
        for race in races:
            choices = {c.name: c.id for c in race.candidates}
            if set(choices) != {"Yes", "No"}:
                continue
            stored = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
            statewide = _latest(row for row in stored if row.county_fips is None)
            held = tuple(getattr(statewide.get((None, choices[name])), "votes", None) for name in ("Yes", "No"))
            if held == total:
                matches.append((race, choices, stored, statewide))
        if len(matches) != 1:
            raise ValueError(f"amendment {number}: {len(matches)} races have statewide totals of {total[0]:,} Yes and {total[1]:,} No")
        race, choices, stored, statewide = matches[0]
        existing = _latest(row for row in stored if row.county_fips is not None)

        if any(row.source_provider != PROVIDER for row in existing.values()):
            differing = []
            for county, pair in votes.items():
                held = tuple(getattr(existing.get((fips[county], choices[name])), "votes", None) for name in ("Yes", "No"))
                if held != pair:
                    differing.append(f"{county} {held} / file {pair}")
            report.append(f"amendment {number} (race {race.id}): already has county results; left alone. "
                          f"{len(differing)} of {len(votes)} counties differ from the file{': ' + '; '.join(sorted(differing)) if differing else ''}")
            continue

        added = changed = 0
        for county, (yes, no) in sorted(votes.items()):
            for name, count in (("Yes", yes), ("No", no)):
                key = (fips[county], choices[name])
                share = count / (yes + no) if yes + no else None
                row = existing.get(key)
                if row is None:
                    added += 1
                    if apply:
                        db.add(ResultSnapshot(race_id=race.id, county_fips=key[0], candidate_id=key[1], votes=count, vote_pct=share, pct_reporting=1.0, is_final=True,
                                              reporting_basis="precincts", source_provider=PROVIDER, timestamp=statewide[(None, key[1])].timestamp))
                elif row.votes != count:
                    changed += 1
                    if apply:
                        row.votes, row.vote_pct = count, share
        report.append(f"amendment {number} (race {race.id}): {len(votes)} counties; {'added' if apply else 'would add'} {added} rows, {'corrected' if apply else 'would correct'} {changed}")
    if apply:
        db.commit()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", required=True, help="a downloaded copy of the Secretary of State's Results by County PDF")
    parser.add_argument("--apply", action="store_true", help="write the county rows (otherwise only check)")
    args = parser.parse_args(argv)
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        fips = {_slug(c.name): c.fips for c in db.query(County).filter(County.state_fips == "47")}
        if len(fips) != 95:
            raise ValueError(f"expected Tennessee's 95 counties, found {len(fips)}")
        with pdfplumber.open(args.file) as pdf:
            amendments = amendment_votes([page.extract_text() or "" for page in pdf.pages], set(fips))
        print("\n".join(load(db, amendments, fips, args.apply)))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
