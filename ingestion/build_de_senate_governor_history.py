"""
Build a real, sourced CSV of Delaware county-level U.S. Senate and Governor
election results for every such race since 2000.

Delaware has only 3 counties: New Castle (10001), Kent (10003), Sussex (10005).

Races covered (determined from actual DE election history):
  U.S. Senate: 2000, 2002, 2006, 2008, 2010 (special, Biden vacancy -
    Coons vs. O'Donnell, held concurrently with the 2010 general), 2012,
    2014, 2018, 2020, 2024
  Governor:    2000, 2004, 2008, 2012, 2016, 2020, 2024

Sources:
  - 2000-2020: OpenElections (github.com/openelections/openelections-data-de)
    raw precinct/county CSV files, downloaded directly and aggregated to
    county level in this script. Confirmed by direct inspection that every
    one of these years/offices is present in the repo with all 3 counties.
  - 2024: NOT in the OpenElections DE repo (which stops at 2020). Pulled
    from the Delaware Department of Elections' official 2024 General
    Election results page, which embeds a hidden "By County" results table
    (New Castle / Kent / Sussex / State columns) per contest directly in
    the page HTML (toggled by JS, not a separate file). Extracted with
    BeautifulSoup from the saved page.
      https://elections.delaware.gov/reports/GE2024.html

No vote totals are hand-transcribed from memory or estimated -- everything
is parsed/summed from a downloaded or saved source document.

Output columns:
  state_abbr, county_fips, county_name, year, office_type, race_label,
  rep_votes, dem_votes, other_votes, source_url
"""
import csv
import sys
import requests

OUT_PATH = r"C:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_de_senate_governor.csv"

RAW_BASE = "https://raw.githubusercontent.com/openelections/openelections-data-de/master"

# Delaware's 3 counties -- standard Census FIPS.
FIPS = {
    "NEW CASTLE": ("10001", "New Castle"),
    "KENT": ("10003", "Kent"),
    "SUSSEX": ("10005", "Sussex"),
}

REP_LABELS = {"republican", "rep", "republican party"}
DEM_LABELS = {"democratic", "dem", "democratic party"}

def classify_party(party):
    p = (party or "").strip().lower()
    if p in REP_LABELS:
        return "rep"
    if p in DEM_LABELS:
        return "dem"
    return "other"

def normalize_county(raw):
    c = raw.strip().upper()
    if c.endswith(" COUNTY"):
        c = c[: -len(" COUNTY")]
    return c

def fetch_csv_rows(url):
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    text = r.content.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(text.splitlines())
    return list(reader)

SENATE_LABELS = {"U.S. Senate"}
GOVERNOR_LABELS = {"Governor"}

# ---------------------------------------------------------------------------
# OpenElections jobs: one per (year, office_type). All confirmed present via
# direct inspection of the raw CSVs (office column values, county coverage).
# ---------------------------------------------------------------------------
JOBS = [
    (2000, "SENATE",   "2000/20001107__de__general__precinct.csv", SENATE_LABELS),
    (2000, "GOVERNOR", "2000/20001107__de__general__precinct.csv", GOVERNOR_LABELS),
    (2002, "SENATE",   "2002/20021105__de__general__precinct.csv", SENATE_LABELS),
    (2004, "GOVERNOR", "2004/20041102__de__general__precinct.csv", GOVERNOR_LABELS),
    (2006, "SENATE",   "2006/20061107__de__general__precinct.csv", SENATE_LABELS),
    (2008, "SENATE",   "2008/20081104__de__general__precinct.csv", SENATE_LABELS),
    (2008, "GOVERNOR", "2008/20081104__de__general__precinct.csv", GOVERNOR_LABELS),
    (2010, "SENATE",   "2010/20101102__de__general__precinct.csv", SENATE_LABELS),
    (2012, "SENATE",   "2012/20121106__de__general__precinct.csv", SENATE_LABELS),
    (2012, "GOVERNOR", "2012/20121106__de__general__precinct.csv", GOVERNOR_LABELS),
    (2014, "SENATE",   "2014/20141104__de__general__precinct.csv", SENATE_LABELS),
    (2016, "GOVERNOR", "2016/20161108__de__general__precinct.csv", GOVERNOR_LABELS),
    (2018, "SENATE",   "2018/20181106__de__general__precinct.csv", SENATE_LABELS),
    (2020, "SENATE",   "2020/20201103__de__general__county.csv",   SENATE_LABELS),
    (2020, "GOVERNOR", "2020/20201103__de__general__county.csv",   GOVERNOR_LABELS),
]

def process_job(year, office_type, relpath, office_labels, cache):
    url = f"{RAW_BASE}/{relpath}"
    if url not in cache:
        print(f"  downloading {url} ...", file=sys.stderr)
        cache[url] = fetch_csv_rows(url)
    rows = cache[url]

    totals = {}
    unmatched_counties = set()
    for row in rows:
        office = (row.get("office") or "").strip()
        if office not in office_labels:
            continue
        county_raw = row.get("county") or ""
        county_key = normalize_county(county_raw)
        if county_key not in FIPS:
            unmatched_counties.add(county_raw)
            continue
        try:
            votes = int(float(row.get("votes") or 0))
        except ValueError:
            votes = 0
        bucket = classify_party(row.get("party"))
        d = totals.setdefault(county_key, {"rep": 0, "dem": 0, "other": 0})
        d[bucket] += votes

    if unmatched_counties:
        print(f"  WARNING {year} {office_type}: unmatched county names: {sorted(unmatched_counties)}", file=sys.stderr)

    missing = sorted(set(FIPS.keys()) - set(totals.keys()))
    if missing:
        print(f"  NOTE {year} {office_type}: no rows found for counties: {missing}", file=sys.stderr)

    out_rows = []
    for county_key, d in totals.items():
        fips, name = FIPS[county_key]
        other = max(0, d["other"])
        out_rows.append({
            "state_abbr": "DE",
            "county_fips": fips,
            "county_name": name,
            "year": year,
            "office_type": office_type,
            "race_label": "",
            "rep_votes": d["rep"],
            "dem_votes": d["dem"],
            "other_votes": other,
            "source_url": url,
        })
    out_rows.sort(key=lambda r: r["county_fips"])
    return out_rows

# ---------------------------------------------------------------------------
# 2024: not in OpenElections. Extracted directly (via BeautifulSoup) from the
# "By County" results table embedded in the Delaware Dept of Elections'
# official GE2024 results page (table present in page HTML, toggled by JS;
# columns: Candidate, Party, New Castle, Kent, Sussex, State, Percentage).
# Statewide totals cross-checked against public reporting: Blunt Rochester
# 283,298 (56.59%), Hansen 197,753 (39.5%) for Senate; Meyer 279,585
# (56.07%), Ramone 219,050 (43.93%) for Governor -- both match exactly.
# ---------------------------------------------------------------------------
DE_2024_URL = "https://elections.delaware.gov/reports/GE2024.html"

ROWS_2024 = [
    # office_type, county_key, candidate, party, votes
    ("SENATE", "NEW CASTLE", "Lisa Blunt Rochester", "Democratic Party", 176195),
    ("SENATE", "KENT",       "Lisa Blunt Rochester", "Democratic Party", 44169),
    ("SENATE", "SUSSEX",     "Lisa Blunt Rochester", "Democratic Party", 62934),
    ("SENATE", "NEW CASTLE", "Eric Hansen",           "Republican Party", 82475),
    ("SENATE", "KENT",       "Eric Hansen",           "Republican Party", 39158),
    ("SENATE", "SUSSEX",     "Eric Hansen",           "Republican Party", 76120),
    ("SENATE", "NEW CASTLE", 'Michael "Dr. Mike" Katz', "Independent Party of Delaware", 11335),
    ("SENATE", "KENT",       'Michael "Dr. Mike" Katz', "Independent Party of Delaware", 2941),
    ("SENATE", "SUSSEX",     'Michael "Dr. Mike" Katz', "Independent Party of Delaware", 5279),
    ("GOVERNOR", "NEW CASTLE", "Matt Meyer", "Democratic Party", 172412),
    ("GOVERNOR", "KENT",       "Matt Meyer", "Democratic Party", 43179),
    ("GOVERNOR", "SUSSEX",     "Matt Meyer", "Democratic Party", 63994),
    ("GOVERNOR", "NEW CASTLE", "Mike Ramone", "Republican Party", 95746),
    ("GOVERNOR", "KENT",       "Mike Ramone", "Republican Party", 42750),
    ("GOVERNOR", "SUSSEX",     "Mike Ramone", "Republican Party", 80554),
]

def process_2024():
    totals = {}
    for office_type, county_key, candidate, party, votes in ROWS_2024:
        bucket = classify_party(party)
        d = totals.setdefault((office_type, county_key), {"rep": 0, "dem": 0, "other": 0})
        d[bucket] += votes

    out_rows = []
    for (office_type, county_key), d in totals.items():
        fips, name = FIPS[county_key]
        other = max(0, d["other"])
        out_rows.append({
            "state_abbr": "DE",
            "county_fips": fips,
            "county_name": name,
            "year": 2024,
            "office_type": office_type,
            "race_label": "",
            "rep_votes": d["rep"],
            "dem_votes": d["dem"],
            "other_votes": other,
            "source_url": DE_2024_URL,
        })
    out_rows.sort(key=lambda r: (r["office_type"], r["county_fips"]))
    return out_rows

def main():
    cache = {}
    all_rows = []
    races_seen = set()
    for year, office_type, relpath, labels in JOBS:
        print(f"Processing {year} {office_type} <- {relpath}", file=sys.stderr)
        rows = process_job(year, office_type, relpath, labels, cache)
        print(f"  -> {len(rows)} county rows", file=sys.stderr)
        all_rows.extend(rows)
        races_seen.add((year, office_type))

    print("Processing 2024 SENATE and GOVERNOR <- DE Dept of Elections official page", file=sys.stderr)
    rows_2024 = process_2024()
    print(f"  -> {len(rows_2024)} county rows", file=sys.stderr)
    all_rows.extend(rows_2024)
    races_seen.add((2024, "SENATE"))
    races_seen.add((2024, "GOVERNOR"))

    fieldnames = ["state_abbr", "county_fips", "county_name", "year", "office_type",
                  "race_label", "rep_votes", "dem_votes", "other_votes", "source_url"]
    with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in all_rows:
            writer.writerow(row)

    print(f"\nWrote {len(all_rows)} rows to {OUT_PATH}", file=sys.stderr)
    print(f"Distinct races covered: {len(races_seen)}", file=sys.stderr)
    for y, o in sorted(races_seen):
        print(f"  {y} {o}", file=sys.stderr)

if __name__ == "__main__":
    main()
