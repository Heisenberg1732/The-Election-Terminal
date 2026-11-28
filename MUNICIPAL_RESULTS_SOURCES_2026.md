# 2026 municipal election-result sources and treemap sizing

Checked November 9, 2026, Eastern time. Scope: the program's New Jersey, Pennsylvania, Illinois, New York and Michigan primary/general election views. All sources below are public and free.

**Municipal detail exists, but it is not a single complete nationwide feed.** Some sources publish municipality totals directly; others require summing precincts using an official municipality crosswalk. A directory, county summary or precinct-reporting percentage alone does not establish municipal vote coverage.

The machine-readable inventory is **`ingestion/municipal_results_sources_2026.json`**. It includes both stages for each state, an index of all **335 counties**, 108 Illinois primary jurisdiction-download links, 124 NYC primary election-district CSV links, and explicit coverage/validation caveats. County entries not yet verified are marked accordingly; they are not labelled missing data merely because they do not use Clarity.

## Sources by state

| State | 2026 primary | 2026 general |
|---|---|---|
| New Jersey | County clerks' precinct/municipality exports and election archives. Existing Clarity imports already include primary detail. | The state's [official election-night directory](https://www.nj.gov/state/elections/election-night-results.shtml) supplies all 21 county results entrypoints. Many are Clarity feeds; the others require their county platform/export. |
| Pennsylvania | [Official statewide precinct-return file](https://www.pa.gov/content/dam/copapwp-pagov/en/dos/resources/voting-and-elections/bulk-data/2026-general-primary/er/electionreturns_2026_primary_precinctreturns.txt), with [official field definitions](https://www.pa.gov/content/dam/copapwp-pagov/en/dos/resources/voting-and-elections/bulk-data/2026-general-primary/er/electionreturns_2026_primary_readmefile.txt). Downloaded and verified: **93,814 records covering all 67 counties**. | County election offices' precinct reports/Clarity details while the [state bulk-data page](https://www.pa.gov/agencies/dos/resources/voting-and-elections-resources/voting-and-election-statistics/election-data) has not yet linked a 2026 general precinct file. The live state returns site supplies county totals, not a substitute for municipalities. |
| Illinois | [State Board precinct downloads](https://www.elections.il.gov/electionoperations/ElectionVoteTotalsPrecinct.aspx?ID=Z2J%2FvYpKX8w%3D). The checked directory lists **108 jurisdiction CSV files**. [Adams County's actual CSV](https://www.elections.il.gov/Downloads/ElectionOperations/ElectionResults/69/69-1-ADAMS-2026GP.csv) was downloaded and inspected. | Local election authorities' unofficial precinct reports, followed by the [state's downloadable returns](https://www.elections.il.gov/electionoperations/DownloadVoteTotals.aspx) when published. The currently checked precinct directory lists the 2026 primary, not the November general. |
| New York | [NYC BOE official results](https://vote.nyc/page/election-results-summary): 124 primary ED-level CSV links; an actual CSV was downloaded. [Monroe County](https://www.monroecounty.gov/elections-results) also publishes a ZIP of 14 official primary XLSX reports. Other county boards supply their own canvass/ED files. | [NYC's official unofficial-results site](https://enr.boenyc.gov/) and county boards. [Monroe's election-night workbook ZIP](https://www.monroecounty.gov/files/boe/Election%20Results/Election%20Canvass%20Books/GE26%20Election%20Night.zip) was downloaded and inspected: 61 XLSX reports, including statewide, congressional, state Senate and Assembly contests. |
| Michigan | County clerks' certified precinct canvasses. [Wayne County's primary page](https://www.waynecountymi.gov/Government/Elected-Officials/Clerk/Elections/Election-Results-Candidates/August-4th-2026-Primary-Election) links its official precinct-by-precinct PDF. Existing Clarity sources cover additional counties. | [Wayne County's general page](https://www.waynecountymi.gov/Government/Elected-Officials/Clerk/Elections/Election-Results-Candidates/November-3rd-2026-General-Election) links two complementary precinct spreadsheets. Other counties publish on their own platforms. The [state results portal](https://mvic.sos.state.mi.us/votehistory/) is useful, but its Wayne precinct endpoint explicitly returned no precinct results for either checked 2026 election. |

The NJ state's [2026 election-information page](https://www.nj.gov/state/elections/election-information-2026.shtml) provides primary reference totals. Its statewide candidate PDFs and periodic county summaries must not be mistaken for municipal counts. The county sources are essential for that detail.

## Important details for using these sources correctly

- **Pennsylvania:** The downloaded file identifies municipality type and name and separate ward/district breakdowns. Its observed office codes are GOV, LTG, USC, STH and STS: governor, lieutenant governor, Congress and both legislative chambers. County codes are defined in the accompanying readme; do not treat them or its MCD code as Census GEOIDs. Use county, typed municipal identity, actual office/district, party, election date and candidate identity to join it. The file covers the primary, not November results or every local-office contest.
- **Illinois:** County and independent city election authorities are separate. Include both sides of split jurisdictions, particularly Cook County and the Chicago election authority. The downloaded CSV has jurisdiction/candidate/contest IDs, precinct name, registration, party and vote count. Sum each real precinct once; omit overvotes/undervotes from candidate vote-share denominators. Registration repeated on candidate rows must not be summed per candidate. A short precinct code still needs an official township/city mapping.
- **New York:** General-election fusion ballot lines need to be combined by the same candidate, not treated as competing people. Monroe's reports contain LTED/precinct identifiers; an official town/city crosswalk is required where a legislative-district label does not identify a municipality. The downloaded NYC ED CSV repeats its 11 field names before the 11 values on each row; a normal one-header CSV reader would misread it. The [Flateau database](https://flateau.elections.ny.gov/) offers exports but its checked dashboard showed no election data; it cannot currently establish complete municipal coverage. Historical result-search pages showing county totals do not prove town/ED coverage either.
- **Michigan:** The state portal's `type=P` means **precinct view**, not the primary election. Its actual 2026 election dropdown IDs are 706 (August 4) and 707 (November 3). A 200 HTML response can still say no precinct results exist. Wayne's general detail is split between the main XLSX and a separate Belleville/Sumpter/Van Buren XLSX; use both, preserving their published scope. A city split across counties needs both county portions.
- **Every state:** Keep early, mail, election-day, provisional and centrally counted rows distinct until their source definitions show they can be added. Do not count both a total and its components. Unallocated ballots stay unallocated; county/national totals must never be apportioned to municipalities by population or area. Validate all expected candidates and do not silently attach a different district, party primary or election year's results. A primary not held for a particular contest is different from an election with missing data.
- Statewide ballot questions should be included when the relevant election actually had them and the source publishes them. The absence of a question from one federal/state-office export does not prove there was no local referendum. This inventory does not certify every county's complete set of local, judicial or school-board contests.

## Treemap changes implemented

The existing geographic/treemap controls and tile styling are retained. Municipal tiles now have their own sizing values instead of looking for county voter-registration counts under municipal IDs.

- Statewide municipal treemaps use actual **Census municipal population figures**: [Vintage 2025 subcounty estimates](https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/cities/totals/) first, with [2020 Census county-subdivision counts](https://tigerweb.geo.census.gov/arcgis/rest/services/Census2020/Places_CouSub_ConCity_SubMCD/MapServer/1) where annual estimates are unavailable. The actual year is shown, and population is never labelled registered voters or votes cast.
- The largest units sort first and get proportionately larger tiles. Tooltips and the existing municipal note explain the sizing. Existing county treemaps continue to use county voter registration.
- A House view uses reported votes for displayed candidates **within that district**. It does not pretend a clipped portion has the whole township's population. The caption states this basis.
- Zero or unknown sizes retain a minimum-size hatched tile with an explanatory tooltip. An unknown value is not filled with the county population.
- Removed the unnecessary county-registration fetch for municipal treemaps. Added an invalidation guard so a delayed county sizing request cannot redraw a stale treemap after navigation or a subdivision change.
- Fixed a second reproduced overlap: a delayed return-to-national request could reveal a state silhouette behind a newly opened municipal treemap. Its completion and fade callbacks now check the current view before changing layers.

| State | Boundary units with a matched population figure |
|---|---:|
| Illinois | 1,691 / 1,694 |
| Michigan | 1,540 / 1,540 |
| New Jersey | 564 / 564 |
| New York | 1,012 / 1,012 |
| Pennsylvania | 2,572 / 2,572 |

The three unmatched Illinois units are Chapin-Concord, Lynnville-Markham and Meredosia precincts in Morgan County. They remain explicitly unsized. Some sourced units have an actual population of zero; their minimum-size tiles are labelled zero, not described as missing population.

Geography remains the existing Census county-subdivision map: Illinois includes townships/statistical precincts; NYC appears as five boroughs; and some cross-county cities appear as county portions. This is not a new overlapping incorporated-place layer. Philadelphia and NYC borough population were matched to exact published place-in-county identities, not allocated from a larger total.

Population data are cached locally in `data/municipal_population.json`; there are no Census network calls while clicking a map. Refresh them with:

```powershell
.venv/Scripts/python.exe -B -m ingestion.load_municipal_population
```

## Coverage and verification

This work **finds and documents results sources and implements sizing**. It does not claim that all newly found precinct files have already been imported, mapped, or certified for every race in all five states. The existing Clarity import was running at the start of this audit and its rows were preserved. The new Census download adds only population figures; no election votes were allocated or manufactured.

Further municipal result imports can use the existing strict loader after applying the relevant source adapter and official geography crosswalk:

```powershell
.venv/Scripts/python.exe -B -m ingestion.load_municipal_results normalized_results.csv --dry-run
```

Actual downloaded files, source probes, offline tests and browser evidence are under `output/audits/municipal_2026-11-09/`. Pre-edit source copies are under `output/backups/municipal_2026-11-09/`. No new API account, paid feed or model call is required by the treemap-sizing refresh.

Validation: **122 tests passed** across municipal imports/API behavior, sizing, map routes and event-loop responsiveness. The real-browser check exercised all five states, verified different proportional tile sizes and zero page errors, checked that municipal treemaps make no county-sizing request, and deliberately resolved an old national-map request after navigation to confirm it cannot overlay the new treemap. Screenshots were inspected. Ruff passed for the changed/new Python files.
