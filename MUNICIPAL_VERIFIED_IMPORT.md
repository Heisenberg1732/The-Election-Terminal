# Additional municipality results imported — November 18, 2026

Follow-up: House/legislative ordinals, statewide boards/courts and bare ballot-question headings have since been added. The updated import totals **7,164 records across 117 supported county/contest combinations**. See [the coverage and switching follow-up](MUNICIPAL_COVERAGE_AND_SWITCH_PERFORMANCE.md) for the final scope and measured latency. The figures below describe the initial import.

Imported **4,886 candidate/municipality records** across **367 additional municipalities in eight counties**, using the existing geographic and tree maps, hover tooltips and left-hand result cards. No application UI files, headline totals, race calls or candidate rosters were changed.

General-election map coverage (municipalities with at least one stored contest):

| State | Before | After | Counties added |
| --- | ---: | ---: | --- |
| Illinois | 76 | 120 | Sangamon, Lake |
| Michigan | 482 | 530 | Washtenaw, Hillsdale |
| New Jersey | 236 | 309 | Burlington, Ocean |
| Pennsylvania | 155 | 357 | Allegheny, York |

These counts do **not** establish complete coverage of every race in each municipality. Remaining areas without validated votes stay neutral.

## Source and accounting checks

- Official county-linked Clarity feeds: summary and detailed reporting-unit vectors reconcile candidate by candidate. Source contest totals must equal the sum of its choice totals, preventing double-counted write-in structures.
- Washtenaw: current official November 3, 2026 HTML precinct tables, with county footer totals checked. Includes federal/statewide races, available state legislative seats and statewide Proposals 2026-01/02.
- Hillsdale: official November 12 precinct PDF, checked for the correct election and all 26 reporting precincts. Each candidate's ballot-method counts reconcile to every Cast Votes footer before the final total is used once. Covers 22 mapped municipalities and eight races.
- Source precinct labels map to exact Census county-subdivision identities, keeping cities and townships separate. Expanded legal-type/geographic abbreviations are county-specific; no area/population allocation or nearest-place matching.
- Candidate display prefixes are stripped without altering the candidate's party. Two nickname aliases are supported by official identity evidence in `ingestion/municipal_verified_aliases.json`; race/state/date/district checks still apply.
- Named and aggregate write-ins remain in the denominator. An uncoded named write-in matching an existing ballot candidate is not added to that candidate's party-coded ballot line. A municipality is excluded if unrepresented choices could be its leader.
- An explicit zero-vote No Candidate placeholder is not a person. Nonzero placeholder votes reject the source.
- Masked source values exclude the affected municipality; no hidden count is inferred. Ocean's unallocated overseas units remain unassigned and are recorded in the per-contest audit. Countywide sums therefore include some votes that cannot be attributed to a municipality.
- Source reporting progress is preserved. Imports do not manufacture certification, winners or race calls. Existing providers' municipality rows are preserved.

## Evidence

Official source URLs and authorities: `ingestion/municipal_verified_sources.json`.

Source payloads: `data/municipal_verified_feeds/`.

Audit: `output/audits/municipal_verified_feeds/` contains `applied.json`, `coverage_after.json`, browser checks and screenshots. Before-import municipality rows are preserved under `output/backups/municipal_verified_*/municipal_rows_before.json`. The live database was never replaced.

Verification: **61 focused tests passed**; Ruff passed; live database validation found zero invalid imported rows. Real Chrome checks verified shading, hover/click result cards and the absence of precinct-view controls for all seven initial counties. Additional live API checks verified Hillsdale, Washtenaw ballot measures and Allegheny House results. No server restart was required.

## Re-run

```powershell
# Validate all configured sources without changing results.
.venv\Scripts\python.exe -B -u -m ingestion.municipal_verified_feeds

# Import validated sources; preserves other providers.
.venv\Scripts\python.exe -B -u -m ingestion.municipal_verified_feeds --apply

# Target a county, e.g. Hillsdale.
.venv\Scripts\python.exe -B -u -m ingestion.municipal_verified_feeds --county 26059 --apply
```

The weekly research task remains separate and read-only. Other researched PDFs/portals still require source-specific validation and parsing before their results can safely be imported.
