"""
Build c:\\Users\\Micha\\OneDrive\\Documents\\Claude Projects\\ingestion\\historical_county_results_ar_senate_governor.csv

Sources used (see per-row source_url for exact citation):
  - OpenElections (openelections-data-ar) county-level general election CSVs:
      2002 (Senate + Governor), 2010 (Senate + Governor)
  - OpenElections county precinct-level CSVs, aggregated to county totals:
      2018 (Governor), 2020 (Senate), 2022 (Senate + Governor)
  - Arkansas Secretary of State official 2004 General Election Certification
    Report (PDF), parsed for the U.S. Senate county summary section: 2004 (Senate)
  - Wikipedia "2006 Arkansas gubernatorial election" full sourced county-results
    table (last-resort compiled source; figures reproduce official AR SoS
    certified county totals): 2006 (Governor)

Known gaps (disclosed, not fabricated): 2008 Senate, 2014 Senate, 2014
Governor, 2016 Senate. No accessible county-level dataset was found for these
races within OpenElections, MEDSL (guestbook-gated download), the current AR
SoS site (dead links to a defunct ENR portal), or Wikipedia (no full county
table present on those race pages).
"""
import csv
import io
import os
import re
import sys
import time
import urllib.request

SCRATCH = r"C:\Users\Micha\AppData\Local\Temp\claude\c--Users-Micha-OneDrive-Documents-Claude-Projects\d96b8b10-c22d-4981-91d4-1f7e564f9cf9\scratchpad"
OE_DIR = os.path.join(SCRATCH, "oe")
WIKI_DIR = os.path.join(SCRATCH, "wiki")
OUT_PATH = r"c:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_ar_senate_governor.csv"

os.makedirs(OE_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Arkansas county -> 5-digit FIPS (from Dave Leip's Atlas AR county dropdown,
# cross-checked against standard Census AR county FIPS codes 05001-05149)
# ---------------------------------------------------------------------------
COUNTY_FIPS = {
    "Arkansas": "05001", "Ashley": "05003", "Baxter": "05005", "Benton": "05007",
    "Boone": "05009", "Bradley": "05011", "Calhoun": "05013", "Carroll": "05015",
    "Chicot": "05017", "Clark": "05019", "Clay": "05021", "Cleburne": "05023",
    "Cleveland": "05025", "Columbia": "05027", "Conway": "05029", "Craighead": "05031",
    "Crawford": "05033", "Crittenden": "05035", "Cross": "05037", "Dallas": "05039",
    "Desha": "05041", "Drew": "05043", "Faulkner": "05045", "Franklin": "05047",
    "Fulton": "05049", "Garland": "05051", "Grant": "05053", "Greene": "05055",
    "Hempstead": "05057", "Hot Spring": "05059", "Howard": "05061", "Independence": "05063",
    "Izard": "05065", "Jackson": "05067", "Jefferson": "05069", "Johnson": "05071",
    "Lafayette": "05073", "Lawrence": "05075", "Lee": "05077", "Lincoln": "05079",
    "Little River": "05081", "Logan": "05083", "Lonoke": "05085", "Madison": "05087",
    "Marion": "05089", "Miller": "05091", "Mississippi": "05093", "Monroe": "05095",
    "Montgomery": "05097", "Nevada": "05099", "Newton": "05101", "Ouachita": "05103",
    "Perry": "05105", "Phillips": "05107", "Pike": "05109", "Poinsett": "05111",
    "Polk": "05113", "Pope": "05115", "Prairie": "05117", "Pulaski": "05119",
    "Randolph": "05121", "St. Francis": "05123", "Saline": "05125", "Scott": "05127",
    "Searcy": "05129", "Sebastian": "05131", "Sevier": "05133", "Sharp": "05135",
    "Stone": "05137", "Union": "05139", "Van Buren": "05141", "Washington": "05143",
    "White": "05145", "Woodruff": "05147", "Yell": "05149",
}
# normalized-key lookup (lowercase, no "county", no punctuation/spaces)
def norm(s):
    return re.sub(r"[^a-z]", "", s.lower().replace("saint ", "st "))

FIPS_BY_NORM = {norm(k): v for k, v in COUNTY_FIPS.items()}
FIPS_BY_NORM["stfrancis"] = COUNTY_FIPS["St. Francis"]

def fips_for(county_name):
    key = norm(county_name.replace("County", ""))
    if key in FIPS_BY_NORM:
        return FIPS_BY_NORM[key]
    raise KeyError(f"No FIPS match for county name: {county_name!r}")

rows_out = []  # each: dict with the 9 output columns

def add_row(year, office_type, county_name, rep, dem, other, source_url, race_label=""):
    fips = fips_for(county_name)
    if other < 0:
        other = 0
    rows_out.append({
        "state_abbr": "AR",
        "county_fips": fips,
        "county_name": COUNTY_FIPS_NAME.get(fips, county_name),
        "year": year,
        "office_type": office_type,
        "race_label": race_label,
        "rep_votes": rep,
        "dem_votes": dem,
        "other_votes": other,
        "source_url": source_url,
    })

COUNTY_FIPS_NAME = {v: k for k, v in COUNTY_FIPS.items()}

# ---------------------------------------------------------------------------
# 1) 2002 general (OpenElections top-level county-level CSV)
# ---------------------------------------------------------------------------
def load_2002():
    path = os.path.join(OE_DIR, "2002_general.csv")
    src = "https://github.com/openelections/openelections-data-ar/blob/master/2002/20021105__ar__general.csv"
    agg = {}  # (office, county) -> {'REP':0,'DEM':0,'OTH':0}
    with open(path, encoding="utf-8", errors="replace") as f:
        r = csv.DictReader(f)
        for row in r:
            if row["reporting_level"] != "county":
                continue
            office = row["office"]
            if office not in ("U.S. Senate", "Governor"):
                continue
            cand = row["candidate"]
            if not cand:
                continue  # skip Over/Under marker rows
            try:
                votes = int(row["votes"])
            except ValueError:
                continue
            county = row["jurisdiction"].replace(" County", "").strip()
            key = (office, county)
            d = agg.setdefault(key, {"REP": 0, "DEM": 0, "OTH": 0})
            party = (row["party"] or "").strip()
            if party == "Republican":
                d["REP"] += votes
            elif party == "Democrat":
                d["DEM"] += votes
            else:
                d["OTH"] += votes
    for (office, county), d in agg.items():
        office_type = "SENATE" if office == "U.S. Senate" else "GOVERNOR"
        add_row(2002, office_type, county, d["REP"], d["DEM"], d["OTH"], src)

# ---------------------------------------------------------------------------
# 2) 2010 general (OpenElections top-level county-level CSV, simple schema)
# ---------------------------------------------------------------------------
def load_2010():
    path = os.path.join(OE_DIR, "2010_general.csv")
    src = "https://github.com/openelections/openelections-data-ar/blob/master/2010/20101102__ar__general.csv"
    agg = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        r = csv.DictReader(f)
        for row in r:
            office = row["office"]
            if office not in ("U.S. Senate", "Governor"):
                continue
            cand = row["candidate"]
            if not cand or cand.strip().lower() in ("over votes", "under votes", "over", "under"):
                continue
            try:
                votes = int(row["votes"])
            except ValueError:
                continue
            county = row["county"].strip()
            key = (office, county)
            d = agg.setdefault(key, {"REP": 0, "DEM": 0, "OTH": 0})
            party = (row["party"] or "").strip()
            if party == "Republican":
                d["REP"] += votes
            elif party == "Democrat":
                d["DEM"] += votes
            else:
                d["OTH"] += votes
    for (office, county), d in agg.items():
        office_type = "SENATE" if office == "U.S. Senate" else "GOVERNOR"
        add_row(2010, office_type, county, d["REP"], d["DEM"], d["OTH"], src)

# ---------------------------------------------------------------------------
# 3) 2018 (Governor), 2020 (Senate), 2022 (Senate + Governor):
#    OpenElections per-county precinct CSVs, downloaded and summed to county level
# ---------------------------------------------------------------------------
RAW_BASE = "https://raw.githubusercontent.com/openelections/openelections-data-ar/master/"

def download(rel_path, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return
    url = RAW_BASE + rel_path
    last_err = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
            if len(data) == 0:
                raise IOError("empty response")
            with open(dest, "wb") as f:
                f.write(data)
            return
        except Exception as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise last_err

def load_precinct_year(year, filelist, offices_wanted, github_dir_url):
    """offices_wanted: dict OpenElections office label -> our office_type"""
    agg = {}  # (office_type, county) -> {'REP':0,'DEM':0,'OTH':0}
    cache_dir = os.path.join(OE_DIR, f"{year}_counties")
    os.makedirs(cache_dir, exist_ok=True)
    for rel in filelist:
        fname = rel.split("/")[-1]
        dest = os.path.join(cache_dir, fname)
        try:
            download(rel, dest)
        except Exception as e:
            print(f"  WARN: failed to download {rel}: {e}")
            continue
        with open(dest, encoding="utf-8", errors="replace") as f:
            r = csv.DictReader(f)
            if r.fieldnames is None:
                continue
            for row in r:
                office = row.get("office", "")
                if office not in offices_wanted:
                    continue
                office_type = offices_wanted[office]
                cand = row.get("candidate", "")
                if not cand:
                    continue
                try:
                    votes = int(row.get("votes") or 0)
                except ValueError:
                    continue
                county = row.get("county", "").strip()
                if not county:
                    continue
                key = (office_type, county)
                d = agg.setdefault(key, {"REP": 0, "DEM": 0, "OTH": 0})
                party = (row.get("party") or "").strip().upper()
                if party in ("REP", "REPUBLICAN"):
                    d["REP"] += votes
                elif party in ("DEM", "DEMOCRAT", "DEMOCRATIC"):
                    d["DEM"] += votes
                else:
                    d["OTH"] += votes
    for (office_type, county), d in agg.items():
        add_row(year, office_type, county, d["REP"], d["DEM"], d["OTH"], github_dir_url)

# ---------------------------------------------------------------------------
# 4) 2004 U.S. Senate: parse AR SoS Certification Report PDF (county summary
#    section), which was downloaded to disk already.
# ---------------------------------------------------------------------------
def load_2004_senate():
    import fitz
    pdf_path = os.path.join(SCRATCH, "2004_general_cert.pdf")
    src = "https://www.sos.arkansas.gov/uploads/elections/2004_General_Election_and_Non-Partisan_Judicial_Runoff_Certification_Report.pdf"
    doc = fitz.open(pdf_path)

    counties_alpha = list(COUNTY_FIPS.keys())  # already alphabetical by definition order below? ensure sorted
    counties_alpha_sorted = sorted(counties_alpha)

    # find first-occurrence page for each county heading within the County Summary section
    first_page = {}
    for i in range(len(doc)):
        t = doc[i].get_text()
        for c in counties_alpha_sorted:
            if c in first_page:
                continue
            heading = c if c == "St. Francis" else c
            # county heading appears as "<Name> County" on its own report page
            if re.search(rf"(?m)^{re.escape(c)} County\s*$", t):
                first_page[c] = i
        if len(first_page) == len(counties_alpha_sorted):
            break

    missing = [c for c in counties_alpha_sorted if c not in first_page]
    if missing:
        print(f"  WARN 2004 PDF: could not locate section for counties: {missing}")

    ordered = sorted(first_page.items(), key=lambda kv: kv[1])
    for idx, (county, start_page) in enumerate(ordered):
        end_page = ordered[idx + 1][1] + 1 if idx + 1 < len(ordered) else min(start_page + 3, len(doc))
        text = ""
        for p in range(start_page, min(end_page + 1, len(doc))):
            text += doc[p].get_text() + "\n"
        m = re.search(r"U\.S\. Senate \([^)]+\)\n(.*?)\n\s*Over", text, re.S)
        if not m:
            print(f"  WARN 2004 PDF: no U.S. Senate block found for {county}")
            continue
        block = m.group(1)
        cand_re = re.finditer(
            r"([^\n]+?) - ([^\n]+?)\s+([\d,]+)\s+([\d.]+)%", block
        )
        rep = dem = oth = 0
        found_any = False
        for cm in cand_re:
            name, party, votes, pct = cm.groups()
            party = party.strip()
            votes = int(votes.replace(",", ""))
            found_any = True
            if party == "Republican":
                rep += votes
            elif party == "Democrat":
                dem += votes
            else:
                oth += votes
        if not found_any:
            print(f"  WARN 2004 PDF: regex found no candidates for {county}")
            continue
        add_row(2004, "SENATE", county, rep, dem, oth, src)

# ---------------------------------------------------------------------------
# 5) 2006 Governor: parse Wikipedia full county-results wikitable
# ---------------------------------------------------------------------------
def load_2006_governor():
    path = os.path.join(WIKI_DIR, "2006_Arkansas_gubernatorial_election.wikitext")
    src = "https://en.wikipedia.org/wiki/2006_Arkansas_gubernatorial_election"
    with open(path, encoding="utf-8") as f:
        text = f.read()
    start = text.find('{|width="60%" class="wikitable sortable"')
    end = text.find("\n|}", start)
    table = text[start:end]
    # split into per-row chunks starting with "|- style=text-align:center;" or similar row markers
    row_chunks = re.split(r"\n\|-[^\n]*\n", table)
    n_added = 0
    for chunk in row_chunks:
        m_county = re.search(r"\[\[([^|\]]+) County, Arkansas\|([^\]]+)\]\]", chunk)
        if not m_county:
            continue
        county = m_county.group(2)
        # match only integer vote-count lines (value immediately followed by a
        # newline); percentage lines ("...|68.04%") deliberately do not match
        # because "%" (or the decimal point before it) follows the digits
        # instead of a newline.
        nums = re.findall(r"\|\{\{party shading/[A-Za-z]+\}\}\|(-?[\d,]+)\n", chunk)
        # columns order: Dem#, Dem%, Rep#, Rep%, Ind#, Ind%, Other#, Other%, Margin#, Margin%, then Total (no shading)
        if len(nums) < 8:
            continue
        def to_int(s):
            return int(s.replace(",", ""))
        # new regex yields consecutive vote-count fields only (percentages are
        # excluded because they aren't immediately followed by a newline):
        # [demVotes, repVotes, indVotes, otherVotes, (marginVotes,) total]
        dem = to_int(nums[0])
        rep = to_int(nums[1])
        ind = to_int(nums[2])
        oth = to_int(nums[3])
        add_row(2006, "GOVERNOR", county, rep, dem, ind + oth, src)
        n_added += 1
    print(f"  2006 Governor: parsed {n_added} counties from Wikipedia table")

# ---------------------------------------------------------------------------
# Run everything
# ---------------------------------------------------------------------------
def main():
    print("Loading 2002 (Senate + Governor)...")
    load_2002()

    print("Loading 2010 (Senate + Governor)...")
    load_2010()

    print("Loading 2004 Senate (AR SoS certification PDF)...")
    load_2004_senate()

    print("Loading 2006 Governor (Wikipedia table)...")
    load_2006_governor()

    filelist_path = os.path.join(SCRATCH, "oe_filelist.txt")
    with open(filelist_path, encoding="utf-8") as f:
        all_files = [l.strip() for l in f if l.strip()]

    files_2018 = [p for p in all_files if p.startswith("2018/")]
    files_2020 = [p for p in all_files if p.startswith("2020/")]
    files_2022 = [p for p in all_files if p.startswith("2022/")]

    print(f"Loading 2018 Governor from {len(files_2018)} county files...")
    load_precinct_year(2018, files_2018, {"Governor": "GOVERNOR"},
                        "https://github.com/openelections/openelections-data-ar/tree/master/2018/counties")

    print(f"Loading 2020 Senate from {len(files_2020)} county files...")
    load_precinct_year(2020, files_2020, {"U.S. Senate": "SENATE"},
                        "https://github.com/openelections/openelections-data-ar/tree/master/2020/counties")

    print(f"Loading 2022 Senate + Governor from {len(files_2022)} county files...")
    load_precinct_year(2022, files_2022, {"U.S. Senate": "SENATE", "Governor": "GOVERNOR"},
                        "https://github.com/openelections/openelections-data-ar/tree/master/2022/counties")

    rows_out.sort(key=lambda r: (r["year"], r["office_type"], r["county_fips"]))

    with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[
            "state_abbr", "county_fips", "county_name", "year", "office_type",
            "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
        ])
        w.writeheader()
        for r in rows_out:
            w.writerow(r)

    print(f"\nWrote {len(rows_out)} rows to {OUT_PATH}")
    years_offices = sorted(set((r["year"], r["office_type"]) for r in rows_out))
    print("Races covered:")
    for y, o in years_offices:
        cnt = sum(1 for r in rows_out if r["year"] == y and r["office_type"] == o)
        print(f"  {y} {o}: {cnt} counties")

if __name__ == "__main__":
    main()
