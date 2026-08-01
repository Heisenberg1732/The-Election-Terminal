"""Aggregate OpenElections AK general-election precinct-level CSVs
(2014, 2016, 2018, 2020) up to the state_legislative_district (house
district) level for U.S. Senate / Governor races.

Source: github.com/openelections/openelections-data-ak
"""
import csv
import re
from collections import defaultdict

EXCLUDE_CANDIDATES = {"Registered Voters", "Times Counted", "Ballots Cast"}


def district_for_row(row: dict) -> str | None:
    """2014/2016 files have a populated 'state_legislative_district' column.
    2018/2020 files don't -- derive the house district from the leading
    2-digit precinct-code prefix (e.g. "01-446 Aurora" -> "1"), same
    convention used by the state's own SOVC reports and the 2022 export.
    A few precincts (overseas/federal absentee) use "HD99" instead of a
    numeric prefix -- AK's own official reports use the same "District 99"
    catch-all for these, so we keep it as its own bucket rather than
    guessing a real district.
    """
    sld = (row.get("state_legislative_district") or "").strip()
    if sld:
        return sld
    precinct = (row.get("precinct") or "").strip()
    m = re.match(r"^(\d{2})-", precinct)
    if m:
        return str(int(m.group(1)))
    if precinct.upper().startswith("HD99"):
        return "99"
    dcol = (row.get("district") or "").strip()
    if dcol:
        return dcol
    return None

JOBS = [
    (2014, "SENATE", "2014_general_precinct.csv", "U.S. Senate",
     "https://raw.githubusercontent.com/openelections/openelections-data-ak/master/2014/20141104__ak__general__precinct.csv"),
    (2014, "GOVERNOR", "2014_general_precinct.csv", "Governor",
     "https://raw.githubusercontent.com/openelections/openelections-data-ak/master/2014/20141104__ak__general__precinct.csv"),
    (2016, "SENATE", "2016_general_precinct.csv", "U.S. Senate",
     "https://raw.githubusercontent.com/openelections/openelections-data-ak/master/2016/20161108__ak__general__precinct.csv"),
    (2018, "GOVERNOR", "2018_general_precinct.csv", "GOVERNOR/LT. GOVERNOR",
     "https://raw.githubusercontent.com/openelections/openelections-data-ak/master/2018/20181106__ak__general__precinct.csv"),
    (2020, "SENATE", "2020_general_precinct.csv", "U.S. Senate",
     "https://raw.githubusercontent.com/openelections/openelections-data-ak/master/2020/20201103__ak__general__precinct.csv"),
]

rows_out = []

for year, office_type, fn, office_label, url in JOBS:
    district_totals = defaultdict(lambda: {"rep": 0, "dem": 0, "other": 0})
    with open(fn, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        n_rows = 0
        for row in reader:
            if row["office"] != office_label:
                continue
            candidate = (row.get("candidate") or "").strip()
            if candidate in EXCLUDE_CANDIDATES:
                continue
            dist = district_for_row(row)
            if not dist:
                continue
            votes_raw = (row.get("votes") or "").strip()
            if votes_raw == "":
                continue
            votes = int(votes_raw)
            party = (row.get("party") or "").strip().upper()
            bucket = district_totals[dist]
            if party == "REP":
                bucket["rep"] += votes
            elif party == "DEM":
                bucket["dem"] += votes
            else:
                bucket["other"] += votes
            n_rows += 1
    print(f"{year} {office_type}: matched {n_rows} candidate-precinct rows across {len(district_totals)} districts")

    for dist in sorted(district_totals.keys(), key=lambda x: int(x)):
        t = district_totals[dist]
        is_99 = int(dist) == 99
        rows_out.append({
            "state_abbr": "AK",
            "county_fips": f"HD{int(dist):02d}",
            "county_name": (
                "Alaska District 99 (Federal/Overseas Absentee, unassigned to a house district)"
                if is_99 else f"Alaska State House District {int(dist)}"
            ),
            "year": str(year),
            "office_type": office_type,
            "race_label": "",
            "rep_votes": t["rep"],
            "dem_votes": t["dem"],
            "other_votes": t["other"],
            "source_url": url,
        })

with open("oe_parsed.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=[
        "state_abbr", "county_fips", "county_name", "year", "office_type",
        "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
    ])
    w.writeheader()
    w.writerows(rows_out)

print(f"\nWrote {len(rows_out)} rows to oe_parsed.csv")
