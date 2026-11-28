# State legislative live results rollout
Checked 2026-11-04T08:22:42.339241+00:00 (UTC). Running server: port 8000.
**Actual recorded coverage: 3,434 of 5,641 loaded November 3, 2026 general-election legislative contests have positive racewide vote snapshots, up from 1,806 before this work.** This is a database observation, not a claim that every election or ballot has been covered. Multi-member contests count once, not once per seat.
## Implemented and deployed
- Added reviewed official feeds for **Indiana (125 bound contests, 119 with votes), Texas (151 bound and reporting), and Maryland (118 bound and reporting)**: 394 bindings and 388 positive contests across the new official feeds. No new candidate rows were needed; explicit ballot-name aliases preserve existing IDs, photos and party settings. Existing source bindings and historical observations remain.
- Indiana: [official reporting portal](https://enr.indianavoters.in.gov/site/index.html); versioned `settings.json`, State Senator category 1018 and State Representative category 1040. Native county results are summed once and checked against the published district summary before acceptance. The six zero-count contests create no artificial counted batch.
- Texas: [official SOS export](https://electionresults.sos.state.tx.us/results.html). Accept complete district tables only. The public response currently stops partway through House District 137; House District 84 also lacks a usable complete count in this export. Those 15 districts are not claimed covered by this source. The export has no county rows/links; the separate interactive portal returned HTTP 403. No Texas district totals are allocated to counties.
- Maryland: [official results](https://results.elections.maryland.gov/), with the linked [State Senator](https://elections.maryland.gov/elections/2026/General_results/gen_results_2026_5.html), [House of Delegates](https://elections.maryland.gov/elections/2026/General_results/gen_results_2026_6.html) and all 24 official county-jurisdiction pages. Cross-county districts retain their actual county records. Baltimore City remains distinct from Baltimore County. Multi-member districts retain the existing multi-seat call rules.
- Added a separate legislative polling lane. Recent legislative generals no longer wait behind old primaries. Alaska legacy State House races retain their existing fast-lane official adapter. Federal/statewide, legislative and historical/background scopes are disjoint.
- Legislative Civic API collection now uses individually validated district detail caches directly, avoiding slow state-search partitions. Viewed races retain the highest request priority; legislative detail has its own queue ahead of normal warmup. The shared five-request-per-second rate limit and HTTP 429 backoff remain. Valid national totals survive a quarantined local-detail payload. Test data, disputed contests, changed identities and changed rosters remain rejected.
- Fixed a verified data-display bug: legislative districts no longer inherit a whole-state historical turnout baseline. Unknown votes remaining stay unknown. Source progress alone no longer produces a contradictory mathematically-clinched display label. Official publication times are normalized to UTC. Existing original official rows from this rollout had only their publication timestamps corrected; vote counts were preserved.
- No frontend HTML, CSS or JavaScript changed. Map/result formats, interactions and styling remain in place. Calls are not certification and collection continues under the existing post-call rules.
## Scheduling and measured behavior
- Legislative lane target: 30 seconds between cycle starts, subject to actual cycle duration. Indiana/Texas bulk source cache: 90 seconds; Maryland: 10 minutes, matching its published update cadence. These are polling/cache intervals, not guarantees of end-to-end delivery. Civic details are queued and rate limited; a full national sweep takes longer than one refresh interval.
- Latest observed `legislative` cycle: `{'last_success': '2026-11-04T08:22:22.654723+00:00', 'cycle_seconds': 31.797, 'target_interval_seconds': 30.0}`.
- Latest observed `background` cycle: `{'last_success': '2026-11-04T08:22:04.341089+00:00', 'cycle_seconds': 75.75, 'target_interval_seconds': 30.0}`.
- Latest observed `fast` cycle: `{'last_success': '2026-11-04T08:22:30.701831+00:00', 'cycle_seconds': 47.64, 'target_interval_seconds': 5.0}`.

## Verification
- **264 focused tests passed** across official source parsing, legislative collection, polling lanes, result providers, turnout, result API summaries and clinch-basis guards. Ruff checks passed for the new provider, importer and source-contract tests.
- Replayed current public documents against disposable database copies before production imports; final import reported zero rejected contest mappings and zero added candidates. Database backups were made before both deployments.
- Live API checks returned HTTP 200 and actual candidate totals for Texas HD1 and Maryland Senate District 1. Texas no longer reported roughly 7.9 million votes remaining for HD1. Native county map checks confirmed one reporting county for Indiana HD1 and three reporting counties for Maryland Senate District 1.
- Five tests in the older `test_state_legislative.py` file failed because they directly depend on the production database still having no results/upcoming elections (Idaho, Kansas, Alaska, Ohio and Maryland). Those assumptions are obsolete on election night; these failures were recorded, not relabeled passes. The focused 264-test suite uses the relevant source and behavior guards.
## Remaining gaps and source limitations
- Nationwide coverage remains incomplete. Missing numeric counts may mean unreported/uncontested ballots, a provider gap, a blocked site or a quarantined payload; none are silently converted to zero. The exact current contest list is in `output/audits/state_legislative_2026-11-04/remaining_no_positive_votes.json`.
- Pennsylvania sample detail was explicitly `test_data: true` and is excluded despite carrying numeric votes. Its official page returned an Imperva challenge. New York official HTML returned HTTP 403/Cloudflare. Kentucky official live page returned HTTP 403; the checked secondary legislative dashboard reused Civic and supplied no missing numeric coverage. Minnesota media-export access returned a Radware CAPTCHA. No security controls were disabled or bypassed.
- Entire chamber gaps are visible in the table below; highest remaining coverage gaps include Pennsylvania, New York, Vermont, South Carolina, Wyoming, Nevada, North Dakota and Kentucky Senate. Existing automatic collection will retry legitimate feeds, but blocked/test-data sources need a verified alternative before numeric coverage can be claimed.
- This inventory measures loaded Nov3 legislative general contests. D.C. council and statewide/federal contests use their existing separate office categories. States with no loaded Nov3 legislative general contest are listed as such, without claiming a complete statewide election inventory.
## Coverage snapshot by state
| State | Loaded contests | With votes before | With votes now | With native local votes | Still without positive totals |
|---|---:|---:|---:|---:|---:|
| AK | 50 | 49 | 50 | 10 | 0 |
| AL | 140 | 43 | 52 | 0 | 88 |
| AR | 118 | 114 | 118 | 118 | 0 |
| AZ | 60 | 58 | 59 | 59 | 1 |
| CA | 100 | 96 | 100 | 100 | 0 |
| CO | 86 | 85 | 86 | 86 | 0 |
| CT | 187 | 152 | 176 | 176 | 11 |
| DC | 0 | ? | ? | ? | No loaded Nov3 legislative general contest |
| DE | 52 | 52 | 52 | 52 | 0 |
| FL | 113 | 59 | 59 | 59 | 54 |
| GA | 236 | 234 | 234 | 234 | 2 |
| HI | 37 | 37 | 37 | 0 | 0 |
| IA | 125 | 87 | 90 | 0 | 35 |
| ID | 105 | 100 | 105 | 105 | 0 |
| IL | 157 | 70 | 75 | 0 | 82 |
| IN | 125 | 0 | 119 | 119 | 6 |
| KS | 127 | 87 | 88 | 0 | 39 |
| KY | 119 | 0 | 6 | 6 | 113 |
| LA | 1 | 1 | 1 | 1 | 0 |
| MA | 200 | 53 | 54 | 0 | 146 |
| MD | 118 | 3 | 118 | 118 | 0 |
| ME | 186 | 37 | 143 | 134 | 43 |
| MI | 148 | 3 | 106 | 99 | 42 |
| MN | 201 | 3 | 196 | 196 | 5 |
| MO | 180 | 11 | 145 | 0 | 35 |
| MS | 2 | 0 | 2 | 0 | 0 |
| MT | 125 | 0 | 60 | 60 | 65 |
| NC | 170 | 170 | 170 | 170 | 0 |
| ND | 51 | 0 | 0 | 0 | 51 |
| NE | 25 | 1 | 25 | 25 | 0 |
| NH | 227 | 2 | 23 | 23 | 204 |
| NJ | 0 | ? | ? | ? | No loaded Nov3 legislative general contest |
| NM | 71 | 0 | 60 | 47 | 11 |
| NV | 53 | 0 | 0 | 0 | 53 |
| NY | 213 | 0 | 0 | 0 | 213 |
| OH | 116 | 12 | 115 | 115 | 1 |
| OK | 70 | 0 | 70 | 0 | 0 |
| OR | 75 | 1 | 75 | 75 | 0 |
| PA | 228 | 0 | 0 | 0 | 228 |
| RI | 113 | 4 | 113 | 113 | 0 |
| SC | 125 | 0 | 0 | 0 | 125 |
| SD | 72 | 5 | 6 | 6 | 66 |
| TN | 116 | 10 | 10 | 0 | 106 |
| TX | 166 | 0 | 151 | 0 | 15 |
| UT | 90 | 44 | 44 | 44 | 46 |
| VA | 1 | 0 | 0 | 0 | 1 |
| VT | 125 | 0 | 0 | 0 | 125 |
| WA | 122 | 122 | 122 | 122 | 0 |
| WI | 116 | 1 | 96 | 3 | 20 |
| WV | 119 | 0 | 23 | 23 | 96 |
| WY | 79 | 0 | 0 | 0 | 79 |

## Files and recovery
- Provider: `app/services/official_legislative.py`; importer: `ingestion/load_official_legislative.py`; reviewed identities: `ingestion/official_legislative_bindings.json` and `ingestion/official_legislative_aliases.json`.
- Existing collector changes: `app/services/live_updater.py`, `app/services/us_general_results.py`, `app/services/results_provider.py`. Display calculation changes: `app/services/turnout_service.py`, `app/api/routes_map.py`.
- Evidence, source documents, replay/import reports and live API responses: `output/audits/state_legislative_2026-11-04/`. Backups: `output/backups/legislative_*`, including `legislative_final_20261104T081815Z/election.db`.
- The active server retains normal background services. Its controlled deployment wrapper suppresses only the separate coding-agent boot check. All collection runs in ordinary Python; no LLM calls or paid results subscription were added.
- For rollback, disable the new provider/legislative lane code selectively and keep the live database. Do not restore an older full database over newer election-night counts.
