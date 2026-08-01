"""Run sovc_parser across all 40 house-district PDFs for each AK general
election year/office we sourced from elections.alaska.gov, and write the
combined rows to sovc_parsed.csv (AK county_fips = HD01..HD40 = state
house districts, since AK has no counties and its own election results
are reported by house district / precinct, not by borough -- see
CLAUDE.md context).
"""
import csv

from sovc_parser import extract_office_total, classify_votes

SENATE_MARKERS = {"US SENATE", "US SENATOR"}
GOVERNOR_MARKERS = {"GOVERNOR/LT GOVERNOR"}

# (year, office_type, filename_template, source_url_template)
JOBS = [
    (2002, "SENATE", "02GENR_sovc{n}.pdf", SENATE_MARKERS,
     "https://www.elections.alaska.gov/Core/Archive/02GENR/data/sovc{n}.pdf"),
    (2002, "GOVERNOR", "02GENR_sovc{n}.pdf", GOVERNOR_MARKERS,
     "https://www.elections.alaska.gov/Core/Archive/02GENR/data/sovc{n}.pdf"),
    (2004, "SENATE", "04GENR_hd{n}.pdf", SENATE_MARKERS,
     "https://www.elections.alaska.gov/results/04GENR/data/sovc/hd{n}.pdf"),
    (2006, "GOVERNOR", "06GENR_hd{n}.pdf", GOVERNOR_MARKERS,
     "https://www.elections.alaska.gov/results/06GENR/data/sovc/hd{n}.pdf"),
    (2008, "SENATE", "08GENR_hd{n}.pdf", SENATE_MARKERS,
     "https://www.elections.alaska.gov/results/08GENR/data/sovc/hd{n}.pdf"),
    (2010, "SENATE", "10GENR_sovc_hd{n}.pdf", SENATE_MARKERS,
     "https://www.elections.alaska.gov/results/10GENR/data/sovc/hd{n}.pdf"),
    (2010, "GOVERNOR", "10GENR_sovcOF_hd{n}.pdf", GOVERNOR_MARKERS,
     "https://www.elections.alaska.gov/results/10GENR/data/sovcOF/hd{n}.pdf"),
]

rows = []
notfound = []

for year, office_type, fn_tmpl, markers, url_tmpl in JOBS:
    for n in range(1, 41):
        fn = fn_tmpl.format(n=n)
        url = url_tmpl.format(n=n)
        r = extract_office_total(fn, markers)
        if r is None:
            notfound.append((year, office_type, n, fn))
            continue
        rep, dem, other = classify_votes(r["parties"], r["candidate_votes"], r["writein_votes"])
        rows.append({
            "state_abbr": "AK",
            "county_fips": f"HD{n:02d}",
            "county_name": f"Alaska State House District {n}",
            "year": str(year),
            "office_type": office_type,
            "race_label": "",
            "rep_votes": rep,
            "dem_votes": dem,
            "other_votes": other,
            "source_url": url,
        })

with open("sovc_parsed.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=[
        "state_abbr", "county_fips", "county_name", "year", "office_type",
        "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
    ])
    w.writeheader()
    w.writerows(rows)

print(f"Wrote {len(rows)} rows to sovc_parsed.csv")
print(f"NOT FOUND ({len(notfound)}):")
for item in notfound:
    print(" ", item)

# Per (year, office) row-count summary -- should be 40 each if fully clean.
from collections import Counter
c = Counter((r["year"], r["office_type"]) for r in rows)
print("\nPer year/office district counts:")
for k in sorted(c):
    print(" ", k, c[k])
