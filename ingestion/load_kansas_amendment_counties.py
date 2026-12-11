"""Adds the county results of Kansas's 4 August 2026 constitutional amendment (electing Supreme Court justices) from the Secretary of State's precinct-level file.

Only the certified statewide totals had been stored, so the county map had nothing to shade. The file's "Amendment" sheet lists 101 counties precinct by precinct; Johnson, Sedgwick,
Shawnee and Wyandotte have a sheet each, and their figure is that sheet's own COUNTY TOTALS row (Shawnee leaves some precinct cells blank, so its precincts do not add up to it).
The state's two files disagree by a few votes: the counties add up to 243,914 Yes and 387,957 No, the certified statewide totals are 243,915 and 387,951. County figures are stored
exactly as published and the statewide rows are not touched.

    python -m ingestion.load_kansas_amendment_counties                    # check the file, write nothing
    python -m ingestion.load_kansas_amendment_counties --apply            # add the county rows (safe to re-run; run it on the server too)
    python -m ingestion.load_kansas_amendment_counties --file PATH        # use a copy of the spreadsheet instead of downloading it
"""
from __future__ import annotations

import argparse
import io
import re
from datetime import date

import httpx
import openpyxl

from app.models.election import County, Office, OfficeType, Race, ResultSnapshot

URL = "https://sos.ks.gov/elections/26elec/2026-Primary-Election-Constitutional-Amendment-Precinct-Level-Results.xlsx"
PROVIDER = "kssos:2026-08-04-precinct-file"
OWN_SHEETS = ("Johnson", "Sedgwick", "Shawnee", "Wyandotte")
ELECTION_DATE = date(2026, 8, 4)


def _slug(name: str) -> str:
    return re.sub("[^a-z]", "", name.lower())


def county_votes(workbook) -> dict[str, tuple[int, int]]:
    """county name -> (Yes, No). Raises on anything the file is not expected to contain."""
    long: dict[str, list[int]] = {}
    rows = workbook["Amendment"].iter_rows(values_only=True)
    if tuple(next(rows))[:6] != ("County", "Precinct", "Race", "Candidate", "Party", "Votes"):
        raise ValueError("the Amendment sheet's columns have changed")
    for county, _precinct, race, choice, _party, votes, *_ in rows:
        side = re.fullmatch(r'Amendment, Constitutional - "(YES|NO)"', str(choice).strip())
        if not county or race != "Constitutional Amendment" or not side or not isinstance(votes, int):
            raise ValueError(f"unexpected row: {county!r} {race!r} {choice!r} {votes!r}")
        long.setdefault(county.strip(), [0, 0])[0 if side.group(1) == "YES" else 1] += votes
    found = {county: (yes, no) for county, (yes, no) in long.items()}
    for name in OWN_SHEETS:
        if name in found:
            raise ValueError(f"{name} is in two sheets")
        sheet = list(workbook[name].iter_rows(values_only=True))
        if not any(tuple(row[1:3]) == ("Yes", "No") for row in sheet[:4]):
            raise ValueError(f"the {name} sheet's columns are not Yes, No")
        totals = [row for row in sheet if str(row[0]).strip().upper() == "COUNTY TOTALS"]
        if len(totals) != 1 or not all(isinstance(v, int) for v in totals[0][1:3]):
            raise ValueError(f"{name} has no single COUNTY TOTALS row")
        found[name] = (totals[0][1], totals[0][2])
    if len(found) != 105:
        raise ValueError(f"expected Kansas's 105 counties, found {len(found)}")
    return found


def load(db, votes: dict[str, tuple[int, int]], apply: bool) -> str:
    races = (db.query(Race).join(Office)
             .filter(Office.state_fips == "20", Office.type == OfficeType.BALLOT_MEASURE, Race.election_date == ELECTION_DATE).all())
    if len(races) != 1:
        raise ValueError(f"expected one Kansas ballot measure on {ELECTION_DATE}, found {len(races)}")
    race = races[0]
    choices = {c.name: c.id for c in race.candidates}
    if set(choices) != {"Yes", "No"}:
        raise ValueError(f"race {race.id}: choices are {sorted(choices)}")
    fips = {_slug(c.name): c.fips for c in db.query(County).filter(County.state_fips == "20")}
    unknown = sorted(name for name in votes if _slug(name) not in fips)
    if unknown or len({_slug(name) for name in votes}) != len(votes):
        raise ValueError(f"counties that do not match this app's Kansas counties: {unknown}")

    stored = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all()
    statewide = {row.candidate_id: row for row in stored if row.county_fips is None}
    if set(statewide) != set(choices.values()):
        raise ValueError(f"race {race.id}: the certified statewide rows are missing")
    for index, name in enumerate(("Yes", "No")):
        summed, certified = sum(v[index] for v in votes.values()), statewide[choices[name]].votes
        if abs(summed - certified) > 0.0001 * certified:
            raise ValueError(f"{name}: counties add to {summed:,}, the certified total is {certified:,}")

    existing = {(row.county_fips, row.candidate_id): row for row in stored if row.county_fips is not None}
    added = changed = 0
    for county, (yes, no) in sorted(votes.items()):
        for name, count in (("Yes", yes), ("No", no)):
            key = (fips[_slug(county)], choices[name])
            share = count / (yes + no) if yes + no else None
            row = existing.get(key)
            if row is None:
                added += 1
                if apply:
                    db.add(ResultSnapshot(race_id=race.id, county_fips=key[0], candidate_id=key[1], votes=count, vote_pct=share, pct_reporting=1.0, is_final=True,
                                          reporting_basis="precincts", source_provider=PROVIDER, timestamp=statewide[key[1]].timestamp))
            elif row.votes != count:
                changed += 1
                if apply:
                    row.votes, row.vote_pct, row.source_provider = count, share, PROVIDER
    if apply:
        db.commit()
    return f"race {race.id}: {len(votes)} counties; {'added' if apply else 'would add'} {added} rows, {'corrected' if apply else 'would correct'} {changed}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the county rows (otherwise only check)")
    parser.add_argument("--file", help="a downloaded copy of the Secretary of State spreadsheet")
    args = parser.parse_args(argv)
    if args.file:
        source = args.file
    else:
        response = httpx.get(URL, timeout=60, follow_redirects=True)
        response.raise_for_status()
        source = io.BytesIO(response.content)
    votes = county_votes(openpyxl.load_workbook(source, read_only=True, data_only=True))
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        print(load(db, votes, args.apply))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
