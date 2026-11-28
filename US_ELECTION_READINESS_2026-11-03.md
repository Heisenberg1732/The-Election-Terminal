# U.S. midterm live-results readiness audit — November 3, 2026

**Verdict: complete coverage is NOT currently implemented or verified.** The audit covers all 50 states and D.C., for federal contests, statewide offices, state legislatures and statewide ballot measures. County, municipal, school-board and local judicial contests are excluded. Statewide judicial/board contests and D.C.'s Council are retained explicitly for scope/identity review rather than silently discarded. Territories are outside this request.

Report generated: **2026-11-03T14:25:25.949452+00:00**. This is a pre-count audit: none of the 6,529 archived civicAPI detail responses contained nonzero votes. Published empty production feeds establish availability and identity, not election-night reliability or source-to-screen delivery. Readiness is evaluated for November 3, 2026 and each jurisdiction's applicable poll-close schedule.

## What was examined and measured

The review followed inventory → source discovery → election identity → contest identity → candidate matching → geographic matching → polling → database writer → calling/completion logic → map delivery. It inspected the existing provider factory, adapters, ingestion paths, source registry, scheduler and tests, used SQLite read-only access, checked all 51 jurisdictions' free-source partitions, and refreshed six official general-result payloads. Official discovery URL checks completed: 51/51; those are landing-page checks, not readiness certificates.

| Measure | Observed value | Meaning |
|---|---:|---|
| Loaded Nov. 3 GENERAL contests | 2,203 | Current database, not an independently complete ballot inventory |
| Loaded contests with a structural general route | 235 | Potential only; includes mapping and guard defects |
| Loaded contests without such a route | 1,968 | Confirmed routing gap in the existing implementation |
| Jurisdictions without any usable structural general route | 45 | CT/RI flags do not overcome primary-only guards |
| Loaded races with no active candidates | 40 | AK 36, AZ 1, D.C. 1, NH 2 |
| Loaded state-legislative contests | 1,508 | Across only 26 jurisdictions; includes Alaska legacy STATE_HOUSE |
| Loaded OTHER_STATEWIDE contests | 0 | Niche offices lack a complete inventory |
| Discovered source records retained for audit | 6,529 | Includes unresolved districts and statewide/scope review items |
| Source records mapped to existing office/geography identities | 6,218 | Audit joins only; not imported or connected |
| Source records requiring identity/scope review | 311 | Must not be silently dropped or auto-created |
| Source details checked / identity checks passed | 6,529 / 6,529 | Date/state/office/scope/title, test_data=false, nonempty choices; not vote or roster certification |
| Retained source records pending or failing detail checks | 0 | Explicitly unverified; see CSV for errors |
| Unique strict matches to existing DB contest identities | 2,059 | Does not certify candidate or geographic completeness |
| Loaded contests requiring source-identity reconciliation | 144 | Includes differing titles; not proof that source data is absent |
| Strictly matched contests with source choices lacking exact DB names | 1,134 | Includes write-ins and benign spelling/case differences; review, not that many missing real candidates |
| Focused existing tests | 544 passed; 3 failed; 19.11 s | Registry expectation failures; full transcript saved |

Evidence: [state matrix](output/audits/us_readiness_2026-11-03/state_coverage_matrix.csv), [source contest matrix](output/audits/us_readiness_2026-11-03/source_contest_matrix.csv), [unmatched DB contests](output/audits/us_readiness_2026-11-03/db_contests_requiring_reconciliation.csv), [identity review](output/audits/us_readiness_2026-11-03/source_identity_review.csv), [detail preflight](output/audits/us_readiness_2026-11-03/detail_preflight.json), [summary](output/audits/us_readiness_2026-11-03/summary.json).

## Findings ranked by severity, confidence and effort

P0 means a release blocker for the requested coverage or data integrity; P1 means a substantial reliability/performance defect; P2 means maintenance/testing. These are implementation priorities, not claims that incorrect nonzero November results have already been published.

| ID | Priority | Finding and impact | Evidence/confidence | Effort |
|---|---|---|---|---|
| R1 | P0 | 1,968 loaded contests have no structural general route; thousands of legislative contests are not loaded | Read-only DB + provider factory; high | Large, split by office/source |
| R2 | P0 | No independently reconciled official ballot manifest exists for every applicable contest; free nationwide feed alone is incomplete | Source enumeration vs independent schedule; high | Medium/large, state batches |
| R3 | P0 | Writer drops unmatched candidate names, creating partial totals and unsafe call inputs | Exact string lookup; real-source roster differences; high | Medium |
| R4 | P0 | EV metadata failures and non-production elections can pass through to general results | Isolated MockTransport reproductions; high | Small/medium |
| R5 | P0 | CT/RI/OK general candidate routes reject normal party=None general races | Isolated reproductions + selectors; high | Small/medium per adapter |
| R6 | P0 | New feed progress/winner flags cannot be treated as final counts or remaining-ballot estimates | Actual zero-vote payloads already contain winner flags; documented denominator ambiguity; high | Medium |
| R7 | P0 | ID A/B, WA positions, WV unexpired terms and NH floterials do not fit the one-geometry/one-race join | Actual source/native geometry comparison; high | Medium/large |
| R8 | P1 | A slow fetched race delays publishing every completed race in the polling batch | asyncio.gather barrier; code-confirmed; impact unbenchmarked today | Medium |
| R9 | P1 | Same statewide EV payload can be downloaded concurrently for many races | Cache lacks in-flight request sharing; prior isolated 20→20 vs NC 20→1 experiment | Small/medium |
| R10 | P1 | Called races can stop refreshing when every county has any votes | Mock reproduction: continued polling=False at counties_reporting=100%; high | Small/medium |
| R11 | P1 | Discovery stops at 11:00 UTC Nov. 3; no election-night promotion path; status uses state-wide capabilities | Code-confirmed; high | Medium |
| R12 | P2 | Three source-registry tests expect an older verified set excluding RI | Executed tests; high | Small |

### R1–R2: coverage is not established by adding a provider flag

`app/services/results_provider.py:93`, `:2963`, `:2974` and `:2981` define the general gate and factory. Most bespoke primary adapters are skipped for generals. `scripts/audit_us_scrapers.py:34` records the current DB and routing baseline. Do not enable every adapter indiscriminately.

NCSL's June schedule lists 46 states, 88 chambers and 6,139 regularly scheduled legislative **seats**, excluding specials. Seats are not contest records in multimember districts. The current DB lacks any legislative contests in AZ, CO, DE, HI, ID, KS, ME, MA, MN, MO, MT, NV, NH, NM, NY, ND, OK, SC, VT and WY. Other states are partial too. Special and unexpired-term elections need their own manifest identities. [NCSL chamber schedule](https://www.ncsl.org/elections-and-campaigns/2026-legislative-races-by-state-and-chamber)

The discovered source contains 140 statewide measure records in 36 jurisdictions, including D.C. NCSL's November 2 article reports measures in 39 states (plus the Northern Mariana Islands, outside this audit). This source therefore does not independently establish nationwide measure completeness. Reconcile each official certified ballot and any court-withdrawn measures; do not invent “missing” measures from a national count. [NCSL statewide measures](https://www.ncsl.org/resources/map-monday-statewide-ballot-measures)

### R3: candidate identity is a release gate

`app/services/live_updater.py:314` builds a dictionary by exact stored candidate name and `:320` skips unmatched source strings. Office identity and candidate identity are separate checks. The matrix shows exact-name misses including write-ins, spelling, middle names and genuine roster differences. Do not automatically rename or fuzzy-merge these candidates. Add a reviewed `(source, election_id, contest_id, choice_id) → candidate_id` mapping; log and quarantine unknown substantive choices and block automated calls while reconciliation is incomplete. Verify both source→DB and DB→source choice coverage and all-choice totals, not just leading candidates.

Today's official-source roster checks independently reproduced 80/188 NC contests and 10/12 VA contests with stored names absent from exact source names, and 4/4 UT contests with no exact candidate matches at all. WA's ten matched federal contests retained all stored names. These are pre-count identity failures, not measured lost November votes; see `candidate_mapping_check.json` for both directions and additional write-ins/choices.

The source also contains an observed replacement-character problem in an Alaska candidate nickname (detail ID 148907). Quarantine encoding-damaged names for review against official choice IDs rather than writing corrupted display names or silently stripping characters.

### R4–R5: reproducible source-selection defects

`app/services/results_provider.py:632` catches metadata failure, assigns an unknown date, and only rejects a known wrong date. Mock cases returned candidate records for metadata HTTP 503 and for isProduction=false. Require positive date, stage, jurisdiction and production identity. Cache previously verified immutable metadata for outages; never fall back to an unverified primary. Production unofficial results are valid; unofficial is not synonymous with test.

`app/services/connecticut_client.py:72` selects party primaries only. RI's `results_provider.py:2214` and OK's `:1851` reject party=None (OK except measures). All current November general races have party=None. Use general/date selection with office-specific capability tests. Refresh source IDs from official dated production listings rather than copying historical primary IDs.

### R6 and R10: reporting basis, calls and continued polling

The civicAPI FAQ defines reporting progress in terms of estimated precincts or ballot batches, and separately describes editorial race calls. Neither proves a fixed count of remaining ballots or certification. **33 archived detail payloads had a winner flag even while all archived vote counts were zero.** Some may be unopposed; this is not evidence of a counted election. Do not copy those flags into ResultSnapshot.is_final or call multi-seat races with a single-winner algorithm. [civicAPI FAQ](https://civicapi.org/faq)

`ingestion/load_civicapi.py:270`/`:277` creates PRIMARY records, and `:372` derives finality from winner/progress. Do not execute or repurpose it unchanged for generals. Build an explicitly general-election integration with separate source progress, editorial calls and authority certification.

`app/services/live_updater.py:128`/`:161` accept pct_reporting>=1 as complete irrespective of basis. The NC provider can use counties-with-any-votes as progress: all counties can have some votes while substantial counting remains. `race_calling_service.py:70` already excludes counties_reporting from one clinch path, but completion and all other projection consumers must share that protection. Also inspect `app/api/routes_map.py:3301` and `:3950` before introducing new progress semantics. Preserve called-race corrections and local backfill until explicit verified completeness/certification; never stop solely on county participation.

### R7: geographic and election-system exceptions

- **Idaho:** 70 A/B House contests share 35 district geometries. Preserve separate seat-position identities and candidate lists; never merge A and B votes into one election.
- **Washington:** 98 House contests share 49 geometries, with separately elected Position 1 and Position 2. All 98 need a seat-position-aware contest join; a district-only join would silently combine separate elections.
- **West Virginia:** Senate districts 3 and 17 each expose regular and unexpired-term contests. Keep those four identities separate; matching only state/chamber/district is insufficient.
- **D.C.:** preserve delegate, mayor, AG and initiatives; do not invent a voting U.S. Senate contest from the shadow-senator office. Six Council contest records (including the multi-seat at-large contest) are retained for explicit legislative-equivalent scope review; they are not silently counted as ordinary state-legislature races. Advisory neighborhood and school-board contests remain outside scope.
- **New Hampshire:** source House contests include 39 floterial districts absent from the ordinary 164-feature base geometry. Use official overlapping/floterial coverage and a reviewed district→town/ward membership crosswalk. Keep all 203 district contests and multi-seat metadata. [Official NH base/floterial map](https://gc.nh.gov/downloads/2022%20House%20Base%20Districts%20v2.pdf)
- **Massachusetts:** ordinal/numeric district names and ampersand/“and” variants can be resolved against native geometry; the audit resolves these without changing the app. Avoid broader fuzzy joins.
- **Nebraska:** source type State House represents the unicameral Legislature, not a second chamber. Preserve the existing app's unicameral conventions.
- **AK/ME/NH/CT:** use actual reporting-district/township/planning-region geometry as applicable. Alaska Borough results do not directly cover the app's 40 House reporting districts. NH/ME detail may contain both town and county aggregates: never add both or allocate county totals to towns. Unknown geography stays explicit.
- **Multimember districts/joint tickets/RCV/runoffs:** retain seats-to-elect and vote-for metadata, avoid equating total candidate votes with ballots, do not create separate lieutenant-governor counts from a joint gubernatorial ticket, and distinguish round/term identities. Do not infer ranked-choice final winners from first preferences.
- **Unopposed:** verify official disposition. Florida and Oklahoma can omit unopposed candidates from general ballots; some other states publish actual votes. Do not fabricate vote totals, confuse zero with no-election, or mark a feed broken merely because an officially uncontested office has no tabulation. [Florida §101.151(7)](https://www.flsenate.gov/Laws/Statutes/2026/101.151), [Oklahoma Election Board](https://oklahoma.gov/elections/elections-results/general-elections.html)

Per-contest locality shape checks are saved in [local geography checks](output/audits/us_readiness_2026-11-03/local_geography_checks.csv). 902 details contain both county and town/township levels; 114 have county FIPS that require format/state review. A clean FIPS-format check is not a boundary crosswalk or local-completeness certificate. Actual Alaska House District records also occur in the archive; use the reporting level provided for that specific contest instead of assuming every Alaska feed uses the same level.

### R8–R12: speed and operational reliability

`app/services/live_updater.py:548`, `:610`, `:647` gather all fetches before processing results; this is a code-confirmed barrier, not a measured election-night latency figure. Publish completed independent races promptly, with bounded concurrency, cancellation cleanup and serialized SQLite writes. Avoid creating an unbounded task for every contest. Group shared state snapshots, add single-flight caching (`enhanced_voting_client.py:79`), honor Retry-After/backoff and retain last-known-good data with source timestamps. A nightly full rescan is not an election-night refresh strategy.

`app/services/us_source_watch.py:24` stops at 11:00 UTC November 3 and its discovery logic is oriented toward empty feeds. Separate discovery/identity validation from live counted-feed health. A race-level capability map is needed; `state_results_coverage.py:31`/`:63` otherwise makes unsupported offices appear to await results simply because a state has some provider.

The three failing tests in `tests/test_us_2026_sources.py` concern the expected endpoint-verified set excluding RI. Update expectations to reviewed evidence without weakening identity/environment checks. 544 passing tests do not establish completeness for unimplemented offices.

## Source strategy that costs no API subscription

Prefer direct public official feeds with date/production attestation, and add a separately labelled civicAPI fallback for source contests that pass the full manifest/candidate/geography checks. civicAPI publicly permits free use with no key; nonpersonal usage requires attribution. Its advertised update cadence is not a measured SLA or a guarantee that every election is present. [Usage and API terms](https://civicapi.org/faq), [API documentation](https://civicapi.org/api-documentation)

The audit queried `/api/v2/race/search` with exact US/state/Nov. 3 date bounds. **General** covers federal races; **Statewide** includes executives/measures; many actual legislative races use **Local**. Statewide State House/Senate aggregate records contain chamber party totals and are not candidate district results. A General-only query or importing those chamber aggregates would lose/misrepresent races.

Large broad local lists repeated IDs despite an echoed offset. The audit detects this and uses bounded General, Statewide, State House and State Senate partitions (plus NE Legislature/DC Mayor). Each partition stayed below 1,000 and passed basic date/state identity checks; this proves successful enumeration of those queries, not official ballot completeness. Complete smaller broad lists supplement the partitions. Keep a completeness ledger, de-duplicate immutable IDs, and stop on repeated/truncated pages.

Race detail uses `election_type` for office and `election_scope` for scope, unlike search. Require test_data=false, exact election identity, nonempty choices and roster reconciliation. Local choices may omit immutable candidate IDs; join only via a unique reviewed contest-level name+party crosswalk. Map real FIPS/native IDs, not municipality guesses. Do not overwrite official rows with a different source, combine two cumulative sources, or treat a source switch as newly cast votes. Preserve provenance and coherent source snapshots per contest/geography.

## Small, independently testable implementation stages

No stages below are installed. Application/provider changes require approval after this audit.

| Stage | Concrete change | Baseline and acceptance criteria |
|---|---|---|
| 1 — manifest | Snapshot DB; build official expected-contest manifest per state, office, district, term, seat position, measure and round; record cancelled/unopposed dispositions and applicability | Baseline 2,203 loaded, 40 empty rosters. Every expected item has an exact source+DB mapping or an explicit reviewed exception; no unreviewed item is called covered. Reconcile specials separately from regular-seat counts. |
| 2 — source identity | Fix EV fail-open checks and general selectors in CT/RI/OK; expand official office matching only against archived fixtures | Reproduce current guard failures first; wrong date/stage/state/test/unknown metadata publishes nothing; dated production unofficial feeds pass. Existing primary tests remain green. |
| 3 — contest/choice import | Add idempotent dry-run manifest importer and source-ID crosswalks; fill verified rosters and offices; resolve ID A/B, WA positions, WV unexpired terms, NE, NH floterials and multi-seat metadata | Baseline source/DB reconciliation CSV. Two dry runs and two isolated imports create no duplicates; no unrelated existing races, photos or results change; all substantive choices mapped or quarantined. |
| 4 — free general fallback | Implement a dedicated provider using verified source IDs and exact general identity; add per-race capabilities and provenance | Archived valid/invalid/empty/stale/disputed/malformed fixtures pass; no primary rows touched; an unavailable official source uses a verified fallback without adding its cumulative votes to official totals. Review attribution/limits. |
| 5 — geography and maps | Verified county/town/reporting-district crosswalks; explicit source totals separate from partial local detail | Known aggregate totals match source choice totals exactly; mixed geography not double-counted; NH/ME remain township maps; AK borough mismatch stays unknown; no national totals painted into local polygons. Existing UI style unchanged. |
| 6 — refresh/calling safety | Source-progress basis separate from vote estimates; editorial calls separate from certification; preserve correction/backfill polling | Counties_reporting=100% does not stop refresh or clinch. Zero-vote winner flag cannot certify votes. Late batches, downward corrections, recounts, multi-seat and RCV fixtures maintain totals and provenance. |
| 7 — bounded scheduling | Shared statewide single-flight fetches; completion-order processing; conditional requests, timeouts, retry/backoff; race-level freshness metrics | Prior isolated EV baseline 20 concurrent callers→20 downloads. Target one shared request per cache window. In an isolated replay, one stalled source cannot delay an already-complete race; proposed processing target <2 s after response, measured locally, not a source SLA. Writes stay bounded/idempotent and cancellation leaves no pending tasks. |
| 8 — controlled release | Fix registry tests; run full appropriate suite; replay recorded feeds into a disposable DB; enable states/office groups only when their ledger passes | 0 unexpected test failures; 51 jurisdictions reconciled; no unexplained source/DB/geometry/choice gaps; exact totals and intended leader/seat-bar/map updates on replay; documented rollback. Verify first real batches after each local close before declaring live. |

Suggested release order: safety fixes and existing NC/VA/WA/UT/GA/RI routes → all verified federal/executive feeds → completed legislative/measure manifests → remaining state-specific cases. This is a dependency order, not permission to call the later groups covered before they pass. Poll-close rows exist for 51 jurisdictions, but their individual timestamps, split time zones and county exceptions still need authoritative validation; this audit did not independently certify every closing time.

Record real request latency, response bytes, parser time, DB commit time, source timestamp→receipt→commit→WebSocket→paint timings, failures, unmatched IDs and source freshness in a disposable replay and then production. No election-night throughput, memory use or screen latency benchmark is claimed here. The current pre-count evidence cannot guarantee future source availability.

## State-by-state inventory

“Route potential” is the existing application's structural count, not operational readiness. “Mapped source” is an audit identity match; none of the discovered civicAPI general records has been connected by this audit. “Review” includes unknown statewide taxonomy, Idaho/NH district exceptions and D.C. Council scope. Legislative counts are contests, not seats. Source records absent from this matrix are not evidence that an election is inapplicable.

| State | Loaded | Route potential | Mapped source | Review | Federal | Legislative mapped | Measures | Detail checks passed |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| AK | 45 | 0 | 55 | 1 | 2 | 50 | 2 | 56 |
| AL | 101 | 0 | 159 | 0 | 8 | 140 | 4 | 159 |
| AR | 29 | 0 | 134 | 0 | 5 | 118 | 4 | 134 |
| AZ | 22 | 0 | 84 | 2 | 9 | 60 | 8 | 86 |
| CA | 170 | 0 | 174 | 2 | 52 | 100 | 14 | 176 |
| CO | 19 | 0 | 113 | 7 | 9 | 86 | 14 | 120 |
| CT | 194 | 0 | 197 | 0 | 5 | 187 | 0 | 197 |
| DC | 2 | 0 | 4 | 8 | 1 | 0 | 1 | 12 |
| DE | 2 | 0 | 57 | 0 | 2 | 52 | 0 | 57 |
| FL | 54 | 0 | 147 | 1 | 29 | 111 | 3 | 148 |
| GA | 28 | 19 | 259 | 2 | 15 | 236 | 0 | 261 |
| HI | 5 | 0 | 42 | 3 | 2 | 37 | 1 | 45 |
| IA | 34 | 0 | 137 | 3 | 5 | 125 | 1 | 140 |
| ID | 11 | 0 | 49 | 70 | 3 | 35 | 4 | 119 |
| IL | 30 | 0 | 180 | 0 | 18 | 157 | 0 | 180 |
| IN | 40 | 0 | 139 | 3 | 9 | 125 | 2 | 142 |
| KS | 9 | 0 | 139 | 7 | 5 | 127 | 2 | 146 |
| KY | 127 | 0 | 127 | 0 | 7 | 119 | 1 | 127 |
| LA | 17 | 0 | 18 | 0 | 7 | 1 | 10 | 18 |
| MA | 23 | 0 | 224 | 0 | 10 | 200 | 9 | 224 |
| MD | 131 | 0 | 132 | 2 | 8 | 118 | 3 | 134 |
| ME | 4 | 0 | 190 | 0 | 3 | 186 | 0 | 190 |
| MI | 148 | 0 | 167 | 6 | 14 | 148 | 2 | 173 |
| MN | 13 | 0 | 215 | 7 | 9 | 201 | 1 | 222 |
| MO | 13 | 0 | 195 | 1 | 8 | 180 | 6 | 196 |
| MS | 5 | 0 | 7 | 0 | 5 | 2 | 0 | 7 |
| MT | 3 | 0 | 131 | 1 | 3 | 125 | 3 | 132 |
| NC | 188 | 188 | 188 | 4 | 15 | 170 | 3 | 192 |
| ND | 5 | 0 | 60 | 3 | 1 | 51 | 2 | 63 |
| NE | 32 | 0 | 38 | 0 | 4 | 25 | 4 | 38 |
| NH | 5 | 0 | 194 | 39 | 3 | 188 | 2 | 233 |
| NJ | 13 | 0 | 13 | 0 | 13 | 0 | 0 | 13 |
| NM | 14 | 0 | 88 | 4 | 4 | 71 | 7 | 92 |
| NV | 10 | 0 | 65 | 2 | 4 | 53 | 2 | 67 |
| NY | 28 | 0 | 242 | 0 | 26 | 213 | 0 | 242 |
| OH | 77 | 0 | 138 | 2 | 16 | 116 | 1 | 140 |
| OK | 11 | 2 | 87 | 9 | 6 | 70 | 2 | 96 |
| OR | 23 | 0 | 83 | 0 | 7 | 75 | 0 | 83 |
| PA | 20 | 0 | 246 | 0 | 17 | 228 | 0 | 246 |
| RI | 26 | 0 | 126 | 0 | 3 | 113 | 5 | 126 |
| SC | 11 | 0 | 134 | 6 | 8 | 125 | 0 | 140 |
| SD | 10 | 0 | 85 | 0 | 2 | 72 | 4 | 85 |
| TN | 16 | 0 | 126 | 0 | 10 | 115 | 0 | 126 |
| TX | 200 | 0 | 212 | 7 | 39 | 166 | 0 | 219 |
| UT | 21 | 4 | 96 | 7 | 4 | 90 | 2 | 103 |
| VA | 15 | 12 | 19 | 0 | 12 | 1 | 6 | 19 |
| VT | 7 | 0 | 132 | 0 | 1 | 125 | 0 | 132 |
| WA | 34 | 10 | 34 | 98 | 10 | 24 | 0 | 132 |
| WI | 128 | 0 | 131 | 0 | 8 | 116 | 3 | 131 |
| WV | 26 | 0 | 119 | 4 | 3 | 115 | 1 | 123 |
| WY | 4 | 0 | 87 | 0 | 2 | 79 | 1 | 87 |

## Reproduction and handoff

Audit evidence is in `output/audits/us_readiness_2026-11-03/`. `inventory_before.json` captures application baseline; `civic_core_*.json` and `civic_all_*.json` preserve search provenance; `source_details/` preserves detail responses; `detail_archive_manifest.json` hashes saved detail files (hashes apply to the locally serialized JSON, not original HTTP bytes). `official_feed_preflight.json` archives today's six official-feed checks and `isolated_regressions.json` records in-memory reproductions. Landing-page status is in `official_discovery_checks.json`. `test_results.txt` contains the executed suite transcript.

Audit-only commands, from the project root:

```powershell
.venv\Scripts\python.exe -B -m scripts.summarize_midterm_audit
.venv\Scripts\python.exe -B -m scripts.preflight_midterm_details
.venv\Scripts\python.exe -B -m scripts.summarize_midterm_audit
.venv\Scripts\python.exe -B -m scripts.write_midterm_audit_report
```

The preflight makes bounded public read-only requests and saves audit artifacts; it does not import votes. Existing archived details are reused, so rerunning it is not proof of current election-night freshness. Official-feed repro/probe scripts should target this dated audit directory, not overwrite yesterday's evidence. The focused suite command is recorded in the audit session and transcript; all application assertions remain unchanged.

The `proposed/` directory contains incomplete design-reference drafts retained after an edit rejection, **not runnable deployment code**. They are not wired into the app, refer to an uninstalled app identity module and unapproved reporting-basis semantics, and have not passed integration or multi-seat/geography/calling tests. Use the staged requirements above as the handoff, not a command to copy those drafts into production.

## Change boundary / approval needed

Automatic approval review rejected provider/application modifications because the prior audit request required reporting without changing application code. Temporary application edits were restored to their pre-audit contents; the audit leaves application logic, database, UI and running server unchanged. New diagnostic scripts, source evidence, this report and proposals were retained. Unrelated pre-existing work was preserved. Approval is needed before implementing stages 1–8 that modify the application or election database. **Do not describe this audit as completed scraper implementation or as confirmed full election-night coverage.**
