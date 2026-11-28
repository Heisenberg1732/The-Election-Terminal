# U.S. election scraper readiness audit — November 2, 2026

**Verdict: the program is not ready to provide complete live coverage of all 50 states and the District of Columbia on November 3.** A registry entry, reachable results website, running background job, or working primary scraper does not establish general-election readiness. No jurisdiction passed an end-to-end, all-applicable-offices readiness check in this audit.

This audit inspected the provider factory, adapters, loaded contests and candidates, scheduler, results writer, geographic handling, source discovery, tests, and running service health. It made bounded read-only requests to public election sources. It did **not** change application code, election data, configuration, or UI. The new scripts and evidence in this audit are separate diagnostic artifacts. Existing unrelated workspace changes were preserved.

Evidence was collected November 2, 2026, approximately 17:54–18:09 UTC. Polls have not yet closed for the November 3 election. Actual election-night delivery, batch freshness, final geographic reconciliation, and source-to-screen latency therefore remain unverified. The findings below distinguish observed payloads, reproducible code defects, and risks requiring further testing.

## 1. Measured baseline

| Check | Observed result | Interpretation |
|---|---:|---|
| Jurisdictions inventoried | 51 | All states plus D.C.; not territories |
| Loaded November 3 GENERAL contests | 2,203 | Database inventory, not an official completeness certification |
| Loaded contests with any structural general-election route | 235 | Only GA, NC, OK, UT, VA, WA have any potentially usable office routes; includes unverified sources |
| Jurisdictions with no structurally usable general route | 45 | Includes CT and RI, whose enabled flags conflict with primary-only selectors/guards |
| November 3 contests with no active candidates | 40 | AK 36, AZ 1, D.C. 1, NH 2 |
| Loaded legislative contests | 1,508 in 26 jurisdictions | Includes legacy Alaska STATE_HOUSE; incomplete nationwide inventory |
| Loaded ballot-measure contests | 125 in 34 jurisdictions | Coverage must be compared with official ballots, not inferred from this count |
| Loaded OTHER_STATEWIDE contests | 0 | Niche statewide races are not represented by a complete inventory |
| Jurisdictions with configured November 3 poll-close rows | 51 | Presence checked; every timestamp was not independently reverified here |
| Official discovery-page probes | 38 HTTP 200; 10 HTTP 403; 1 HTTP 404; 2 network failures | Landing-page reachability only; HTTP 200 can even be a soft error page |
| Focused scraper/update tests | 544 passed, 3 failed; 48.85 seconds | Failures concern source-registry expectations; not three parser failures |
| Same-payload concurrent-fetch experiment | EV 20 downloads; NC 1 download, for 20 concurrent callers | Isolated mock-transport experiment, not a real network-speed benchmark |

Only 235/2,203 loaded contests have structural routes in the code under review; the other **1,968 do not**. Even the 235 must not be labeled ready: Georgia's configured discovery endpoint did not list a dated general election, Oklahoma candidate races are blocked, and candidate matching affects several otherwise reachable feeds.

Detailed machine-readable evidence:

- [51-jurisdiction inventory](output/audits/us_scrapers_2026-11-02/inventory.json)
- [612-row state × office matrix](output/audits/us_scrapers_2026-11-02/coverage_matrix.csv)
- [51 discovery-page probes](output/audits/us_scrapers_2026-11-02/discovery_probes.json)
- [Dated general-feed preflight](output/audits/us_scrapers_2026-11-02/general_feed_checks.json)
- [Candidate-name comparison](output/audits/us_scrapers_2026-11-02/candidate_mapping_check.json)
- [Isolated defect reproductions](output/audits/us_scrapers_2026-11-02/isolated_regressions.json)
- [Independent legislative inventory comparison](output/audits/us_scrapers_2026-11-02/legislative_inventory_comparison.csv)
- [Additional authority portals and legislative source](output/audits/us_scrapers_2026-11-02/extra_source_checks.json)
- [Concurrency experiment](output/audits/us_scrapers_2026-11-02/singleflight_check.json)
- [Runtime job health](output/audits/us_scrapers_2026-11-02/runtime_jobs.json) and [live metrics](output/audits/us_scrapers_2026-11-02/runtime_live.json)
- [Test results and reproduction commands](output/audits/us_scrapers_2026-11-02/test_results.json)

## 2. Architecture and actual ingestion path

`app/main.py:25` starts the live-results loop; `app/main.py:43` imports source discovery. The running service showed both jobs present with no reported last error; live-results reported successful cycles. A successful cycle does not prove every race was fetched.

The normal path is:

1. `results_provider.get_results_provider()` builds a 19-provider composite (`app/services/results_provider.py:2981`).
2. `live_updater` selects eligible races using poll-close/date/status and legislative-capability filters (`app/services/live_updater.py:193`, `:486`).
3. The composite skips providers without `GENERAL_ELECTION_READY` for GENERAL races (`results_provider.py:2958`).
4. Each adapter selects a source election and matches an office/district, then returns candidate/locality records.
5. `_write_matched_snapshots` resolves candidate names, deduplicates snapshots, and writes matched rows (`live_updater.py:282`).
6. Existing calling, data-generation, and broadcast paths consume those snapshots. Reachability does not test those downstream results.

Only North Carolina declares legislative polling capability (`app/services/ncsbe_client.py:173`). Other loaded legislative races are excluded from normal legislative sweeps even when their state's website happens to expose those contests.

The national House/Senate balance updaters refresh chamber context; they are not substitutes for race-by-race county/district result ingestion. `nbc_call_service.py:25` supplies corroborating votes to the calling service; it is not a nationwide replacement results provider. AP support is a stub (`results_provider.py:133`), not a working free fallback. No AP key was present in the audit process; no paid API was used.

Useful existing protections should be retained: general-election opt-in, date checks where present, bounded fetch concurrency, snapshot deduplication, logged downward vote corrections, real reporting-basis metadata, and North Carolina's locked, cached bulk-file fetch and off-thread parsing. Do not remove these controls merely to make unsupported races appear active.

## 3. Findings ranked by impact

Effort is relative: S = isolated module and regressions; M = several components plus replay; L = many jurisdictions or inventory/adapter work. These are scope estimates, not promises about time.

| ID | Priority | Finding / expected impact | Evidence / confidence | Effort |
|---|---|---|---|---|
| F1 | P0 | Nationwide general-election routing is largely absent; 1,968 loaded contests have no structural route | Code + read-only DB, high | L |
| F2 | P0 | Candidate name mismatches drop records even from reachable official feeds | Actual source names + exact-match writer, high | M |
| F3 | P0 | Unknown-date and test-environment EV payloads can be accepted for a GENERAL race | Two isolated reproductions, high; no demonstrated live contamination | S–M |
| F4 | P1 | CT, RI, OK claim general support but reject normal general candidate races | Isolated reproduction and source, high | M |
| F5 | P1 | Legislative inventories and polling scope are incomplete; numerous whole states absent | DB + independent chamber schedule, high | L |
| F6 | P1 | Ballot measures and niche statewide offices lack comprehensive matching/inventory | Loaded types + matchers, high | L |
| F7 | P1 | Called-race updates can stop on county participation rather than completed counting | Isolated reproduction, high | S–M |
| F8 | P1 | County/town/district detail has not been validated for every applicable contest | Only sampled public details verified, high confidence in verification gap | L |
| F9 | P1 | Concurrent requests duplicate shared EV payload downloads | 20-caller mock experiment, high | S–M |
| F10 | P1 | Discovery stops before election-night sources can appear; does not activate adapters | Source-watch control flow, high | M |
| F11 | P1 | Coverage indicators and fallback handling can obscure unsupported races or source failures | Code inspection, high | M |
| F12 | P2 | Three registry tests fail; expectations lag current RI registry status | Executed tests, high | S |

### F1 — Missing general-election routes

`results_provider.py:2974` marks a small set of providers general-ready, while the composite skips every other adapter for general races. The bespoke AK, CA, DE, FL, KS, MA, MI, NH, WY adapters and generic Clarity/SC paths remain general-disabled. Most remaining states have no applicable configured general adapter at all. This safety gate is reasonable; the missing implementation behind it is the readiness problem.

Do **not** flip every flag to true. Several adapters contain primary-only party checks, historical IDs, restricted office vocabularies, or source assumptions. A dated general source, contest map, candidate map, geographic reconciliation, and replay must pass first. Georgia's 19 potentially routable loaded contests are not operational evidence: its checked jurisdiction listing had no dated November general event.

### F2 — Confirmed candidate identity mismatch

`live_updater.py:314–328` uses the exact source candidate string as a lookup into `{candidate.name: candidate}` and skips misses. EV passes raw choice names (`results_provider.py:653`); NC passes raw choice names (`ncsbe_client.py:138`). Comparison against archived, real November source choices found:

| Source | Loaded contests matched to source contests | Contests with ≥1 stored active name missing from exact source names | Contests with zero exact candidate matches |
|---|---:|---:|---:|
| NC | 188 | 80 | 20 |
| VA | 12 | 10 | 4 |
| UT | 4 | 4 | 4 |
| WA | 10 | 0 | 0 |

Examples: `Rob Wittman` versus `Robert J. "Rob" Wittman`; `Jen Kiggans` versus `Jen A. Kiggans`; `Ben McAdams` versus `BEN MCADAMS`; `Deborah Ross` versus `Deborah K. Ross`. Some other differences are incomplete or changed rosters, not merely punctuation. Washington's stored active names match, but three contests include additional non-write-in source choices requiring roster review.

Extra write-in entries alone were **not** counted as missing stored candidates in the table. These are preflight mismatches, not measured loss of nonzero November votes. Once the feeds count, exact-name misses will be skipped unless corrected.

Fix with source election/contest/choice IDs and a reviewed alias crosswalk. Normalize benign case/spacing, but never merge candidates using surname alone. Resolve genuine roster differences against official ballots. Block automated calls if substantive candidates or choice totals remain unmapped; preserve unknown votes in a review/quarantine record rather than silently excluding them from denominators.

### F3 — Election identity validation fails open

`results_provider.py:632–646` catches metadata failures, sets the date to unknown, then continues to fetch a configured contest. It only skips a **known** wrong date. It also does not require `isProduction=true`; `enhanced_voting_client.py:156` returns a date, not an environment verdict.

Isolated mock-transport reproductions showed (a) a metadata HTTP 503 followed by readable primary contests returning a candidate record for a GENERAL race, and (b) a dated test/non-production election returning a candidate record. This does not prove either happened in the live database. It establishes a safety defect, especially where older primary configurations coexist with the general election, as in VA/WA.

Require positive evidence of source date, stage, jurisdiction, and production environment before publishing. Retain previously verified metadata for an immutable source identity during a transient outage; never treat missing metadata as permission to switch stages. Do not equate `isOfficial=false` with a test environment: production unofficial election-night results are legitimate.

### F4 — Enabled providers still refuse generals

- **CT:** `connecticut_client.py:72–87` accepts only DEM/REP named primaries. The public [election listing](https://ctemspublic.pcctg.net/ng-app/data/Elections.json) already lists ID **108**, `11/03/2026 -- November 2026 State Election`, but the current selector cannot choose it for party=None. The office mapper (`:115`) also excludes legislative offices and measures.
- **RI:** `results_provider.py:2214` immediately returns None without `race.party`. Every loaded November general race has party=None. The dated production feed exists; enabling its provider flag did not remove the primary restriction.
- **OK:** `results_provider.py:1851` rejects party=None except for measures. Its supported candidate-office prefixes are also narrower than the user-requested office list.

All three behaviors were reproduced without production writes. Correct selection must follow election type/date, not a requirement that a general race carry a primary party. Keep party filtering for actual partisan primaries.

### F5 — Legislative inventory and scheduler coverage

The DB has 1,508 legislative contest records across 26 jurisdictions, and only NC is eligible for regular legislative ingestion. Independently, NCSL lists regular 2026 legislative elections in 46 states and 88 chambers. Its baseline excludes special elections. Seat counts and contest counts differ in multimember districts; subtracting 1,508 contests from the national seat count would be misleading. [NCSL 2026 chamber schedule](https://www.ncsl.org/elections-and-campaigns/2026-legislative-races-by-state-and-chamber)

Twenty states with regular legislative elections have **no November legislative contest records at all**: AZ, CO, DE, HI, ID, KS, ME, MA, MN, MO, MT, NV, NH, NM, NY, ND, OK, SC, VT, WY. Several of the other 26 states have only a subset. Examples: AL lower chamber has 50 loaded contests versus 105 regular seats; GA has 5 lower/1 upper records; PA has 2 lower records; RI has 14 lower/1 upper records. The independent comparison CSV provides the full chamber baseline; official ballots remain the authority for district/seat enumeration.

AK's lower chamber uses legacy `STATE_HOUSE`; its upper contests are absent. Nebraska must remain unicameral. Do not fabricate separate contests for each seat in a multi-seat election. Include uncontested races with real votes when published; a missing candidate roster or zero value must not be mistaken for an uncontested-race exemption.

LA, MS, NJ, VA have no regularly scheduled legislative chambers in the NCSL baseline, but special elections still need separate checks. The inspected VA general feed includes **House of Delegates district 20**, which is absent from the loaded November legislative inventory. Therefore even an off-year chamber needs source-to-ballot reconciliation.

### F6 — Measures, executive offices, and D.C.

The shared EV office keyword table (`enhanced_voting_client.py:224–231`) supports six federal/executive types, not measures, state legislative chambers, or OTHER_STATEWIDE. VA's three loaded constitutional questions are present in its actual source list but unmatchable by this table. UT measures and WA legislative contests likewise do not gain coverage from an available House feed. NC matches three reviewed measures; OK has two structurally possible measure routes whose live publication was not validated here.

Loaded national counts are Senate 35; House/delegate 436; governor/mayor 37; AG 28; LG 12; SOS 22; measures 125. These are **not** claims that the official ballot is complete. The House total includes D.C.'s delegate; the governor total includes the app's D.C. mayor alias. Joint governor/LG tickets must be represented according to each state's actual ballot, not by invented independent LG votes. Treasurer, auditor, comptroller, insurance/agriculture commissioner, education and other statewide contests need an explicit applicable-office inventory and supported type mapping.

D.C. has no U.S. Senate contest or state legislature. Its delegate, mayor, AG and applicable Council races need native contest handling. The database currently has only mayor-type and House/delegate November races, with one lacking active candidates. The official election calendar includes AG and Council elections, so two race rows cannot represent full D.C. coverage. [D.C. official 2026 calendar](https://www.dcboe.org/getmedia/4d04f4a1-fb2a-4f8a-809f-d3f708f232df/2026-General-Election-Calendar-Version-08072025.pdf)

### F7 — County participation can prematurely stop called-race updates

NC labels its reporting fraction as `counties_reporting` (`ncsbe_client.py:145–161`): a county having any votes is counted as reporting. `_statewide_snapshot_complete` and `_covered_county_fips` treat pct_reporting>=1 as complete regardless of that basis (`live_updater.py:128–190`).

An isolated called-House example with pct_reporting=1, basis=counties_reporting, and is_final=False returned `needs_continued_polling=False`. This demonstrates loss of normal continued-refresh eligibility, not a claim that all later final checks are disabled. Later ballots/corrections can consequently be missed between checks.

Use source-specific completion semantics, keep called races refreshing through their actual completion/correction window, and do not interpret all-counties-started as all-votes-counted. The calling service already excludes county-participation ratios from mathematical-clinch reporting assumptions (`race_calling_service.py:67–78`); retain that protection.

### F8 — Local map coverage is not yet certified

Sample real contest details exposed 18 VA localities and two WA counties. RI's sample exposed 20 categories including **Federal**, which must not be forced into a municipality. UT's checked pre-election detail was empty; this establishes an unverified local feed, not proof that it will never publish localities.

Existing New England map units do include towns/MCDs: CT 169, ME 529, MA 351, NH 259, RI 39, VT 256. Their existence was checked; absence of township geometry is **not** the diagnosed bug. D.C. has ward geometry. The missing work is validating results-unit IDs and assigning only the geography actually supported by the source.

For every applicable office, compare source jurisdiction/precinct/district IDs to reviewed geographic crosswalks. Preserve VA independent cities, Alaska's published reporting districts, New England townships, and at-large/unallocated/absentee categories. Do not distribute statewide votes into counties or towns. Statewide totals and local allocations can legitimately differ temporarily; report the residual, never manufacture a reconciliation. County totals alone cannot populate the correct legislative district where counties are split.

### F9 — Shared-payload fetch duplication

`enhanced_voting_client.py:79–111` has a TTL cache but no in-flight request lock. Twenty concurrent callers requesting the same uncached payload caused 20 downloads in the bounded synthetic experiment; NC's `_file` (`ncsbe_client.py:206`) produced one. This matches the live updater's 20-fetch concurrency ceiling and can create election-night bursts.

Fetch once per source/election/generation, share an in-flight task, cache metadata separately, and bound detail concurrency by host. Reuse the existing `source_fetch.py:26` SourcePolicy and `:64` CycleCache where appropriate. Preserve per-contest detail fetches where genuinely necessary. Measure real fetch counts, bytes, parsing time, and source freshness before selecting cache TTLs; do not claim a measured speedup from this experiment.

### F10 — Discovery ends too early for late source publication

`us_source_watch.py:24`, `:67` stops executing discovery at **November 3, 11:00 UTC (06:00 Eastern)**. Its existing readers are designed to validate empty pre-election feeds and would reject populated feeds. Discovery updates registry evidence; it does not add a working adapter, set its general capability, or publish vendor configuration.

Separate immutable election identity validation from changing vote content. Continue safe discovery/alerts through counting, with reviewed promotion rather than treating empty results as the defining property of a production election. Sources published later on election day currently require manual discovery and integration. A healthy discovery loop is not an adapter-activation guarantee.

### F11 — Readiness and failures need race-level evidence

`state_results_coverage.py:31–63` uses broad state/provider flags. Those cannot establish that AG, SOS, measures, every legislative district and geographic level are supported. `CompositeResultsProvider.fetch_results` catches HTTP errors and continues (`results_provider.py:2967`), so the ultimate absence of data can conflate an unsupported contest, an empty valid feed, a blocked endpoint, and a temporary outage.

Record source identity, office/district capability, last successful fetch, source publication/version, last changed batch, freshness, unmatched contest/choice/unit counts, and error class. Keep last-known-good results and distinguish their age from the time the program fetched them. A source's latest unchanged results should not be repeatedly labeled newly counted. Existing unmatched-candidate and vote-regression metrics are useful and should be extended, not discarded.

Ten initial seed pages returned 403; AK/OH seeds had network failures; LA's old seed returned 404. Additional portal checks found a reachable LA voter portal and a Tennessee URL returning HTTP 200 with title **Page Not Found TNMap**. Do not equate transport success with a usable feed, or a blocked automated request with absence of public data. Use documented public downloads/feeds or reviewed alternative official portals; do not disable browser protections or bypass access controls.

### F12 — Test baseline is not green

The focused existing suite passed 544 tests and failed three in `tests/test_us_2026_sources.py`: `test_nothing_is_claimed_beyond_the_evidence` (`:31`), `test_report_lists_every_jurisdiction_and_states_no_feed_is_verified` (`:133`), and `test_enhanced_voting_discovery_accepts_only_a_production_general_without_test_markers` (`:141`). Expectations assume four endpoint-verified states while RI is now also registered. Reconcile tests with independently checked evidence, then retain negative cases for test feeds, dates, incomplete offices and false readiness. Do not make an unverified state pass by changing labels.

## 4. Dated public-source preflight

The following results were actually downloaded and inspected, not inferred from search snippets. Raw responses and SHA-256 hashes are saved with the evidence. Production unofficial results are expected before certification.

| State | Election identity / source | Actual preflight | Remaining blockers |
|---|---|---|---|
| NC | [Official precinct ZIP](https://s3.amazonaws.com/dl.ncsbe.gov/ENRS/2026_11_03/results_pct_20261103.zip), dated 11/03/2026 | HTTP 200; 636,927 bytes; 1,380 source contests; matches all 188 loaded contests | Candidate identity mismatches; county-participation completion; live batches and local reconciliation untested |
| VA | [Production election metadata](https://enr.elections.virginia.gov/results/public/api/elections/virginia/2026-November-General) | 32 contests; zero counted contests; 12 loaded federal matches; one local detail sampled | Candidate identities; measures; special legislative contest; safety guards |
| WA | [Production election metadata](https://results.votewa.gov/results/public/api/elections/washington/20261103) | 173 contests; zero counted contests; 10 loaded House matches; one county detail sampled | Legislative inventory/matcher/scope; extra candidates; full local reconciliation |
| UT | [Production election metadata](https://electionresults.utah.gov/results/public/api/elections/Utah/General11032026) | 64 contests; zero counted contests; four House matches | All four have zero exact candidate matches; measures/legislature unsupported; sample local detail empty |
| RI | [Production election metadata](https://electionresults.ri.gov/results/public/api/elections/RhodeIsland/2026StatewideGeneralElection) | 453 contests; zero counted contests; shared matcher finds six loaded federal/executive contests | Provider refuses general races first; legislative/measures coverage; Federal category |
| GA | [Checked jurisdiction listing](https://results.sos.ga.gov/results/public/api/jurisdictions/Georgia) | No dated general election listed at the checked endpoint | Find/verify actual publication and then validate every applicable office |
| CT | [Official public election list](https://ctemspublic.pcctg.net/ng-app/data/Elections.json) | Dated November election ID 108 exists | Selector only accepts named party primaries; payload-level general results not audited |
| DE | [Official November general portal](https://elections.delaware.gov/results/enr/GE2026.html) | Dated page reachable; advertises detailed downloads | App general adapter disabled; download ingestion and full office coverage not validated |
| MN | [Official general results portal](https://electionresults.sos.mn.gov/201) | Page reachable | No configured general route established; page reachability is not result ingestion |

The provider-level comparison for NC+VA+WA+UT identifies **214** source contest matches, not 214 fully working races. RI's six potential matcher hits are separately blocked by its provider guard. No votes were imported from these checks.

The NC source publishes election-night dashboard updates on its own schedule; faster application polling cannot make it publish earlier. Maintain source-specific cadence rather than promising instant returns everywhere. [NC dashboard documentation](https://www.ncsbe.gov/results-data/election-results/about-election-results-dashboard)

The additional portal checks cover PA, NY, IN, MO, TN, ND, SD, NE, LA, VT, D.C., HI, IL and MD, plus CT/MN/DE/OH and the independent NCSL schedule. They supplement the 51 discovery probes; they do not establish live APIs for those jurisdictions. Ohio's XML check returned 403 during this audit; its registry's earlier test-fixture status does not qualify it as a current production feed.

## 5. All 51 jurisdictions: loaded contests and routing status

Counts below are **database contest counts**, not seats, certified ballots, or a claim that a zero means no election. `G/AG/LG/SOS` are four separate loaded executive-type counts. D.C. G means mayor and House means delegate. `Upper/Lower` includes Alaska's legacy lower-house type; Nebraska's Upper column represents its single chamber. D.C. state legislature and U.S. Senate are not applicable. Unscheduled regular chambers can still have specials. The CSV provides all 12 office types separately.

Status: **NONE** = no usable general route; **BLOCKED** = flagged general-ready but general candidate selection rejects the race; **PARTIAL** = only some office routes; **SOURCE MISSING** = no dated general discovered at the checked configured source. No listed status certifies full readiness.

| State | Senate | House/delegate | G/AG/LG/SOS | Measures | Upper/Lower | No candidates | Current general route | Seed HTTP |
|---|---:|---:|---|---:|---|---:|---|---|
| Alabama (AL) | 1 | 7 | 1/1/1/1 | 4 | 35/50 | 0 | NONE | 200 |
| Alaska (AK) | 1 | 1 | 1/0/0/0 | 2 | 0/40 | 36 | NONE | network error |
| Arizona (AZ) | 0 | 9 | 1/1/0/1 | 10 | 0/0 | 1 | NONE | 403 |
| Arkansas (AR) | 1 | 4 | 1/1/1/1 | 4 | 16/0 | 0 | NONE | 200 |
| California (CA) | 0 | 52 | 1/1/1/1 | 14 | 20/80 | 0 | NONE | 200 |
| Colorado (CO) | 1 | 8 | 1/1/0/1 | 7 | 0/0 | 0 | NONE | 403 |
| Connecticut (CT) | 0 | 5 | 1/1/0/0 | 0 | 36/151 | 0 | BLOCKED: primary-only selector | 200 |
| Delaware (DE) | 1 | 1 | 0/0/0/0 | 0 | 0/0 | 0 | NONE | 200 |
| District of Columbia (DC) | N/A | 1 | 1/0/0/0 | 0 | N/A | 1 | NONE | 200 |
| Florida (FL) | 1 | 28 | 1/1/0/0 | 3 | 20/0 | 0 | NONE | 200 |
| Georgia (GA) | 1 | 14 | 1/1/1/1 | 3 | 1/5 | 0 | SOURCE MISSING: dated general not listed | 403 |
| Hawaii (HI) | 0 | 2 | 1/0/0/0 | 2 | 0/0 | 0 | NONE | 200 |
| Idaho (ID) | 1 | 2 | 1/1/1/1 | 4 | 0/0 | 0 | NONE | 200 |
| Illinois (IL) | 1 | 17 | 1/1/0/1 | 0 | 9/0 | 0 | NONE | 200 |
| Indiana (IN) | 0 | 9 | 0/0/0/0 | 2 | 23/6 | 0 | NONE | 200 |
| Iowa (IA) | 1 | 4 | 1/1/0/1 | 1 | 25/0 | 0 | NONE | 403 |
| Kansas (KS) | 1 | 4 | 1/1/0/1 | 1 | 0/0 | 0 | NONE | 200 |
| Kentucky (KY) | 1 | 6 | 0/0/0/0 | 1 | 19/100 | 0 | NONE | 200 |
| Louisiana (LA) | 1 | 6 | 0/0/0/0 | 10 | 0/0 | 0 | NONE | 404 |
| Maine (ME) | 1 | 2 | 1/0/0/0 | 0 | 0/0 | 0 | NONE | 403 |
| Maryland (MD) | 0 | 8 | 1/1/0/0 | 3 | 47/71 | 0 | NONE | 200 |
| Massachusetts (MA) | 1 | 9 | 1/1/1/1 | 9 | 0/0 | 0 | NONE | 200 |
| Michigan (MI) | 1 | 13 | 1/0/0/0 | 1 | 38/94 | 0 | NONE | 200 |
| Minnesota (MN) | 1 | 8 | 1/1/0/1 | 1 | 0/0 | 0 | NONE | 200 |
| Mississippi (MS) | 1 | 4 | 0/0/0/0 | 0 | 0/0 | 0 | NONE | 200 |
| Missouri (MO) | 0 | 8 | 0/0/0/0 | 5 | 0/0 | 0 | NONE | 200 |
| Montana (MT) | 1 | 2 | 0/0/0/0 | 0 | 0/0 | 0 | NONE | 403 |
| Nebraska (NE) | 1 | 3 | 1/1/0/1 | 1 | 24/N/A | 0 | NONE | 200 |
| Nevada (NV) | 0 | 4 | 1/1/1/1 | 2 | 0/0 | 0 | NONE | 200 |
| New Hampshire (NH) | 1 | 2 | 1/0/0/0 | 1 | 0/0 | 2 | NONE | 403 |
| New Jersey (NJ) | 1 | 12 | 0/0/0/0 | 0 | 0/0 | 0 | NONE | 200 |
| New Mexico (NM) | 1 | 3 | 1/1/0/1 | 7 | 0/0 | 0 | NONE | 200 |
| New York (NY) | 0 | 26 | 1/1/0/0 | 0 | 0/0 | 0 | NONE | 403 |
| North Carolina (NC) | 1 | 14 | 0/0/0/0 | 3 | 50/120 | 0 | PARTIAL: 188 contest matches; identities/completion unresolved | 200 |
| North Dakota (ND) | 0 | 1 | 0/1/0/1 | 2 | 0/0 | 0 | NONE | 200 |
| Ohio (OH) | 1 | 15 | 1/1/0/1 | 1 | 0/57 | 0 | NONE | network error |
| Oklahoma (OK) | 1 | 5 | 1/1/1/0 | 2 | 0/0 | 0 | PARTIAL: measures only, unverified | 200 |
| Oregon (OR) | 1 | 6 | 1/0/0/0 | 0 | 15/0 | 0 | NONE | 200 |
| Pennsylvania (PA) | 0 | 17 | 1/0/0/0 | 0 | 0/2 | 0 | NONE | 200 |
| Rhode Island (RI) | 1 | 2 | 1/1/1/0 | 5 | 1/14 | 0 | BLOCKED: general party guard | 200 |
| South Carolina (SC) | 1 | 7 | 1/1/0/1 | 0 | 0/0 | 0 | NONE | 200 |
| South Dakota (SD) | 1 | 1 | 1/1/0/1 | 4 | 0/1 | 0 | NONE | 200 |
| Tennessee (TN) | 1 | 9 | 1/0/0/0 | 3 | 1/1 | 0 | NONE | 403 |
| Texas (TX) | 1 | 38 | 1/1/1/0 | 0 | 15/143 | 0 | NONE | 200 |
| Utah (UT) | 0 | 4 | 0/0/0/0 | 2 | 15/0 | 0 | PARTIAL: 4 House matches; zero exact candidate matches | 200 |
| Vermont (VT) | 0 | 1 | 1/1/1/1 | 2 | 0/0 | 0 | NONE | 200 |
| Virginia (VA) | 1 | 11 | 0/0/0/0 | 3 | 0/0 | 0 | PARTIAL: 12 federal matches; identities/other offices unresolved | 200 |
| Washington (WA) | 0 | 10 | 0/0/0/0 | 0 | 24/0 | 0 | PARTIAL: 10 House matches; legislative offices unsupported | 200 |
| West Virginia (WV) | 1 | 2 | 0/0/0/0 | 0 | 17/6 | 0 | NONE | 200 |
| Wisconsin (WI) | 0 | 8 | 1/1/1/1 | 0 | 17/99 | 0 | NONE | 403 |
| Wyoming (WY) | 1 | 1 | 1/0/0/1 | 0 | 0/0 | 0 | NONE | 200 |

## 6. Implementation plan with independent acceptance gates

Implement in small changes, retaining current public APIs, visual styling, historical/primary behavior and existing result data. Do not represent unimplemented coverage as live. The audit itself does not implement these changes.

### Stage 1 — Stop wrong-election ingestion and premature completion

1. Require validated source jurisdiction, date, stage and production environment before emitting records; use verified cached metadata safely during outages.
2. Make completion reporting-basis aware; preserve called-race updates through real completion/corrections.
3. Add regressions for metadata failure, wrong-stage fallback, test feeds, all-counties-started, late absentee updates, downward corrections and repeated unchanged data.

**Acceptance:** all isolated defects F3/F7 are prevented; production unofficial feeds remain accepted; past primary behavior still passes; no test uses the live database. Replaying a late batch updates a called race; unknown/wrong identity writes zero result rows.

### Stage 2 — Official contest and candidate inventory

1. Build an authoritative November inventory per jurisdiction, including regular/special, uncontested, joint-ticket, multi-seat, ballot-measure and D.C. Council distinctions.
2. Store stable source election/contest/choice IDs and reviewed aliases; enumerate unresolved or new source choices explicitly.
3. Reconcile the 40 contests lacking candidates. Review all NC/VA/UT preflight mismatches and Washington source-only candidates against official ballots.
4. Add a source-choice completeness gate before percentages, projections and geographic totals are treated as complete.

**Acceptance:** every applicable official contest is either mapped or has an explicit, reviewed unavailable-source reason; no expected active candidate disappears silently. All 214 observed NC/VA/WA/UT contest mappings have reviewed choice crosswalks. Source-total versus mapped-total residuals are explainable, including write-ins. Replaying the same payload is idempotent. No invented candidate or vote data.

### Stage 3 — Repair existing general routes, one jurisdiction per change

1. CT: select dated general ID 108 by date/stage; add actual supported office types; validate versioned statewide and town payloads before activation.
2. RI: remove the inappropriate primary-party requirement for generals; preserve primary filters; verify candidate/locality mappings including Federal/unallocated votes.
3. OK: support party=None candidate contests using dated general selection; implement every applicable executive/legislative/measure type after source validation.
4. NC/VA/WA/UT: apply identity/candidate fixes, then expand actual supported offices. GA: find and validate the real general event before enabling it.

**Acceptance per state:** production date/stage verified; all applicable loaded contests matched; reviewed candidate IDs; source totals reconcile; a local payload actually writes the right geographic snapshots in a disposable DB; primary regressions stay green. A flag alone is never the acceptance test.

### Stage 4 — Expand to the remaining states and D.C.

1. For existing primary-only adapters, inspect and test the dated general format; do not reuse historical IDs or remove guards blindly.
2. For missing adapters, prefer free official public bulk downloads, published JSON/XML/CSV or vendor feeds linked by the authority. Use reviewed official county feeds when the statewide source lacks detail. A public portal can require a new parser or backend route; a scraper template is not coverage.
3. Work by shared source family for efficiency, but certify each state, office, election identity and local reporting level separately. Define a primary and reviewed fallback where available.
4. Publish a capability matrix keyed by state, election date/stage, office and geography, with NOT_APPLICABLE / UNPUBLISHED / VERIFIED_EMPTY / LIVE / STALE / ERROR / UNMAPPED states.

**Acceptance:** 51 jurisdiction records, no unsupported race labeled covered, and each applicable official contest has a tested source path or a visible genuine gap. All Senate, House/delegate, applicable governor/mayor, AG, LG, SOS, measures and legislative contests are covered before claiming nationwide readiness. Niche statewide offices are individually inventoried rather than lumped into a zero-count placeholder.

### Stage 5 — Legislative, measure and geographic completion

1. Reconcile official district lists with geometry and DB inventory. Add the 20 missing regular-election state inventories and all missing chambers/specials.
2. Extend native contest matchers and provider legislative declarations only after actual source support passes. Respect Nebraska's single chamber and multi-seat districts elsewhere.
3. Implement measure IDs and actual choice labels, including referenda not labeled Yes/No. Preserve original office/seat identity where districts elect multiple winners.
4. Validate county, township, reporting-district, precinct and district crosswalks without estimating locality allocation. Keep legitimate unallocated votes separate.

**Acceptance:** no expected district or measure disappears from polling scope; all source units map uniquely or remain explicitly unallocated. Statewide and local sums reconcile with explained residuals; a split-county legislative race never receives votes from the wrong district. Test full names, leading-zero IDs, independent cities, absentee categories, fusion ballot lines where present, and recount corrections.

### Stage 6 — Request efficiency and operational reliability

1. Share one in-flight fetch per source/election/generation; reuse raw payloads across races; use bounded per-host concurrency, timeouts, backoff, jitter, Retry-After and conditional requests.
2. Retain last-known-good snapshots on errors and archive bounded raw payloads with source/time/hash for replay. Reuse existing safety/cache helpers rather than maintaining duplicate policy implementations.
3. Continue stage-safe discovery during counting. Alert when sources or IDs appear; require reviewed activation. Separate discovery success from ingestion success.
4. Expose per-office fetch, publication/version, change, match, error and staleness metrics through existing operational paths without changing the established election UI style.

**Acceptance:** the 20-caller shared-payload experiment makes one upstream request per cache generation; failures produce bounded retries and a clear status, not zeroed votes. Baseline and after-change measurements record actual request count/bytes, p50/p95 cycle duration, parse/write time and event-loop delay. Source-specific freshness targets must respect publication cadence: propose an application processing target of ≤30 seconds after a changed payload is received under replay load, and observation within one configured polling interval plus processing time. These are proposed gates, not measured performance claims.

### Stage 7 — Full rehearsal and election-night validation

1. Reconcile stale registry tests with independently checked evidence; run the focused suite and new adapter/identity/crosswalk regressions.
2. Replay archived official examples through provider → writer → aggregate/map route → broadcast in a disposable database for every jurisdiction. Historical replay tests the parser; it does not prove the November endpoint.
3. Exercise zero-to-first-batch, subsequent batch, changed leader, called-but-incomplete race, unchanged response, amended lower total, timeout, 403/429/503, broken JSON, late source publication, process restart and incomplete county returns.
4. After each jurisdiction's actual applicable closing time, observe its real first batch and a later changed batch; verify candidate totals and one or more local units against the authority. Record source timestamps, fetch timestamps and map/API output. Continue late-ballot coverage after calls.

**Acceptance:** all tests pass with no production writes from the suite; no wrong-stage/test results; no silent candidate/contest loss; no duplicate votes; every claimed live capability has an actual dated-source validation. Preserve prior results on outage and clearly identify genuine unsupported/unpublished data. Do not sign off nationwide readiness until the applicable contest and locality checklist passes for every state and D.C.

## 7. Reproduction and scope limits

Use the repository virtual environment. The standalone audit helpers open SQLite read-only or use archived payloads; they do not call the production result writer. They write only audit output. Network probes are bounded and public; do not repeatedly hammer election authorities.

```powershell
.venv\Scripts\python.exe -B -m scripts.audit_us_scrapers
# Optional fresh network discovery; not needed just to read this report:
.venv\Scripts\python.exe -B -m scripts.audit_us_scrapers --probe
.venv\Scripts\python.exe -B -m scripts.probe_us_general_feeds
.venv\Scripts\python.exe -B -m scripts.audit_us_candidate_mapping
.venv\Scripts\python.exe -B -m scripts.audit_us_extra_sources
.venv\Scripts\python.exe -B -m ruff check --no-cache scripts/audit_us_scrapers.py scripts/probe_us_general_feeds.py scripts/audit_us_candidate_mapping.py scripts/audit_us_extra_sources.py
```

This is a nationwide **code/readiness audit**, not a completed implementation or a prediction that future feeds will work. It checked all 51 routing/inventory records and their official discovery pages, inspected selected actual general payloads, and reproduced the most material shared defects. It did not download every county's ballot, certify every future feed, independently verify every poll-close timestamp, measure production CPU/memory or full source-to-display latency, or prove that inaccessible pages have no alternative. Such unverified capabilities remain open in the implementation gates above. There is no invented live coverage or fabricated performance result in this report.
