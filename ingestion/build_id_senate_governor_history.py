"""
Builds historical_county_results_id_senate_governor.csv

Sources:
  - OpenElections (openelections-data-id) county-level general election CSVs
    for 2002, 2004, 2006, 2008, 2010, 2014, 2016, 2018, 2020.
  - Idaho SOS canvass.sos.idaho.gov contest pages for 2022 (Senate contest id
    17248, Governor contest id 17251) — OpenElections has no 2022 folder.

Output columns:
  state_abbr, county_fips, county_name, year, office_type, race_label,
  rep_votes, dem_votes, other_votes, source_url
"""
import csv
import re
import sys
import urllib.request

OUT_PATH = r"c:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_id_senate_governor.csv"

# Standard Census FIPS codes for Idaho's 44 counties.
COUNTY_FIPS = {
    "ada": "16001", "adams": "16003", "bannock": "16005", "bear lake": "16007",
    "benewah": "16009", "bingham": "16011", "blaine": "16013", "boise": "16015",
    "bonner": "16017", "bonneville": "16019", "boundary": "16021", "butte": "16023",
    "camas": "16025", "canyon": "16027", "caribou": "16029", "cassia": "16031",
    "clark": "16033", "clearwater": "16035", "custer": "16037", "elmore": "16039",
    "franklin": "16041", "fremont": "16043", "gem": "16045", "gooding": "16047",
    "idaho": "16049", "jefferson": "16051", "jerome": "16053", "kootenai": "16055",
    "latah": "16057", "lemhi": "16059", "lewis": "16061", "lincoln": "16063",
    "madison": "16065", "minidoka": "16067", "nez perce": "16069", "oneida": "16071",
    "owyhee": "16073", "payette": "16075", "power": "16077", "shoshone": "16079",
    "teton": "16081", "twin falls": "16083", "valley": "16085", "washington": "16087",
}
assert len(COUNTY_FIPS) == 44

def county_name_title(key):
    return " ".join(w.capitalize() for w in key.split(" "))

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", errors="replace")

def party_bucket(party):
    p = (party or "").strip().upper()
    if p.startswith("REP"):
        return "R"
    if p.startswith("DEM"):
        return "D"
    return "OTHER"

OE_BASE = "https://raw.githubusercontent.com/openelections/openelections-data-id/master"
OE_FILES = {
    2002: f"{OE_BASE}/2002/20021105__id__general__county.csv",
    2004: f"{OE_BASE}/2004/20041102__id__general__county.csv",
    2006: f"{OE_BASE}/2006/20061107__id__general__county.csv",
    2008: f"{OE_BASE}/2008/20081104__id__general__county.csv",
    2010: f"{OE_BASE}/2010/20101102__id__general__county.csv",
    2014: f"{OE_BASE}/2014/20141104__id__general__county.csv",
    2016: f"{OE_BASE}/2016/20161108__id__general__county.csv",
    2018: f"{OE_BASE}/2018/20181106__id__general__county.csv",
    2020: f"{OE_BASE}/2020/20201103__id__general__county.csv",
}

# Which office type(s) actually appear on the ballot in each OE year.
OE_OFFICES = {
    2002: ["SENATE", "GOVERNOR"],
    2004: ["SENATE"],
    2006: ["GOVERNOR"],
    2008: ["SENATE"],
    2010: ["SENATE", "GOVERNOR"],
    2014: ["SENATE", "GOVERNOR"],
    2016: ["SENATE"],
    2018: ["GOVERNOR"],
    2020: ["SENATE"],
}

SENATE_OFFICE_NAMES = {"u.s. senate", "u.s. senator", "united states senate", "united states senator"}
GOVERNOR_OFFICE_NAMES = {"governor"}

rows_out = []
gaps = []

def process_oe_year(year):
    url = OE_FILES[year]
    print(f"Fetching OE {year}: {url}", file=sys.stderr)
    text = fetch(url)
    reader = csv.DictReader(text.splitlines())
    wanted = OE_OFFICES[year]
    # accum[(county_key, office_type)] = {"R": votes, "D": votes, "OTHER": votes}
    accum = {}
    seen_counties = set()
    for row in reader:
        office_raw = (row.get("office") or "").strip().lower()
        if office_raw in SENATE_OFFICE_NAMES and "SENATE" in wanted:
            office_type = "SENATE"
        elif office_raw in GOVERNOR_OFFICE_NAMES and "GOVERNOR" in wanted:
            office_type = "GOVERNOR"
        else:
            continue
        county_raw = (row.get("county") or "").strip()
        county_key = county_raw.lower()
        if county_key not in COUNTY_FIPS:
            # e.g. blank "Total" summary rows some years append at bottom
            if county_key in ("", "total", "totals", "state totals"):
                continue
            gaps.append(f"{year} {office_type}: unrecognized county label '{county_raw}' - row skipped")
            continue
        try:
            votes = int(str(row.get("votes") or "0").replace(",", "").strip() or 0)
        except ValueError:
            gaps.append(f"{year} {office_type} {county_raw}: unparseable votes value '{row.get('votes')}' - treated as 0")
            votes = 0
        bucket = party_bucket(row.get("party"))
        key = (county_key, office_type)
        accum.setdefault(key, {"R": 0, "D": 0, "OTHER": 0})
        accum[key][bucket] += votes
        seen_counties.add(county_key)

    missing_counties = set(COUNTY_FIPS.keys()) - seen_counties
    for office_type in wanted:
        for ck in missing_counties:
            # only flag if truly no row for this office+county combo
            if (ck, office_type) not in accum:
                gaps.append(f"{year} {office_type}: no rows found for county '{ck}'")

    for (county_key, office_type), v in accum.items():
        rows_out.append({
            "state_abbr": "ID",
            "county_fips": COUNTY_FIPS[county_key],
            "county_name": county_name_title(county_key),
            "year": year,
            "office_type": office_type,
            "race_label": "",
            "rep_votes": v["R"],
            "dem_votes": v["D"],
            "other_votes": v["OTHER"],
            "source_url": url,
        })

for year in OE_FILES:
    process_oe_year(year)

# ---- Idaho SOS canvass.sos.idaho.gov (used for 2022 Senate/Governor, which
# postdate OpenElections' coverage, and to patch one missing OE county row) ----
SOS_CONTESTS = {
    ("SENATE", 2022): ("17248", "https://canvass.sos.idaho.gov/eng/contests/view/17248/"),
    ("GOVERNOR", 2022): ("17251", "https://canvass.sos.idaho.gov/eng/contests/view/17251/"),
}

ROW_RE = re.compile(
    r'<tr id="division-id-\d+" class="[^"]*division-depth-1[^"]*"[^>]*>(.*?)</tr>',
    re.DOTALL,
)
LABEL_RE = re.compile(r'class="label"[^>]*>([^<]+)<')
# Header cells: candidate-id + party class, in <thead>
HEADER_TH_RE = re.compile(
    r'<th class="candidate_key_reference ([a-z_]+) candidate-id-(\d+)[^"]*"'
)
# Data cells: candidate-id + vote count, regardless of extra classes on the cell
TD_RE = re.compile(
    r'<td class="ccd candidate-id-(\d+)[^"]*"[^>]*>\s*<div[^>]*>([\d,]+)</div>\s*</td>'
)

def build_candidate_party_map(html):
    """Party membership lives on the <thead> candidate header cells, NOT on
    each county's <td> data cells (only the winner's td happens to repeat the
    party class, which would silently misclassify every other candidate)."""
    thead_end = html.find("</thead>")
    header_html = html[:thead_end] if thead_end != -1 else html
    mapping = {}
    for party_class, cand_id in HEADER_TH_RE.findall(header_html):
        if party_class == "republican_party":
            mapping[cand_id] = "R"
        elif party_class == "democratic_party":
            mapping[cand_id] = "D"
        else:
            mapping[cand_id] = "OTHER"
    return mapping

def parse_sos_county_rows(html, office_type, year, url, only_counties=None):
    """Yields output dict rows for each county division-depth-1 row found."""
    cand_party = build_candidate_party_map(html)
    seen_counties = set()
    for m in ROW_RE.finditer(html):
        block = m.group(1)
        label_m = LABEL_RE.search(block)
        if not label_m:
            continue
        county_raw = label_m.group(1).strip()
        county_key = county_raw.lower()
        if county_key not in COUNTY_FIPS:
            gaps.append(f"{year} {office_type}: unrecognized county label '{county_raw}' from SOS page - row skipped")
            continue
        if only_counties is not None and county_key not in only_counties:
            continue
        r_votes = d_votes = other_votes = 0
        for cand_id, num_str in TD_RE.findall(block):
            if cand_id not in cand_party:
                continue  # e.g. the "Total Votes Cast" pseudocandidate column
            votes = int(num_str.replace(",", ""))
            bucket = cand_party[cand_id]
            if bucket == "R":
                r_votes += votes
            elif bucket == "D":
                d_votes += votes
            else:
                other_votes += votes
        seen_counties.add(county_key)
        yield {
            "state_abbr": "ID",
            "county_fips": COUNTY_FIPS[county_key],
            "county_name": county_name_title(county_key),
            "year": year,
            "office_type": office_type,
            "race_label": "",
            "rep_votes": r_votes,
            "dem_votes": d_votes,
            "other_votes": other_votes,
            "source_url": url,
        }
    if only_counties is None:
        missing = set(COUNTY_FIPS.keys()) - seen_counties
        for ck in missing:
            gaps.append(f"{year} {office_type}: no county row parsed for '{ck}'")

for (office_type, year), (cid, url) in SOS_CONTESTS.items():
    print(f"Fetching SOS {year} {office_type}: {url}", file=sys.stderr)
    html = fetch(url)
    rows_out.extend(parse_sos_county_rows(html, office_type, year, url))

# ---- Patch: OpenElections' 2020 U.S. Senate county file is missing
# Washington County entirely (confirmed absent from the source CSV, not a
# parsing artifact). Pull that one county from the SOS canvass system
# (contest id 5724) instead of leaving a hole in an otherwise-OE-sourced year. ----
SOS_2020_SENATE_URL = "https://canvass.sos.idaho.gov/eng/contests/view/5724/"
print(f"Fetching SOS 2020 SENATE (Washington County patch): {SOS_2020_SENATE_URL}", file=sys.stderr)
html_2020_sen = fetch(SOS_2020_SENATE_URL)
patch_rows = list(parse_sos_county_rows(
    html_2020_sen, "SENATE", 2020, SOS_2020_SENATE_URL, only_counties={"washington"}
))
if not patch_rows:
    gaps.append("2020 SENATE: Washington County patch from SOS canvass also failed - county remains missing")
else:
    rows_out.extend(patch_rows)

# ---- write CSV ----
fieldnames = ["state_abbr", "county_fips", "county_name", "year", "office_type",
              "race_label", "rep_votes", "dem_votes", "other_votes", "source_url"]
rows_out.sort(key=lambda r: (r["year"], r["office_type"], r["county_fips"]))
with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows_out)

print(f"\nWrote {len(rows_out)} rows to {OUT_PATH}", file=sys.stderr)

# ---- sanity check: statewide totals per year/office ----
from collections import defaultdict
totals = defaultdict(lambda: [0, 0, 0, 0])
for r in rows_out:
    key = (r["year"], r["office_type"])
    totals[key][0] += r["rep_votes"]
    totals[key][1] += r["dem_votes"]
    totals[key][2] += r["other_votes"]
    totals[key][3] += 1
print("\nStatewide totals (year, office): R, D, OTHER, #counties", file=sys.stderr)
for key in sorted(totals):
    r, d, o, n = totals[key]
    print(f"  {key}: R={r:,} D={d:,} OTHER={o:,} counties={n}", file=sys.stderr)

print(f"\nGaps/issues ({len(gaps)}):", file=sys.stderr)
for g in gaps:
    print(f"  - {g}", file=sys.stderr)

races = sorted(set((r["year"], r["office_type"]) for r in rows_out))
print(f"\nDistinct races covered: {len(races)}", file=sys.stderr)
for race in races:
    print(f"  {race}", file=sys.stderr)
