# Upcoming election scraper audit

Verified November 9, 2026. Public, free sources only; no media credentials or paid feeds were used. Existing map layout, styling, and interaction conventions are preserved.

**This is not a blanket live-readiness certification. Louisiana's public protocol was verified; Victoria's 2026 pages remain unpublished; Spain and South Sudan still lack a verified public results adapter. Source discovery is running, but discovery does not ingest votes.**

## Calendar and current readiness

These are the four remaining dated 2026 events in the application's calendar. Times below use America/New_York on the election date, including daylight-saving conversion.

| Event | Scheduled close | Eastern time | Readiness |
|---|---|---|---|
| Victoria, November 28 | 18:00 Australia/Melbourne | November 28, **2 a.m. EST** | Assembly scraper strengthened; Council collection added. Tested on real 2022 public HTML, not yet on unpublished 2026 returns. |
| Spain, November 29 | 20:00 mainland; 20:00 Canary Islands | **2 p.m. / 3 p.m. EST** | Schedule and decree allocations verified. **Public Congress/Senate live ingestion is not ready.** |
| Louisiana House runoffs, December 12 | 20:00 America/Chicago | December 12, **9 p.m. EST** | Date-scoped SOS adapter installed; fifth- and sixth-district runoffs loaded. December source files not published yet. |
| Republic of South Sudan, December 22 | **Unverified** | **Unknown** | NEC public-source watcher installed. **No verified production results feed or polling hours found.** |

Sources: [VEC election information](https://www.vec.vic.gov.au/voting/2026-state-election), [Spanish election authority](https://infoelectoral.interior.gob.es/es/proceso-electoral/preguntas-frecuentes/resultados-electorales/), [Louisiana SOS schedule](https://www.sos.la.gov/elections-voting/election-dates), [South Sudan NEC FAQ](https://nec.gov.ss/frequently-asked-questions/).

## Louisiana: implemented fixes

The official public graphical site exposes a JSON protocol; no API account is required:

`https://voterportal.sos.la.gov/ElectionResults/ElectionResults/Data?blob=ElectionDates.htm`

Its public JavaScript and actual November returns established these paths:

```text
ElectionDates.htm
YYYYMMDD/RacesCandidates_Multiparish.htm
YYYYMMDD/Votes_Multiparish.htm
YYYYMMDD/ParishesInElection.htm
YYYYMMDD/VotesParish/Votes_NN.htm
```

Implemented in `app/services/louisiana_results.py`, registered in the existing provider factory:

- Require the race's exact date in the source index and use its date folder. Never substitute the source's default November election for December.
- Match district, candidate name, party and the complete roster. Refuse ambiguous or changed rosters.
- Use `ingestion/louisiana_parish_codes.csv`, verified against all 64 SOS parish names and the application's geographic IDs. SOS parish codes are **not** FIPS codes.
- Keep district totals if parish metadata/requests fail. Bound concurrent requests to four and bound local enrichment waiting; completed local data is cached and subsequent passes catch up.
- Deduplicate concurrent requests; cancellation cannot permanently pin a completed request or prevent refreshing it. Close owned tasks/HTTP clients on shutdown.
- Keep precinct reporting distinct from estimated votes counted. Do not treat the source's sentinel `1900-01-01` timestamp as a real publication time.
- Require the source's official-results flag for certification. A candidate's `Elected` flag or 100% precinct reporting does not certify the race.
- Route non-November elections directly through their date-scoped provider instead of the November-only NBC fast lane.

The SOS November file explicitly marks two finalists in **both** House districts 5 and 6. The program had only district 5. The idempotent importer `ingestion/load_louisiana_runoffs.py` verified those source decisions and loaded the missing district-6 runoff:

| District | Program race ID | Sourced finalists | December snapshots after import |
|---|---|---|---|
| 5 | 10030 | Gabe Firment; Patricia Moore | 0 |
| 6 | 10032 | Blake Miguez; Chauna Banks | 0 |

Names/portraits are copied from existing first-round candidates after source matching. November totals, calls, and historical results were not overwritten. The sourced roster is retained in `ingestion/louisiana_runoff_rosters_2026.json`. Rerun the importer if a future data reload removes the runoff rows.

Live public probe: the November index and files responded, but **December 12 was absent from the index**, and the December vote files returned 404. The adapter correctly returned unavailable, without importing November counts. Its future-date integration tests use clearly identified synthetic December transports; these do not prove election-day publication.

**Additional coverage gap:** the official schedule also lists a December 12 state-Senate district-14 special primary and a conditional January 9 general election. That contest is absent from the database. The new adapter declares **House coverage only**, not blanket Louisiana legislative, statewide, local-contest, or proposition coverage. A single-parish contest needs the SOS `RacesCandidates/ByParish_NN.htm` metadata, a verified candidate roster, the correct stage, and dedicated testing before being enabled. This gap has not been silently marked ready.

## Victoria: implemented fixes and limits

Files: `app/services/vec_client.py`, `ingestion/build_vic_live_results.py`, `app/services/vic_updater.py`, `app/main.py`, `app/static/js/map_app.js`.

- Discover only a 2026 results link published by VEC, accepting absolute/relative links and normal HTML quoting. Reject foreign hosts and redirects from a current-election URL into another year.
- Reject pre-close rehearsal counts and all-zero placeholder rows.
- Replace serial district fetching with four concurrent workers. Keep last-good districts on empty, invalid or failed responses; unchanged results do not cause another publication.
- Collect Council-region first preferences and explicitly declared STV winners by following the current election's own region links. Require declared winners to match that region's candidate table. Do not award seats from first-preference leads.
- Store Council counts under `council.regions` in the same results document: eight regions and 40 seats, with finality requiring all five declarations in every region. The existing map still presents the Assembly; this update does **not** add a Council selector or region map.
- Election-day/next-day refresh delay is 60 seconds **after each sweep completes**, not a guaranteed 60-second end-to-end latency. Subsequent counting checks run every ten minutes for two weeks. Network delays can lengthen a sweep.
- Broadcast real file changes and refresh open Australian views. Add a one-minute visible-view fallback, cache expiry, HTTP/schema checks and shared in-flight requests. Retain district selection and the last good map on failures.
- Track the worker and heartbeat through the job registry so shutdown/health can account for it.

**Remaining publication check:** [VEC's results index](https://www.vec.vic.gov.au/results/state-election-results) currently links older elections, not 2026. Both parsers were tested using real 2022 page fragments. Once the 2026 index appears, verify page layout, current candidate rosters, two-candidate-preferred timing and all 88/8 units against it. Retain the existing data if the format changes.

The [2026 VEC media handbook](https://www.vec.vic.gov.au/-/media/3b5197f380b84c80bb43ca9b612da336.pdf) describes a separate authorised results feed and a November 25 trial. That feed was not used or represented as publicly accessible. Assembly `election.final` continues to describe the Assembly; Council completion is separate.

## Spain: verified groundwork, live ingestion still blocked

- Rechecked [Real Decreto 806/2026](https://www.boe.es/buscar/doc.php?id=BOE-A-2026-20742). Updated the stale assertion that its decree was still pending.
- Matched all 52 published Congress allocations to existing province IDs, with an exact sum of 350. Saved provenance in `app/static/data/spain_congress_magnitudes_2026.json`; populated only seat magnitudes and decree metadata in the existing results file, leaving vote totals empty.
- Updated the shell builder to validate and reuse those sourced allocations. Congress remains separate from candidate-based Senate counting. Do not use the shell builder to refresh live counts: it creates a pre-results shell.
- The official [October 21 media-feed notice](https://www.interior.gob.es/opencms/es/detalle/articulo/Dispositivo-de-recepcion-de-resultados-provisionales-para-las-Elecciones-Generales-del-29-de-noviembre-de-2026/) explicitly requires authorised access. Credentials are scheduled for November 17 and trial files for November 18. No account was requested and no credentials/security workarounds were attempted.
- Direct Interior public-page requests returned 403 from this machine during the final discovery check. Public RTVE pages were reachable, but they did not establish a usable 2026 Congress/Senate data contract. Previously probed guessed future host/path variants were not promoted into configuration.

**Release blocker:** build and verify an adapter against an actually published public 2026 endpoint/table. Validate date, chamber, province/Senate constituency, full candidate/list identity, votes, counting denominator, source timestamps and finality. Wire accepted batches into existing map, detail/sidebar and refresh rendering: the present Spain UI still contains pre-election rendering, so merely downloading a file will not complete this integration. Do not accept 2023 comparison results, opinion polls, other 2026 regional elections, or rehearsal data.

## South Sudan: attempted public discovery, no usable count feed found

The [NEC FAQ](https://nec.gov.ss/frequently-asked-questions/) and its [registration statement](https://nec.gov.ss/press-statement-on-false-reports-about-voter-registration/) identify December 22. NEC pages are publicly reachable. Checked the website, linked materials, and legislation-download pages; no production tally protocol or published 2026 polling-hours notice was found.

The 2012 act download was an image-only scan, not a machine-readable results feed. A search-indexed document whose filename suggested a 2023 amendment contained older act text; it was not used to invent a closing hour.

The implementation attempts bounded public NEC discovery and retains newly discovered official result/time links for review. **It does not yet ingest South Sudan vote counts, shade units or turn announced candidates into an official nominated roster.** There is no honest parser test against an unpublished NEC count format.

The existing map is ten reference states, while NEC also identifies three administrative areas. Do not distribute national results to the ten states or silently omit/merge administrative areas. A proper implementation still needs:

1. A dated official polling-hours notice, including any extensions and overseas arrangements; then convert Africa/Juba using the device's timezone.
2. The actual presidential candidate roster, first-round/runoff identity and a public tally source.
3. A source-verified crosswalk for reporting geography, including administrative areas and unallocated ballots.
4. A tested parser, last-good atomic publication and integration with map, hover/detail breakdowns and national totals. The current generic presidential view is a pre-election shell, not a live renderer.

Until these exist, hours stay null and readiness stays false. Page availability and a planned election date alone are insufficient.

## Automatic public-source checks

New supervised job: `upcoming_election_sources`.

- Implementation: `app/services/upcoming_election_watch.py`.
- Operator status: **`/api/ops/upcoming-elections`**.
- Persistent evidence: `data/upcoming_election_sources.json`.
- Hourly now; every five minutes near these election dates and through their counting windows. Result-ingestion cadences remain separate.
- Public host allowlist, validation before following redirects, request timeouts, response-size cap, bounded concurrency and conditional requests.
- Records reachability, check/success times, body changes, candidate links and source errors. On failure, prior evidence remains explicitly stale. A link is never automatically called an election-day feed.
- No AI model/API calls or paid services are used. This consumes ordinary network/CPU resources, not coding-assistant credits.

Run a manual check with:

```powershell
.venv/Scripts/python.exe -B -m app.services.upcoming_election_watch
```

The program must be running for its background checks to execute.

## Wider upcoming inventory

`output/audits/upcoming_readiness_2026-11-09/calendar_after.json` contains the full current inventory, including **20 dated 2027 calendar entries** plus undated events. A map shell, polling updater, candidate updater or calendar row is not a live-results scraper.

The 2027 entries include Kyrgyzstan, El Salvador, Finland, France (two rounds), Burundi (two rounds), Mexico, Kenya, Palestine, Argentina, Prince Edward Island, Manitoba, Northwest Territories, Alberta, and five U.S. calendar entries. No blanket 2027 readiness claim is made: country-specific public production protocols, confirmed dates where still provisional, roster/geography mappings, chamber/round rules and delivery into each renderer require their own release checks. Existing 2026 BC or Alberta referendum collectors do not prove coverage of different 2027 provincial elections; November-only U.S. bindings do not cover the 2027 election calendar.

## Validation and deployment evidence

- **208 targeted regression tests passed**, covering providers, live priority routing, Louisiana roster import, VEC parsing/retention, source monitoring, Spain, calendar rendering, race rules and event-loop responsiveness. JUnit: `output/audits/upcoming_readiness_2026-11-09/targeted_tests.xml`.
- Final focused recheck after cleanup/scope tightening: **49 passed**.
- Isolated browser test: updated selected Victoria district in place, preserved navigation/selection, retained last good data on HTTP 503, and recorded **zero page errors**. `browser_check.json` and its executable script are in the same audit directory. Simulated browser results were never published to application files/database.
- Changed/new Python files passed the repository's Ruff correctness rules, excluding the unchanged pre-existing semicolon violations in `live_priority.py`; the added routing guard introduces no new violation there.
- A separate broader calendar suite found one existing Alaska policy/test mismatch: `test_election_calendar_general_2026.py` expects the last close for Alaska while current configured policy uses its first close. This task did not alter Alaska policy, November 3 configuration or that service. It is not evidence that the new runoff/NEC timing checks failed.
- Actual public source probes and captured HTML/JSON are under `output/audits/upcoming_readiness_2026-11-09/raw/`. Real historical fixtures are labelled historical; future-date fixtures are labelled synthetic.
- A consistent SQLite backup made before the roster import is at `output/backups/upcoming_scrapers_20261109/election_before_runoff_seed.db`; specific pre-edit source backups are under that directory too. Do not restore the whole database over newer live results merely to undo an added roster.
- Restarted the normal server with ordinary collectors enabled and the coding-agent boot hook suppressed. Verified HTTP availability, the new operator endpoint, both new/updated jobs running, and the served Spain metadata/350-seat allocation. The independent Morocco collector reported an existing missing `morocco_client.fetch_wikitext` function during startup; that completed-election pipeline was not changed in this task and needs separate repair.

The hard remaining release gates are the unpublished/unverified production formats, Spain's live rendering integration, South Sudan's hours/roster/geography/results, and the explicitly noted extra Louisiana special-election gap. Do not describe these as ready until they have passed their real-source end-to-end checks.
