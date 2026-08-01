"""
Build a real, sourced CSV of Colorado county-level U.S. Senate and Governor
election results for every such race since 2000.

Sources: OpenElections (github.com/openelections/openelections-data-co) raw
CSV files, downloaded directly and parsed/aggregated in this script. No vote
totals are hand-transcribed or estimated -- everything is summed from the
downloaded source files.

Output columns:
  state_abbr, county_fips, county_name, year, office_type, race_label,
  rep_votes, dem_votes, other_votes, source_url
"""
import csv
import io
import sys
import requests

OUT_PATH = r"C:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_co_senate_governor.csv"

RAW_BASE = "https://raw.githubusercontent.com/openelections/openelections-data-co/master"

# ---------------------------------------------------------------------------
# Colorado county FIPS crosswalk, fetched verbatim from the Census Bureau's
# reference file (https://www2.census.gov/geo/docs/reference/codes/files/st08_co_cou.txt)
# on 2026-07-31. Fields: state,state_fips,county_fips,county_name,class_fips
# ---------------------------------------------------------------------------
CENSUS_FIPS_RAW = """CO,08,001,Adams County,H1
CO,08,003,Alamosa County,H1
CO,08,005,Arapahoe County,H1
CO,08,007,Archuleta County,H1
CO,08,009,Baca County,H1
CO,08,011,Bent County,H1
CO,08,013,Boulder County,H1
CO,08,014,Broomfield County,H6
CO,08,015,Chaffee County,H1
CO,08,017,Cheyenne County,H1
CO,08,019,Clear Creek County,H1
CO,08,021,Conejos County,H1
CO,08,023,Costilla County,H1
CO,08,025,Crowley County,H1
CO,08,027,Custer County,H1
CO,08,029,Delta County,H1
CO,08,031,Denver County,H6
CO,08,033,Dolores County,H1
CO,08,035,Douglas County,H1
CO,08,037,Eagle County,H1
CO,08,039,Elbert County,H1
CO,08,041,El Paso County,H1
CO,08,043,Fremont County,H1
CO,08,045,Garfield County,H1
CO,08,047,Gilpin County,H1
CO,08,049,Grand County,H1
CO,08,051,Gunnison County,H1
CO,08,053,Hinsdale County,H1
CO,08,055,Huerfano County,H1
CO,08,057,Jackson County,H1
CO,08,059,Jefferson County,H1
CO,08,061,Kiowa County,H1
CO,08,063,Kit Carson County,H1
CO,08,065,Lake County,H1
CO,08,067,La Plata County,H1
CO,08,069,Larimer County,H1
CO,08,071,Las Animas County,H1
CO,08,073,Lincoln County,H1
CO,08,075,Logan County,H1
CO,08,077,Mesa County,H1
CO,08,079,Mineral County,H1
CO,08,081,Moffat County,H1
CO,08,083,Montezuma County,H1
CO,08,085,Montrose County,H1
CO,08,087,Morgan County,H1
CO,08,089,Otero County,H1
CO,08,091,Ouray County,H1
CO,08,093,Park County,H1
CO,08,095,Phillips County,H1
CO,08,097,Pitkin County,H1
CO,08,099,Prowers County,H1
CO,08,101,Pueblo County,H1
CO,08,103,Rio Blanco County,H1
CO,08,105,Rio Grande County,H1
CO,08,107,Routt County,H1
CO,08,109,Saguache County,H1
CO,08,111,San Juan County,H1
CO,08,113,San Miguel County,H1
CO,08,115,Sedgwick County,H1
CO,08,117,Summit County,H1
CO,08,119,Teller County,H1
CO,08,121,Washington County,H1
CO,08,123,Weld County,H1
CO,08,125,Yuma County,H1
"""

def build_fips_crosswalk():
    xwalk = {}
    for line in CENSUS_FIPS_RAW.strip().splitlines():
        state, state_fips, county_fips, county_name, _cls = line.split(",")
        name_no_suffix = county_name.replace(" County", "").strip()
        key = name_no_suffix.upper()
        full_fips = f"{state_fips}{county_fips}"
        xwalk[key] = (full_fips, name_no_suffix)
    return xwalk

FIPS = build_fips_crosswalk()
assert len(FIPS) == 64, f"expected 64 CO counties, got {len(FIPS)}"

REP_LABELS = {"republican", "rep", "republican party"}
DEM_LABELS = {"democratic", "democrat", "dem", "democratic party"}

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

# ---------------------------------------------------------------------------
# Job definitions: one per (year, office_type). Each references the exact
# OpenElections source file(s) and the office label(s) that identify that
# race within the file.
# ---------------------------------------------------------------------------
SENATE_LABELS = {"U.S. Senate"}
GOVERNOR_LABELS = {"Governor", "Governor/Lieutenant Governor"}

JOBS = [
    # year, office_type, filename (relative to RAW_BASE), office_labels
    (2002, "SENATE",   "2002/20021105__co__general.csv", SENATE_LABELS),
    (2002, "GOVERNOR", "2002/20021105__co__general.csv", GOVERNOR_LABELS),
    (2004, "SENATE",   "2004/20041106__co__general__precinct.csv", SENATE_LABELS),
    (2006, "GOVERNOR", "2006/20061107__co__general__precinct.csv", GOVERNOR_LABELS),
    (2008, "SENATE",   "2008/20081104__co__general__precinct.csv", SENATE_LABELS),
    (2010, "SENATE",   "2010/20101102__co__general__precinct.csv", SENATE_LABELS),
    (2010, "GOVERNOR", "2010/20101102__co__general__precinct.csv", GOVERNOR_LABELS),
    (2014, "SENATE",   "2014/20141104__co__general.csv", SENATE_LABELS),
    (2014, "GOVERNOR", "2014/20141104__co__general.csv", GOVERNOR_LABELS),
    (2016, "SENATE",   "2016/20161108__co__general__county.csv", SENATE_LABELS),
    (2018, "GOVERNOR", "2018/20181106__co__general__county.csv", GOVERNOR_LABELS),
    (2020, "SENATE",   "2020/20201103__co__general__precinct.csv", SENATE_LABELS),
    (2022, "SENATE",   "2022/20221108__co__general__precinct.csv", SENATE_LABELS),
    (2022, "GOVERNOR", "2022/20221108__co__general__precinct.csv", GOVERNOR_LABELS),
]

def process_job(year, office_type, relpath, office_labels, cache):
    url = f"{RAW_BASE}/{relpath}"
    if url not in cache:
        print(f"  downloading {url} ...", file=sys.stderr)
        cache[url] = fetch_csv_rows(url)
    rows = cache[url]

    # county -> {"rep": n, "dem": n, "other": n}
    totals = {}
    unmatched_counties = set()
    for row in rows:
        office = (row.get("office") or "").strip()
        if office not in office_labels:
            continue
        # Some OpenElections county-level files (e.g. 2002, 2014) include a
        # per-county subtotal row with no party/candidate -- skip those, or
        # they'd get miscounted as "other" and double the true total.
        candidate = (row.get("candidate") or "").strip()
        if not candidate:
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
            "state_abbr": "CO",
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
