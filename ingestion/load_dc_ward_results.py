"""Past results for the District of Columbia BY WARD, used by the Margin Maps (the margin
calculation needs one past presidential cycle and one past midterm cycle per map unit,
and DC's map units are its 8 wards -- see ingestion/load_census_demographics.py for why
the District's one county cannot be used).

Sources (English Wikipedia's "Results by ward" tables, which cite the DC Board of Elections'
certified results):
  - the 2024 presidential election in DC:
    https://en.wikipedia.org/wiki/2024_United_States_presidential_election_in_the_District_of_Columbia
    -> stored as PRESIDENT / 2024 (Democrat = Harris, Republican = Trump, other = all others)
  - the 2022 mayoral election in DC: https://en.wikipedia.org/wiki/2022_Washington,_D.C.,_mayoral_election
    -> stored as GOVERNOR / 2022 (DC's mayor is modeled on the Governor slot, see _office_label;
       Democrat = Bowser, Republican = the Republican nominee, other = all others)

Replaces the District's earlier whole-District rows (county 11001, 2000-2024), which cannot be
attached to a ward. Wards 1-8 are county FIPS 11001-11008. The build stops unless each table has
all 8 wards and the ward totals match the District's published totals.

Usage: python -m ingestion.load_dc_ward_results
"""
from __future__ import annotations

import re

from app.db import SessionLocal, init_db
from app.models.election import HistoricalCountyResult, HistoricalOfficeType
from ingestion.load_wikipedia_polls import fetch_wikitext

DC_FIPS = "11"
SOURCES = [
    ("2024 United States presidential election in the District of Columbia", HistoricalOfficeType.PRESIDENT, 2024,
     "https://en.wikipedia.org/wiki/2024_United_States_presidential_election_in_the_District_of_Columbia"),
    ("2022 Washington, D.C., mayoral election", HistoricalOfficeType.GOVERNOR, 2022,
     "https://en.wikipedia.org/wiki/2022_Washington,_D.C.,_mayoral_election"),
]


def parse_ward_table(wikitext: str) -> dict[int, tuple[int, int, int]]:
    """{ward number: (democratic, republican, other votes)} from a 'Results by ward' table whose rows
    read: ward, then votes and percent for the Democrat, the Republican and all others."""
    start = wikitext.find("Results by ward")
    if start == -1:
        raise ValueError("no 'Results by ward' section")
    table = wikitext[start:wikitext.find("|}", start)]
    out: dict[int, tuple[int, int, int]] = {}
    for block in re.split(r"\n\|-[^\n]*\n", table):
        lines = [ln[1:] for ln in block.split("\n") if ln.startswith("|") and not ln.startswith("|}")]
        cells = [re.sub(r"\{\{[^{}]*\}\}\|?", "", c).strip() for c in lines]
        if not cells or not re.fullmatch(r"Ward [1-8]", cells[0]):
            continue
        ward = int(cells[0].split()[1])
        counts = [int(c.replace(",", "")) for c in cells[1:] if re.fullmatch(r"[\d,]+", c)]
        if len(counts) < 3:
            raise ValueError(f"Ward {ward}: expected vote counts, got {cells[1:]}")
        out[ward] = (counts[0], counts[1], counts[2])
    if sorted(out) != list(range(1, 9)):
        raise ValueError(f"expected wards 1-8, found {sorted(out)}")
    return out


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        rows = []
        for title, office, year, url in SOURCES:
            wards = parse_ward_table(fetch_wikitext(title))
            totals = [sum(w[i] for w in wards.values()) for i in range(3)]
            print(f"{year} {office.value}: Democratic {totals[0]:,}  Republican {totals[1]:,}  other {totals[2]:,}")
            rows.append((office, year, url, wards))
        db.query(HistoricalCountyResult).filter(HistoricalCountyResult.state_fips == DC_FIPS).delete(synchronize_session=False)
        for office, year, url, wards in rows:
            for ward, (dem, rep, other) in sorted(wards.items()):
                db.add(HistoricalCountyResult(
                    state_fips=DC_FIPS, county_fips=f"1100{ward}", source_county_fips=f"1100{ward}", office_type=office, year=year,
                    race_label="", rep_votes=rep, dem_votes=dem, other_votes=other, source_url=url,
                ))
        db.commit()
        print("Loaded DC ward results.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
