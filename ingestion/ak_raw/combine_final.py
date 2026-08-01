import csv

FIELDS = [
    "state_abbr", "county_fips", "county_name", "year", "office_type",
    "race_label", "rep_votes", "dem_votes", "other_votes", "source_url",
]

OUT_PATH = r"c:\Users\Micha\OneDrive\Documents\Claude Projects\ingestion\historical_county_results_ak_senate_governor.csv"

all_rows = []
for fn in ["sovc_parsed.csv", "oe_parsed.csv", "2022_parsed.csv"]:
    with open(fn, encoding="utf-8") as f:
        all_rows.extend(csv.DictReader(f))

# Sort for readability: year, office_type, district number.
def sort_key(r):
    fips = r["county_fips"]
    n = int(fips[2:]) if fips.startswith("HD") else 999
    return (int(r["year"]), r["office_type"], n)

all_rows.sort(key=sort_key)

with open(OUT_PATH, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS)
    w.writeheader()
    for r in all_rows:
        w.writerow({k: r[k] for k in FIELDS})

print(f"Wrote {len(all_rows)} rows to {OUT_PATH}")

from collections import Counter
c = Counter((r["year"], r["office_type"]) for r in all_rows)
print("\nRace coverage (year, office): district-row count")
for k in sorted(c, key=lambda x: (x[1], int(x[0]))):
    print(" ", k, c[k])
