"""Give each 2026 ballot measure its own, correct title.

Alabama, Louisiana, Kansas and North Dakota use the same ballot number twice in 2026 (a spring or summer vote, then November), and both votes had ended up on one Office row, so one of
them showed the other's title. This moves the earlier vote to an Office of its own and gives both their own wording, taken from ingestion/ballot_measures.csv. Louisiana's November numbers
follow the vote totals the state reported for each number. Utah's Amendments A and B had each other's wording. A few measures had only a number for a title; they get a short descriptive one.

Safe to run again. It changes the database, so run it on the server too:  python -m ingestion.fix_ballot_measure_offices [--apply]
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Office, OfficeType, Race, State

CSV_PATH = Path(__file__).resolve().parent / "ballot_measures.csv"

# (state, ballot number, date of the earlier vote, CSV row holding the NOVEMBER measure's wording)
SPLITS = [
    ("AL", "Amendment 1", date(2026, 5, 19), "Amendment (number not yet assigned)"),
    ("AL", "Amendment 2", date(2026, 5, 19), "Amendment (number not yet assigned) (B)"),
    ("LA", "Amendment 1", date(2026, 5, 16), "Constitutional Amendment (SB180)"),
    ("LA", "Amendment 2", date(2026, 5, 16), "Constitutional Amendment (HB521)"),
    ("LA", "Amendment 3", date(2026, 5, 16), "Constitutional Amendment (HB51)"),
    ("LA", "Amendment 4", date(2026, 5, 16), "Constitutional Amendment (HB225)"),
    ("LA", "Amendment 5", date(2026, 5, 16), "Constitutional Amendment (HB27)"),
    ("KS", "Constitutional Amendment", date(2026, 8, 4), "Constitutional Amendment (HCR 5004)"),
    ("ND", "Constitutional Measure 1", date(2026, 6, 9), "Measure 2"),
]

# ballot number -> the CSV row whose wording belongs to it
SWAPPED = [("UT", "Constitutional Amendment A", "Constitutional Amendment B"),
           ("UT", "Constitutional Amendment B", "Constitutional Amendment A")]

TITLES = {
    ("MI", "Michigan Proposal 2"): "Ban Campaign Contributions by Utilities and Government Contractors",
    ("MT", "Initiative 132"): "Require Nonpartisan Judicial Elections",
    ("MT", "Initiative 133"): "Add Initiative and Referendum Power to the Declaration of Rights",
    ("MT", "Initiative 194"): "Bar Political Spending by Corporations and Other Artificial Persons",
    ("NE", "Measure 440"): "Allow Laws Authorizing Sports Betting (Constitutional Amendment)",
    ("NE", "Measure 441"): "Authorize and Regulate Online Sports Betting",
    ("NE", "Measure 442"): "Sex Requirement for School and College Sports",
    ("CO", "Amendment 82"): "Right to Buy and Sell Natural Gas for Cooking and Heating",
    ("CO", "Amendment 83"): "Right to Hunt and Fish",
    ("CO", "Amendment 84"): "Require an Identification Number on Mail Ballots",
    ("CO", "Amendment 85"): "Require Ballot Questions in Plain Language",
    ("CO", "Amendment 86"): "Approval Requirements for Mid-Decade Congressional Redistricting",
    ("CO", "Amendment 87"): "Replace the Flat Income Tax With a Graduated Tax",
    ("CO", "Proposition 136"): "Cap Income Tax Rates at 4.4%",
    ("CO", "Proposition 137"): "Keep Sporting Goods Sales Tax Revenue for Conservation and Wildfire Prevention",
}


def csv_rows() -> dict[tuple[str, str], dict]:
    with open(CSV_PATH, encoding="utf-8") as f:
        return {(r["state_abbr"].strip(), r["ballot_id"].strip()): r for r in csv.DictReader(f)}


def word(office: Office, row: dict) -> bool:
    """Put one CSV row's wording on an office; True when anything changed."""
    new = (row["title"], row.get("description") or None, (row.get("official_text") or "").strip().lower() in ("true", "1", "yes"))
    if (office.title, office.description, bool(office.official_text)) == new:
        return False
    office.title, office.description, office.official_text = new
    return True


def offices_for(db, state: str, ballot_id: str) -> list[Office]:
    return (db.query(Office).join(State, State.fips == Office.state_fips)
            .filter(State.abbr == state, Office.type == OfficeType.BALLOT_MEASURE, Office.district == ballot_id)
            .order_by(Office.id).all())


def run(db) -> list[str]:
    rows, done = csv_rows(), []
    for state, ballot_id, early_day, november_row in SPLITS:
        offices = offices_for(db, state, ballot_id)
        if not offices:
            continue
        races = db.query(Race).filter(Race.office_id.in_([o.id for o in offices])).all()
        early = [r for r in races if r.election_date == early_day]
        later = [r for r in races if r.election_date == date(2026, 11, 3)]
        if not early or not later:
            continue
        november = next(o for o in offices if o.id == later[0].office_id)
        if early[0].office_id == november.id:
            separate = Office(state_fips=november.state_fips, type=OfficeType.BALLOT_MEASURE, district=ballot_id)
            db.add(separate)
            db.flush()
            for race in early:
                race.office_id = separate.id
            done.append(f"{state} {ballot_id}: the {early_day} vote now has its own entry")
        else:
            separate = next(o for o in offices if o.id == early[0].office_id)
        if word(separate, rows[(state, ballot_id)]):
            done.append(f"{state} {ballot_id} ({early_day}): {separate.title}")
        if word(november, rows[(state, november_row)]):
            done.append(f"{state} {ballot_id} (November): {november.title}")
    for state, ballot_id, source in SWAPPED:
        for office in offices_for(db, state, ballot_id):
            if word(office, rows[(state, source)]):
                done.append(f"{state} {ballot_id}: {office.title}")
    for (state, ballot_id), title in TITLES.items():
        for office in offices_for(db, state, ballot_id):
            if office.title != title:
                office.title = title
                done.append(f"{state} {ballot_id}: {title}")
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write the changes (otherwise only list them)")
    args = parser.parse_args()
    init_db()
    db = SessionLocal()
    try:
        done = run(db)
        for line in done:
            print(line)
        if args.apply:
            db.commit()
            print(f"{len(done)} change(s) written")
        else:
            db.rollback()
            print(f"{len(done)} change(s); nothing written (use --apply)")
    finally:
        db.close()


if __name__ == "__main__":
    main()
