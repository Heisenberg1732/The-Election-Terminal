"""Builds the final loadable CSV for Alaska's own real per-State-House-
District historical results -- the two real electoral cycles margin_
scenario_service.py's model actually uses (2024 President, 2022 Senate +
Governor), both cast under Alaska's CURRENT (2021 Alaska Redistricting
Board) district lines -- see AlaskaHouseDistrictHistoricalResult's own
docstring for why no earlier cycle can be used here.

Sources (real, already fetched into this directory):
  - 22GENR_results_per_precinct.txt: AK Division of Elections' own real
    "Results per Precinct" export for the 2022 general election (UTF-16,
    tab-delimited, every contest in one file). U.S. Senator and Governor/
    Lt Governor sections give real Round-1 (first-choice) ranked-choice
    votes per precinct -- the only sub-state breakdown available for
    Senate (which went to further RCV rounds); Governor was decided
    outright in Round 1, so this real Round-1 count IS also its final one.
    https://elections.alaska.gov/results/22GENR/Results_per_Precinct_2022_11_30T14_17_52_To%20Excel.txt
  - 24GENR_ENRbyPrecinct.csv: AK Division of Elections' own real per-
    precinct results export for the 2024 general election (plain CSV).
    https://www.elections.alaska.gov/results/24GENR/ENRbyPrecinct.csv

Both sources key each precinct by AK's own real "DD-PPP" precinct code
(e.g. "01-600"), whose leading two digits are already the precinct's real
State House District -- see app/services/alaska_client.py's own
_district_number, the same real convention this app already relies on for
live 2026 results, reused here unchanged rather than re-derived.

Usage:
  python -m ingestion.ak_raw.build_district_historical
(run from the repo root; writes ../historical_county_results_ak_district.csv)
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent
OUT_PATH = HERE.parent / "historical_county_results_ak_district.csv"

SENATE_2022_URL = (
    "https://elections.alaska.gov/results/22GENR/"
    "Results_per_Precinct_2022_11_30T14_17_52_To%20Excel.txt"
)
PRESIDENT_2024_URL = "https://www.elections.alaska.gov/results/24GENR/ENRbyPrecinct.csv"

SECTIONS_2022 = {
    "SENATE": "U.S. Senator (Vote for 1)",
    "GOVERNOR": "Governor / Lieutenant Governor (Vote for 1)",
}


def district_number(pct_id: str) -> str | None:
    """Mirrors app/services/alaska_client.py's own _district_number for the
    ordinary "DD-PPP" precinct-code case (kept as a plain, dependency-free
    copy here since this script runs standalone against flat files, never
    against the live app/DB) -- extended for the 2022 source's own real
    "District N - Absentee" aggregation rows (see parse_2022_precinct.py's
    own identical second pattern), a real, substantial share of the total
    vote (absentee ballots reported per-district, not per-precinct) that
    the plain "DD-PPP" pattern alone would silently drop -- confirmed live:
    without this, every district's own total undercounted the real 2022
    Senate/Governor vote by roughly a quarter to a third. "HD99 Fed
    Overseas Absentee" genuinely isn't assignable to any one of the 40
    real districts and is correctly excluded (returns None) rather than
    guessed."""
    label = pct_id.strip()
    m = re.match(r"^(\d{2})(?:-|$)", label)
    if m:
        return m.group(1)
    m = re.match(r"^District\s+(\d+)", label, re.IGNORECASE)
    if m:
        return f"{int(m.group(1)):02d}"
    return None


def _party_bucket(code: str) -> str:
    code = code.strip().upper()
    if code == "REP":
        return "REP"
    if code == "DEM":
        return "DEM"
    return "OTHER"


def parse_2022_section(lines: list[str], header_text: str) -> dict[str, dict[str, int]]:
    """Real per-district {REP, DEM, OTHER} vote totals for one 2022 race
    section, aggregated from that section's own real per-precinct rows."""
    start = next((i for i, l in enumerate(lines) if l.strip() == header_text), None)
    if start is None:
        raise RuntimeError(f"2022 source: section {header_text!r} not found")
    col_line = lines[start + 1].rstrip("\n")
    cols = col_line.split("\t")
    candidate_cols = cols[1:]
    parties = []
    for c in candidate_cols:
        c = c.strip().strip('"')
        if c.lower() == "write-in":
            parties.append("OTHER")
            continue
        m = re.search(r"-\s*([A-Z]+)\s*$", c)
        parties.append(_party_bucket(m.group(1)) if m else "OTHER")

    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"REP": 0, "DEM": 0, "OTHER": 0})
    i = start + 2
    while i < len(lines):
        row = lines[i].rstrip("\n")
        if row.strip() == "" or row.strip("\t") == "":
            break
        parts = row.split("\t")
        label = parts[0]
        if label.strip() == "Total":
            i += 1
            continue
        vals_raw = parts[1 : 1 + len(parties)]
        try:
            vals = [int(v) if v.strip() != "" else 0 for v in vals_raw]
        except ValueError:
            i += 1
            continue
        dist = district_number(label)
        if dist is not None:
            for party, v in zip(parties, vals):
                totals[dist][party] += v
        i += 1
    return totals


def parse_2024_president(csv_path: Path) -> dict[str, dict[str, int]]:
    """Keyed off Precinct_name, not Pct_Id -- the 2024 export's own real
    per-district "District N - Absentee"/"District N - Early Voting"
    aggregation rows (same real gap as 2022's identically-named rows, a
    real, substantial share of the total vote) carry an inconsistent,
    sometimes blank Pct_Id ("39", "8-3", even "" for at least one district's
    Early Voting row) -- Precinct_name reliably starts with the real
    district number for every row, ordinary precincts included, confirmed
    live against this exact file."""
    totals: dict[str, dict[str, int]] = defaultdict(lambda: {"REP": 0, "DEM": 0, "OTHER": 0})
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if (row.get("Contest_title") or "").strip() != "U.S. President / Vice President":
                continue
            dist = district_number((row.get("Precinct_name") or "").strip())
            if dist is None:
                continue
            party = _party_bucket(row.get("Party_Code") or "")
            votes = int(row.get("total_votes") or 0)
            totals[dist][party] += votes
    return totals


def main() -> None:
    with io.open(HERE / "22GENR_results_per_precinct.txt", encoding="utf-16") as f:
        lines_2022 = f.readlines()

    out_rows = []
    for office_type, header in SECTIONS_2022.items():
        totals = parse_2022_section(lines_2022, header)
        for dist in sorted(totals, key=int):
            t = totals[dist]
            out_rows.append({
                "state_abbr": "AK",
                "district_number": f"{int(dist):02d}",
                "year": 2022,
                "office_type": office_type,
                "race_label": "",
                "rep_votes": t["REP"],
                "dem_votes": t["DEM"],
                "other_votes": t["OTHER"],
                "source_url": SENATE_2022_URL,
            })
        print(f"2022 {office_type}: {len(totals)} districts, "
              f"statewide REP={sum(t['REP'] for t in totals.values())} "
              f"DEM={sum(t['DEM'] for t in totals.values())} "
              f"OTHER={sum(t['OTHER'] for t in totals.values())}")

    totals_2024 = parse_2024_president(HERE / "24GENR_ENRbyPrecinct.csv")
    for dist in sorted(totals_2024, key=int):
        t = totals_2024[dist]
        out_rows.append({
            "state_abbr": "AK",
            "district_number": f"{int(dist):02d}",
            "year": 2024,
            "office_type": "PRESIDENT",
            "race_label": "",
            "rep_votes": t["REP"],
            "dem_votes": t["DEM"],
            "other_votes": t["OTHER"],
            "source_url": PRESIDENT_2024_URL,
        })
    print(f"2024 PRESIDENT: {len(totals_2024)} districts, "
          f"statewide REP={sum(t['REP'] for t in totals_2024.values())} "
          f"DEM={sum(t['DEM'] for t in totals_2024.values())} "
          f"OTHER={sum(t['OTHER'] for t in totals_2024.values())}")

    with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "state_abbr", "district_number", "year", "office_type",
            "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
        ])
        writer.writeheader()
        writer.writerows(out_rows)
    print(f"\nWrote {len(out_rows)} rows to {OUT_PATH}")


if __name__ == "__main__":
    main()
