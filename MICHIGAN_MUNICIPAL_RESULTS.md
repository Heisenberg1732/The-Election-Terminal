# Michigan municipality results: implemented coverage

Checked November 9, 2026, Eastern time. Public county sources only; no paid service or AI calls.

The program now has **9,466 newly imported candidate/municipality rows across 238 existing races**, in addition to the earlier 573 Michigan municipal rows. These are real precinct counts, not allocations of county totals by population or area. Existing statewide/county results, candidate rosters and election calls were not changed.

## Coverage verified in the running program

| County | General election | Primary election |
|---|---|---|
| Wayne | 43 cities/townships in Senate, governor, statewide measures and other matched contests | Official 965-page PDF located; parser not implemented |
| Oakland | 52 cities/townships in statewide contests, plus matched district contests | Available; a few ambiguous candidate matches remain excluded |
| Macomb | 24 cities/townships in statewide contests, plus matched district contests | Available; a few ambiguous candidate matches remain excluded |
| Kent | 30 cities/townships in statewide contests, plus matched district contests | Official public API explicitly disables precinct results; PDF adapter still needed |
| Ottawa | 23 cities/townships in statewide contests, plus matched district contests | Available for matched contests |
| Grand Traverse | 14 cities/townships in statewide contests, plus matched district contests | Available for matched contests |
| Roscommon | 11 townships in statewide contests, plus matched district contests | Available for matched contests |
| Genesee | General-election source not integrated in this change | 28 cities/townships in Senate primaries; other matched contests also imported |

The live Senate, governor and both statewide-measure APIs each returned **197 municipalities** with general-election results. Both Senate primaries returned **152 municipalities**. A municipality count for one contest does not establish coverage for every other contest. Matching state legislative precinct returns are stored, but this change does not add new municipal controls to the existing legislative UI.

**This is partial Michigan coverage, not all 83 counties.** Remaining counties stay unshaded where no genuine municipal results have been imported. All imported rows are conservatively marked unofficial: precincts reporting is not certification, and an election-night-complete file does not establish that all later ballots have been counted.

## Sources and matching

- [Wayne County general results](https://www.waynecountymi.gov/Government/Elected-Officials/Clerk/Elections/Election-Results-Candidates/November-3rd-2026-General-Election): both complementary XLSX files are required; the main workbook excludes Belleville, Sumpter and Van Buren. Detroit's separately labelled counting boards are included exactly once.
- [Oakland County elections](https://elections.oaklandcountymi.gov/government/clerk-register-of-deeds/elections-voting): follow the county's published primary link and current general-election redirect. An empty Clarity election directory is not evidence that no results exist.
- [Macomb County elections](https://www.macombgov.org/departments/clerk-register-deeds/elections): official detailed-results link supplies the general event; the existing verified primary event is also used.
- [Kent County results directory](https://www.kentcountymi.gov/335/Election-Results): official Enhanced Voting links for both stages. General precinct option IDs/counts and vote-mode sums reconcile with county summaries; primary precinct access is unavailable in that API.
- [Grand Traverse County elections](https://gtcountymi.gov/256/Elections), [Roscommon County elections](https://www.roscommoncounty.net/247/Elections), and existing verified Ottawa/Genesee Clarity events.

Exact event IDs, dates, URLs and reviewed municipal aliases are in `data/michigan_municipal_sources.json`. Oakland's untyped Novi, Southfield and Royal Oak labels are tied to the cities using official municipal ballots/results and the state's canvassing documentation; their namesake townships remain separate. There is no fuzzy geographic assignment.

Each choice's precinct sum must equal its county summary. Wayne's candidate sums must also equal Total Votes; voting-mode sums and both county footer rows are checked. Mode rows and Total rows are never added together. Mismatched totals, duplicate precincts, unknown municipality names or ambiguous races are rejected and recorded. Candidate matching requires the same election date, stage, office, district and primary party. Minor choices not in the program stay in the denominator; an unmapped leading choice prevents misleading shading.

The municipal API now selects one complete latest source batch per municipality, avoiding stale candidate IDs from older imports. Previous source rows remain available for audit. Geographic shading, hover details and the existing proportional treemap share these municipal results; UI styling is unchanged.

## Refresh and operations

`app/services/michigan_municipal_updater.py` runs the importer in a separate, lower-priority process. During the configured November 3–5 counting window it checks every minute; during canvassing it checks hourly, and after 45 days daily. This is the program's checking cadence, not a promise that counties publish that often. No page request downloads or parses a workbook.

Workbook conditional requests/content hashes and Clarity publication versions avoid re-importing unchanged feeds. A kernel-owned lock prevents overlapping writers. Download/validation failures retain previously accepted results. Changes notify open municipal maps through the existing WebSocket. The background job appears as `michigan_municipal` in `/api/ops/jobs`.

Manual refresh and validation:

```powershell
.venv/Scripts/python.exe -B -m ingestion.michigan_municipal --dry-run
.venv/Scripts/python.exe -B -m ingestion.michigan_municipal
# Re-evaluate unchanged source data after a reviewed roster/crosswalk correction:
.venv/Scripts/python.exe -B -m ingestion.michigan_municipal --force
```

`data/michigan_municipal_report.json` records source status, per-contest coverage, unmatched choices and rejected contests. `--county Wayne` can narrow a run; `--dry-run` never changes results or successful-import checkpoints.

## Validation and remaining work

153 tests passed across municipal ingestion/API, spreadsheet and precinct reconciliation, worker scheduling, map routes and event-loop responsiveness. Ruff passed. A real Chrome check verified 197 shaded municipality features, Detroit's candidate breakdown, 1,540 proportional treemap tiles and zero JavaScript errors. A second automatic refresh imported zero additional rows and reported the background job healthy. Evidence and screenshots: `output/audits/mi_municipal_import_2026-11-09/`.

Next coverage work: Wayne primary PDF; Kent primary public PDF; Genesee general; the other 75 counties; and the specifically reported ambiguous candidate matches. Add public adapters/crosswalks and run reconciliation before enabling a source. Do not substitute county, registration, population or historical votes for missing municipal returns.

Pre-import Michigan municipal rows are backed up in `output/backups/mi_municipal_import_2026-11-09/michigan_municipal_rows_before.json`. This change does not copy NBC's internal television feed or claim to match its coverage or reporting speed.
