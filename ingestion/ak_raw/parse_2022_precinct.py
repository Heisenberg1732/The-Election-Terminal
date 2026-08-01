"""Parse the AK Division of Elections 2022 general election
"Results per Precinct" export (UTF-16, tab-delimited, all contests in one
file) and aggregate U.S. Senator and Governor/Lt Governor first-choice
(Round 1) votes up to the state house district level.

Source: https://elections.alaska.gov/results/22GENR/Results_per_Precinct_2022_11_30T14_17_52_To%20Excel.txt
(linked from https://www.elections.alaska.gov/election-results/e/?id=22genr
 -- "Summary" panel, "Results Per Precinct (txt)")

2022 Alaska used top-4 nonpartisan primaries + ranked-choice general
voting. This file reports Round-1 (first-choice) votes per candidate per
precinct -- the only sub-state-level breakdown available for president...
er, for these two races. (The RCV-tabulation PDFs for the Senate race
give only statewide round-by-round totals, no district/precinct detail.)
Governor was decided outright in Round 1 (Dunleavy > 50%), so RCV
reallocation never happened for that race; Senate went to further rounds
(Murkowski beat Tshibaka) but this file only has Round 1, which is real,
sourced data -- just not the final-round tally. Documented, not silently
dropped.
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict

SRC = "22GENR_results_per_precinct.txt"
SOURCE_URL = (
    "https://elections.alaska.gov/results/22GENR/"
    "Results_per_Precinct_2022_11_30T14_17_52_To%20Excel.txt"
)

SECTIONS = {
    "SENATE": "U.S. Senator (Vote for 1)",
    "GOVERNOR": "Governor / Lieutenant Governor (Vote for 1)",
}


def district_for_label(label: str) -> str | None:
    label = label.strip()
    m = re.match(r"^(\d{2})-", label)
    if m:
        return str(int(m.group(1)))
    m = re.match(r"^District\s+(\d+)", label, re.IGNORECASE)
    if m:
        return m.group(1)
    if label.startswith("HD99"):
        return "99"
    return None


def parse_section(lines: list[str], header_text: str):
    start = next((i for i, l in enumerate(lines) if l.strip() == header_text), None)
    if start is None:
        return None, None
    col_line = lines[start + 1].rstrip("\n")
    cols = col_line.split("\t")
    # cols[0] == "Precinct", last col == "Write-in", middle = candidates
    candidate_cols = cols[1:]
    parties = []
    for c in candidate_cols:
        c = c.strip().strip('"')
        if c.lower() == "write-in":
            parties.append("WRITEIN")
            continue
        m = re.search(r"-\s*([A-Z]+)\s*$", c)
        parties.append(m.group(1) if m else "OTHER")

    district_totals: dict[str, list[int]] = defaultdict(lambda: [0] * len(parties))
    unmatched_labels = []
    reported_total = None

    i = start + 2
    while i < len(lines):
        row = lines[i].rstrip("\n")
        if row.strip() == "" or (row.strip("\t") == ""):
            break
        parts = row.split("\t")
        label = parts[0]
        vals_raw = parts[1 : 1 + len(parties)]
        try:
            vals = [int(v) if v.strip() != "" else 0 for v in vals_raw]
        except ValueError:
            i += 1
            continue

        if label.strip() == "Total":
            reported_total = vals
            i += 1
            continue

        dist = district_for_label(label)
        if dist is None:
            unmatched_labels.append(label)
            i += 1
            continue

        totals = district_totals[dist]
        for j, v in enumerate(vals):
            totals[j] += v
        i += 1

    return {
        "parties": parties,
        "district_totals": dict(district_totals),
        "unmatched_labels": unmatched_labels,
        "reported_total": reported_total,
    }, cols


def main():
    with io.open(SRC, encoding="utf-16") as f:
        lines = f.readlines()

    rows_out = []
    for office_type, header in SECTIONS.items():
        result, cols = parse_section(lines, header)
        if result is None:
            print(f"{office_type}: section header not found!")
            continue

        parties = result["parties"]
        print(f"\n=== {office_type} === candidates/parties: {list(zip(cols[1:], parties))}")
        if result["unmatched_labels"]:
            print(f"  unmatched labels ({len(result['unmatched_labels'])}): {result['unmatched_labels'][:10]}")

        # QA: sum of our per-district totals should equal the file's own
        # reported statewide Total row.
        summed = [0] * len(parties)
        for totals in result["district_totals"].values():
            for j, v in enumerate(totals):
                summed[j] += v
        print(f"  our summed totals:      {summed}")
        print(f"  file-reported Total row: {result['reported_total']}")

        for dist in sorted(result["district_totals"].keys(), key=lambda x: int(x)):
            totals = result["district_totals"][dist]
            rep = dem = other = 0
            for party, v in zip(parties, totals):
                if party == "REP":
                    rep += v
                elif party == "DEM":
                    dem += v
                else:
                    other += v
            rows_out.append({
                "state_abbr": "AK",
                "county_fips": f"HD{int(dist):02d}",
                "county_name": (
                    f"Alaska State House District {int(dist)}"
                    if dist != "99"
                    else "Alaska District 99 (Federal/Overseas Absentee, unassigned to a house district)"
                ),
                "year": "2022",
                "office_type": office_type,
                "race_label": "",
                "rep_votes": rep,
                "dem_votes": dem,
                "other_votes": other,
                "source_url": SOURCE_URL,
            })

    with open("2022_parsed.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "state_abbr", "county_fips", "county_name", "year", "office_type",
            "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
        ])
        w.writeheader()
        w.writerows(rows_out)
    print(f"\nWrote {len(rows_out)} rows to 2022_parsed.csv")


if __name__ == "__main__":
    main()
