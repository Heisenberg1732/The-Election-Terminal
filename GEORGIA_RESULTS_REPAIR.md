# Georgia results repair — November 11, 2026

Implemented without changing the UI design. Scope: 2026 U.S. Senate, U.S. House, governor, lieutenant governor, attorney general, secretary of state, other statewide elected offices, both legislative chambers, and statewide constitutional amendments. County/municipal offices and judicial contests are outside this repair's scope.

## Data sources and verified coverage

Primary source: [Georgia Secretary of State public results](https://results.sos.ga.gov/results/public/Georgia/elections/11032026GeneralAndSpecialElection).

The public portal exposes ordinary HTTPS JSON, with no paid API account:

* `https://results.sos.ga.gov/results/public/api/jurisdictions/Georgia` — real election IDs and dates.
* `/elections/Georgia/{election_id}/data` under that API base — contest identities, complete candidate rosters and statewide/district totals.
* `/elections/Georgia/{election_id}/data/ballot-item/{contest_id}` — actual county returns for that contest. District contests use the counties intersecting that district, not all 159 counties.

The discovery/import covered **746 contests across 12 election dates**, including primaries, primary runoffs, specials and special runoffs. A certified PSC recount is selected only for the contest actually recounted. The initial database contained 613 Georgia races; 136 missing contests were added. Three obsolete amendment placeholders remain preserved as aliases to the three official numbered amendments, rather than appearing as separate missing-data contests.

November 3 coverage: **264 contests** — Senate, governor and nine other statewide candidate contests; 14 U.S. House districts; 56 state Senate districts; 180 state House districts; and three amendments. Statewide contests have returns for all 159 counties. In total the import covers **9,549 contest/county combinations**. No totals were allocated or estimated to manufacture local coverage.

Captured returns, import checkpoints, source URLs/body hashes and validation output are under `output/audits/georgia_2026-11-11/`. `validation.json` compares every imported contest's selected current statewide and county votes against the captured official source, including county-to-statewide reconciliation. Final validation: 746 applied, zero discrepancies. `current_source_check.json` independently confirms that the current general-election source still has the same contest totals and publication timestamp as the imported data.

## Calls and finality

Of the 264 November 3 contests, **263 have accepted calls** with one accepted winner per contest. House District 151 is correctly left without an outright winner: Mike Cheokas has 9,403 of 19,637 votes (47.88%), and faces Ethan Wolfe in the December 1 runoff. A previous MATH_CLINCHED call was removed; the Republican state House bar no longer awards that unresolved seat. Existing arithmetic calls must pass the current majority rules again, rather than being preserved solely because the same candidate still leads.

All 25 federal/statewide candidate calls are corroborated with the unique current official leader. District 103's 35-vote Chris Luchey lead has an explicit [AJC published outcome](https://www.ajc.com/politics/2026/11/georgia-house-of-representatives-unlikely-democrat-upsets/) and is recorded as NETWORK_PROJECTION, not an arithmetic clinch; the race is recount-eligible. Published projections are **not certification**. Verified call evidence lives in `ingestion/georgia_results_review.json`; NBC's raw public responses are archived separately.

Sources for the additional calls include the existing date/state/office/roster-validated [NBC public results feed](https://www.nbcnews.com/firecracker/api/v2/state-results/2026-elections/georgia-us-house-district-1-results), the [AJC statewide results reporting](https://www.ajc.com/politics/2026/11/democrats-sweep-georgia-statewide-offices/), [AJC election-night reporting](https://www.ajc.com/politics/2026/10/midterm-elections-live-updates/), and [UGA Grady Newsource](https://gradynewsource.uga.edu/record-voting-nets-democratic-wins-in-biggest-statewide-midterm-races-for-election-2026/). The PSC reporting is also indexed on [this AJC live-update entry](https://www.ajc.com/politics/2026/10/midterm-elections-live-updates/?post=12769814).

The general source was published at **2026-11-10 22:30:12 UTC** and still explicitly says `isOfficialResults: false`. A county or precinct reporting percentage of 100% is not treated as state certification. The Georgia November 3 candidate contests also retain the majority/runoff requirement; the official [SOS calendar](https://sos.ga.gov/2026-elections-calendar-summary) places the general runoff on December 1.

One additional historical first-round special contest remains LIVE: March 10, U.S. House District 14 (race 1909). Its source is not marked official and no candidate has an outright majority. An outright winner was not invented for that first round; the later April 7 runoff is separately recorded with official results. Older anonymous rows had been marked final despite containing smaller, superseded totals; the reviewed official batch now takes precedence without deleting those records or falsely promoting the official source to certified.

## Repairs

* Enabled Georgia legislative-primary ingestion and exact primary-party separation.
* Added explicit title mappings for agriculture, insurance, labor, school superintendent and both PSC offices.
* Used complete official rosters, with reviewed name aliases and rejection of ambiguous or incomplete mappings. Duplicate historical identities/results remain preserved, while current results, previews, legislative shading and seat summaries use the authoritative roster.
* Removed ballot party/incumbency annotations from matched candidate display names. Read party affiliation from explicit official fields or explicit ballot suffixes; do not infer an undisclosed party.
* Added a resumable, dry-run-first importer. Downloading occurs before write transactions; writes use the existing snapshot and calling pipeline, with a consistent SQLite backup, checkpoints, network retries and Windows atomic-replacement retries.
* Kept official general-election batches intact through the fast-results wrapper, carrying a verified secondary call only when its winner agrees with the current official leader. Official corrections can decrease totals. A below-majority Georgia first round cannot award an outright winner even after its totals are marked official; unchanged batches clear a superseded winner flag rather than preserving it indefinitely.
* Preserved bookmark/results access to the old amendment IDs through aliases, while excluding duplicates from active lists and national summaries.
* Moved large Enhanced Voting JSON decoding off the web event loop and reused the existing short-lived request deduplication for contest detail.

## Maintenance and verification

The ordinary live provider continues fetching public official returns. The importer is a repair/recovery tool, not a replacement for live polling:

```
.venv/Scripts/python.exe -B -m ingestion.backfill_georgia_results
.venv/Scripts/python.exe -B -m ingestion.backfill_georgia_results --apply --refresh
```

`--refresh` fetches fresh event totals **and county details**; omit it only when intentionally resuming the captured import. The default command is a read-only dry run. `--general-only` and repeated `--race-id` support targeted recovery. `--reuse-backup` is only for an explicitly named, already-created pre-import backup. Keep the captured source and backup when investigating a correction.

Verification: 351 provider, calling, map, legislative-ingestion, secondary-source and seat-summary regression tests passed; the final runoff/live-updater suite passed **79 tests**, including **13 focused Georgia tests**; 17 browser regression tests passed for broadcast pointer/scroll, pen hover, assistant audio and voice navigation. The focused cases include the three-candidate majority requirement before and after certification, clearing stale winner flags on unchanged batches, current-source selection, name/party annotations and recount safeguards. Ruff checks passed on the new modules and edited provider files. Five older legislature tests in the broader exploratory run assume elections have not happened or results are absent; they fail against the populated post-election production database and were not rewritten to conceal those assumptions.

Remaining limits: no claim of state certification before the official flag changes, no invented town/precinct results, and no automatic winner for a first round that requires a runoff. County rows for district contests represent that district's own vote in each county, not the county's entire electorate.
