# Municipality contest coverage and subdivision switching

Updated November 18, 2026. Existing layout, colors, public APIs and geographic boundaries are preserved.

## Coverage

The eight researched county feeds now have **117 supported source contests validated and imported**, with no unmatched supported contest remaining in those feeds. This is **7,164 candidate/municipality records**, an increase of **2,278 records across 29 additional county/contest combinations** from the first import.

| County | Supported contests imported |
| --- | ---: |
| Sangamon, Illinois | 15 |
| Lake, Illinois | 23 |
| Allegheny, Pennsylvania | 26 |
| York, Pennsylvania | 11 |
| Burlington, New Jersey | 3 |
| Ocean, New Jersey | 3 |
| Washtenaw, Michigan | 21 |
| Hillsdale, Michigan | 15 |

The feeds include U.S. Senate, U.S. House, governor and other statewide executive offices, state legislative chambers, statewide ballot measures, and modeled statewide education/court contests where published. Local offices/questions absent from the application's race catalog are not relabeled as statewide contests.

Fixed confirmed omissions:

- Lake spells district numbers out, e.g. Fifth Congressional District or Fifty-First Representative District. Exact ordinal conversion now recognizes four House and thirteen legislative contests that were previously skipped.
- Lake's bilingual `No Candidate / No Candidato` placeholder is recognized only when its source votes are zero. Uncontested winners retain their actual votes; no fictitious opponent is created.
- Hillsdale prints `Proposal 2026-1` and `Proposal 2026-2` without a Vote For heading. Both questions now pass through the same ballot-method/footer reconciliation as candidate contests.
- Washtenaw/Hillsdale statewide education boards and Supreme Court contests are matched explicitly to their existing office and candidate roster. A Wayne State university governor is never mistaken for the state's governor.

These are November general-election source imports, **not a claim of complete statewide municipal coverage across every county, race or primary**. The existing primary imports remain available, with their remaining gaps. Missing or suppressed values remain unknown. Ocean's unallocated overseas units are not assigned to a municipality. No county/headline totals, calls or candidate rosters were changed.

Exact counts, office breakdowns and exclusions: `output/audits/municipal_all_races_latency_20261118/contest_coverage.json` and `output/audits/municipal_verified_feeds/applied.json`.

## Latency fixes

Baseline browser tests measured first county-to-municipality switches at **14,713 ms for Pennsylvania** and **19,246 ms for Michigan**. Repeated switches still paid for a whole-map snapshot, and the alternate data request started after the selected race's other reads finished.

- Begin municipality prefetch alongside the selected race rather than after county results, summaries and optional overlays finish.
- Prewarm state legislative municipality clips while the district's race list loads. Reuse its in-flight request instead of issuing a second request for the same data.
- Use the already validated district cache for subdivision-only switches. Forced live refreshes retain their explicit force path and fetch fresh data.
- Switching subdivisions no longer waits for an unrelated race-selection paint promise.
- Replace the whole-map navigation mask with a **160 ms crossfade of only the outgoing subdivision layer**. Its temporary SVG lives outside the broadcast map, so the remote stream does not transmit thousands of duplicate paths.
- Preserve the camera/projection. Cancel superseded transition copies, respect reduced-motion settings and retain the same handlers/result cards on the final map.

The job does not promise subsecond uncached network retrieval on an unavailable/slow connection. It prepares the alternate data during election loading so the subdivision button can render immediately once that race is displayed.

## Measured acceptance

On the running laptop, **all 24 final click-to-painted-frame checks passed the 1,000 ms target: 12.4–210.8 ms**. The crossfade completes another 160 ms after painting begins. Tested Pennsylvania, Michigan, Illinois and New Jersey statewide views, a federal House district, State Senate and State House districts, and a statewide ballot measure.

The tests also verified unchanged zoom/pan, real municipal results, rapid alternating clicks, removal of outgoing layers, reduced motion, and zero temporary transition paths inside the broadcast map. A separate legislative pass measured three districts at 36–183 ms. Initial legislative testing exposed a 1,318 ms case; sharing the in-flight request and preparing the clip addressed it before the final pass.

Evidence: `output/audits/municipal_all_races_latency_20261118/` contains baseline, intermediate and final browser measurements. `acceptance.json` is the final 24-case result; intermediate files are retained rather than presented as final results.

**78 focused tests passed**, Ruff passed and all three changed JavaScript files passed Node syntax checks. The live import report has no rejected rows; a database validation also checks candidate ownership and nonnegative votes/shares.

Reproduce against an already running app:

```powershell
.venv\Scripts\python.exe -B tests\browser\verify_municipal_switch.py
.venv\Scripts\python.exe -B -m pytest tests/test_municipal_verified_feeds.py tests/test_municipal_expansion.py tests/test_clarity_municipal.py tests/test_municipal_results.py tests/test_election_loading.py -q
```

Before-change files and targeted municipality rows are retained under `output/backups/municipal_all_races_latency_20261118T193003Z/` and `output/backups/municipal_verified_*/`. No server restart was needed; refresh an existing browser tab to load the new JavaScript.
