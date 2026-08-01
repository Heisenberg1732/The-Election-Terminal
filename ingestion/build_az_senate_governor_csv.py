"""
Builds historical_county_results_az_senate_governor.csv

Sources: OpenElections (github.com/openelections/openelections-data-az),
raw files already downloaded to the scratch directory below by the
data-collection step in this session. This script does NOT fabricate any
numbers -- it only aggregates real per-precinct / per-county rows pulled
from OpenElections' published CSVs into county-level totals.

Output columns: state_abbr, county_fips, county_name, year, office_type,
race_label, rep_votes, dem_votes, other_votes, source_url
"""
import csv
import glob
import os
from collections import defaultdict

SCRATCH = os.path.join(os.environ["TEMP"], "claude", "az_scratch")
OUT_PATH = r"C:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_az_senate_governor.csv"
RAW_BASE = "https://raw.githubusercontent.com/openelections/openelections-data-az/master"

FIPS = {
    "apache": ("04001", "Apache"),
    "cochise": ("04003", "Cochise"),
    "coconino": ("04005", "Coconino"),
    "gila": ("04007", "Gila"),
    "graham": ("04009", "Graham"),
    "greenlee": ("04011", "Greenlee"),
    "lapaz": ("04012", "La Paz"),
    "maricopa": ("04013", "Maricopa"),
    "mohave": ("04015", "Mohave"),
    "navajo": ("04017", "Navajo"),
    "pima": ("04019", "Pima"),
    "pinal": ("04021", "Pinal"),
    "santacruz": ("04023", "Santa Cruz"),
    "yavapai": ("04025", "Yavapai"),
    "yuma": ("04027", "Yuma"),
}


def norm_county_key(raw):
    return raw.strip().lower().replace(" ", "").replace("_", "").replace("-", "")


# Rows that are ballot-administration bookkeeping, not real candidates.
# Matched against the lower-cased, stripped candidate field.
DENYLIST = {
    "", "registered voters", "times counted", "times blank voted",
    "times over voted", "number of under votes", "ballots cast",
    "totalvotes", "total votes", "total votes cast", "over votes",
    "overvotes", "over vote", "under votes", "undervotes", "under vote",
    "not assigned", "not qualified",
}


def is_write_in_total_label(cand_lower):
    return "write" in cand_lower and "total" in cand_lower


def is_write_in_like(cand_lower, party_lower):
    return "write" in cand_lower or party_lower in ("non", "write-in", "wri")


OFFICE_MAP = {"U.S. Senate": "SENATE", "Governor": "GOVERNOR"}

# ---------------------------------------------------------------------------
# Source specs.
# kind = "county"   -> file already has one row per county/candidate; just sum.
# kind = "precinct" -> file has one row per precinct/candidate; sum to county.
# ---------------------------------------------------------------------------
SOURCES = [
    {"year": 2000, "kind": "county", "path": "2000_20001107__az__general.csv",
     "url": f"{RAW_BASE}/2000/20001107__az__general.csv"},
    {"year": 2002, "kind": "county", "path": "2002_20021105__az__general.csv",
     "url": f"{RAW_BASE}/2002/20021105__az__general.csv"},
    {"year": 2004, "kind": "county", "path": "2004_general.csv",
     "url": f"{RAW_BASE}/2004/20041102__az__general.csv"},
    {"year": 2006, "kind": "county", "path": "2006_20061107__az__general.csv",
     "url": f"{RAW_BASE}/2006/20061107__az__general.csv"},
    {"year": 2010, "kind": "county", "path": "2010_20101102__az__general.csv",
     "url": f"{RAW_BASE}/2010/20101102__az__general.csv"},
    {"year": 2012, "kind": "county", "path": "2012_20121106__az__general.csv",
     "url": f"{RAW_BASE}/2012/20121106__az__general.csv"},
    {"year": 2014, "kind": "county", "path": "2014_20141104__az__general.csv",
     "url": f"{RAW_BASE}/2014/20141104__az__general.csv"},
    {"year": 2018, "kind": "county", "path": "2018_20181106__az__general__county.csv",
     "url": f"{RAW_BASE}/2018/20181106__az__general__county.csv"},
    {"year": 2016, "kind": "precinct", "path": "2016_precinct.csv",
     "url": f"{RAW_BASE}/2016/20161108__az__general__precinct.csv"},
    {"year": 2020, "kind": "precinct", "path": "2020_precinct.csv",
     "url": f"{RAW_BASE}/2020/20201103__az__general__precinct.csv"},
    {"year": 2022, "kind": "precinct", "path": "2022_precinct_top.csv",
     "url": f"{RAW_BASE}/2022/20221108__az__general__precinct.csv"},
]

# 2024: separate per-county precinct files (no combined statewide file exists).
COUNTY_2024_FILES = {
    "apache": "apache.csv", "cochise": "cochise.csv", "coconino": "coconino.csv",
    "gila": "gila.csv", "graham": "graham.csv", "greenlee": "greenlee.csv",
    "la paz": "la_paz.csv", "maricopa": "maricopa.csv", "mohave": "mohave.csv",
    "navajo": "navajo.csv", "pima": "pima.csv", "pinal": "pinal.csv",
    "santa_cruz": "santa_cruz.csv", "yavapai": "yavapai.csv", "yuma": "yuma.csv",
}
RAW_2024 = {
    "apache": "20241105__az__general__apache__precinct.csv",
    "cochise": "20241105__az__general__cochise__precinct.csv",
    "coconino": "20241105__az__general__coconino__precinct.csv",
    "gila": "20241105__az__general__gila__precinct.csv",
    "graham": "20241105__az__general__graham__precinct.csv",
    "greenlee": "20241105__az__general__greenlee__precinct.csv",
    "la paz": "20241105__az__general__la paz__precinct.csv",
    "maricopa": "20241105__az__general__maricopa__precinct.csv",
    "mohave": "20241105__az__general__mohave__precinct.csv",
    "navajo": "20241105__az__general__navajo__precinct.csv",
    "pima": "20241105__az__general__pima__precinct.csv",
    "pinal": "20241105__az__general__pinal__precinct.csv",
    "santa_cruz": "20241105__az__general__santa_cruz__precinct.csv",
    "yavapai": "20241105__az__general__yavapai__precinct.csv",
    "yuma": "20241105__az__general__yuma__precinct.csv",
}


def process_rows(rows_iter, year, url, results, source_urls):
    """rows_iter yields dicts with county/office/party/candidate/votes.
    Accumulates into results[(year, office_type, county_key)] = {rep, dem, other_buckets:{}}
    other_buckets keyed by a normalized label so write-in totals vs individual
    write-ins don't double count within the same county/office/year.
    """
    for row in rows_iter:
        office = (row.get("office") or "").strip()
        if office not in OFFICE_MAP:
            continue
        office_type = OFFICE_MAP[office]
        county_raw = (row.get("county") or "").strip()
        if county_raw.lower() == "arizona":
            # Quirk in the 2018 county-level OpenElections file: the real
            # county name is stored in the 'precinct' column and 'county'
            # is a constant "Arizona"; a 'TOTAL' row per candidate must be
            # skipped since it's the statewide total, not a county.
            county_raw = (row.get("precinct") or "").strip()
            if county_raw.upper() == "TOTAL":
                continue
        ckey = norm_county_key(county_raw)
        if ckey not in FIPS:
            continue
        party = (row.get("party") or "").strip()
        party_lower = party.lower()
        cand = (row.get("candidate") or "").strip()
        cand_lower = cand.lower()
        votes_raw = row.get("votes") or "0"
        try:
            votes = float(votes_raw)
        except ValueError:
            continue

        if cand_lower in DENYLIST:
            continue

        key = (year, office_type, ckey)
        bucket = results[key]
        source_urls[key] = url

        if party.upper() == "REP":
            bucket["rep"] += votes
        elif party.upper() == "DEM":
            bucket["dem"] += votes
        else:
            # other / minor party / write-in -- avoid double counting
            # write-in aggregate rows vs individually-itemized write-in rows.
            if is_write_in_total_label(cand_lower):
                bucket["other_writein_total"] = bucket.get("other_writein_total", 0.0) + votes
            elif is_write_in_like(cand_lower, party_lower):
                bucket.setdefault("other_writein_items", []).append(votes)
            else:
                bucket["other_named"] = bucket.get("other_named", 0.0) + votes


def finalize_other(bucket):
    other = bucket.get("other_named", 0.0)
    if "other_writein_total" in bucket:
        other += bucket["other_writein_total"]
    else:
        other += sum(bucket.get("other_writein_items", []))
    return other


def read_county_or_precinct_csv(path):
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            yield row


def main():
    results = defaultdict(lambda: {"rep": 0.0, "dem": 0.0})
    source_urls = {}

    for spec in SOURCES:
        full_path = os.path.join(SCRATCH, spec["path"])
        rows = read_county_or_precinct_csv(full_path)
        process_rows(rows, spec["year"], spec["url"], results, source_urls)

    # 2024 -- iterate per-county files individually so source_url is precise.
    d2024 = os.path.join(SCRATCH, "2024")
    for county_label, fname in COUNTY_2024_FILES.items():
        full_path = os.path.join(d2024, fname)
        url = f"{RAW_BASE}/2024/General/{RAW_2024[county_label].replace(' ', '%20')}"
        rows = read_county_or_precinct_csv(full_path)
        process_rows(rows, 2024, url, results, source_urls)

    out_rows = []
    for (year, office_type, ckey), bucket in results.items():
        fips, name = FIPS[ckey]
        rep = bucket["rep"]
        dem = bucket["dem"]
        other = finalize_other(bucket)
        if other < 0:
            other = 0.0
        out_rows.append({
            "state_abbr": "AZ",
            "county_fips": fips,
            "county_name": name,
            "year": year,
            "office_type": office_type,
            "race_label": "",
            "rep_votes": int(round(rep)),
            "dem_votes": int(round(dem)),
            "other_votes": int(round(other)),
            "source_url": source_urls[(year, office_type, ckey)],
        })

    out_rows.sort(key=lambda r: (r["year"], r["office_type"], r["county_fips"]))

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "state_abbr", "county_fips", "county_name", "year", "office_type",
            "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
        ])
        writer.writeheader()
        writer.writerows(out_rows)

    # Summary
    races = sorted(set((r["year"], r["office_type"]) for r in out_rows))
    print(f"Wrote {len(out_rows)} rows to {OUT_PATH}")
    print(f"Distinct races: {len(races)}")
    for y, o in races:
        n = sum(1 for r in out_rows if r["year"] == y and r["office_type"] == o)
        print(f"  {y} {o}: {n} counties")


if __name__ == "__main__":
    main()
