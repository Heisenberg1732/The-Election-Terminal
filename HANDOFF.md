# The Election Terminal — Handoff for the next Claude session

Written 2026-11-09, at the end of a long session that ran across the U.S. midterms (Nov 3, 2026) and the New Zealand general election (Nov 7, 2026).
Read this file first, then `CLAUDE.md`, then the memory index (see §14). Where this file and `CLAUDE.md` disagree, **this file describes the code as it is**;
`CLAUDE.md` still carries some aspirational wording (Leaflet, AP Elections API, Postgres) that was never built. Verify against the code before relying on either.

---

## 1. What the program is

A single-user, locally-run election map and results terminal, with a public deployment recipe for Fly.io. It shows:

- the **U.S.**: national map -> state -> county (or town / district) choropleth -> click/hover for candidate vote share, votes, % reporting. Senate, House, governors,
  other statewide offices, ballot measures, state legislatures, 2027 races (Kentucky / Louisiana / Mississippi governors, the Minnesota "Senate (Special)"), primaries and generals;
- a **world map** with ~45 countries' elections (parliamentary, presidential, referenda) each with the same three-level drill-down pattern;
- **data maps and tools**: voter registration, early voting, demographics, swing maps, margin scenarios, polls and poll grading, a news ticker, a datasheet PDF, an FAQ;
- **broadcast tooling** for election nights: a tablet-as-remote ("Broadcasting"), a display mode, Pen / Eraser / Laser drawing tools, a "Metternich" voice-navigation assistant.

The owner is **Michael** (Windows 11, VS Code, Claude Code). Treat the program as an election-night product: correctness and *never showing invented numbers* matter more than polish.

## 2. Standing rules (user instructions — do not break)

1. **No fabricated data, ever.** If a source has no figure, show "data unavailable" / nothing. Estimates must be labelled estimates and built only from real inputs.
2. **Mimic the existing architecture; do not invent new UI** (new pages / panels / components) unless the owner explicitly asks. Re-derive the current pattern from code, not from memory.
3. **The U.S. map is the reference standard.** Every other country must match its features: real sub-national data, three-level drill-down, Shade-by toggle (Candidate Strength / Flat / Votes Left), %-reporting, poll-close handling, simplified authoritative geometry, Map Key.
4. **Look for real per-locality data before settling for a national total** (CLAUDE.md "ResultsProvider" and "Multi-Country Expansion" sections have the detail and the list of country-specific rules: parliamentary rows read `Leader Name (ABBR)`; Too Early / Too Close labels; decision-desk projections; Map Key per country; baked presidential insets; parliamentary widgets in `#map-widget-layer`).
5. **Never run `git stash`.** A stash already exists (`stash@{0}`); do not add to or pop it.
6. **Nothing is committed** from the work in §12; the working tree is hundreds of modified files. Commit only when asked. Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. Never skip hooks.
7. **Restart the server only with the launcher in §9** (it disables the boot-check agent, which can commit and push).
8. Static files are cached by the browser for ~1 hour: after any `app/static/**` change tell the owner to **hard-refresh (Ctrl+Shift+R)**. Backend `.py` changes need a server restart.
9. Verify empirically (curl the endpoint, run tests, screenshot the page); report honestly what was and was not verified.

## 3. Tech stack (actual)

| Layer | What it is |
|---|---|
| Backend | Python (3.12 in the Dockerfile; the local `.venv` is the one to use), FastAPI, uvicorn, SQLAlchemy 2 (sync sessions), httpx / requests for fetching. |
| Database | **SQLite** at `data/election.db` (`DATABASE_URL` env overrides; `app/db.py`). SQLite busy timeout 30 s. Fly.io uses the same file on a volume. `*.db` is gitignored. |
| Frontend | **Vanilla JS + D3.js v7 + SVG** (loaded from a CDN in `map.html`). **Not Leaflet.** No build step. Jinja2 templates (`app/templates/base.html`, `map.html`, others). |
| Geometry | Census cartographic boundary files for the U.S. (GeoPandas / fiona / shapely), per-country authoritative GeoJSON under `app/static/data/`. |
| Live results | A swappable `ResultsProvider` (`app/services/results_provider.py`). AP was never licensed: the default is `CompositeResultsProvider` over ~20 free/scraped state providers (Clarity Elections, Enhanced Voting, NBC, civicAPI, state SoS feeds). |
| Background work | `asyncio` loops spawned in `app/main.py`'s lifespan through `app/services/job_registry.py` (`jobs.spawn_loop(...)`). ~30 jobs (see §6). No APScheduler. |
| Push to browsers | WebSocket `/ws/live` (`routes_live.py`), polling-revision nudges, remote-control relay `/ws/remote/{room}/{role}`. |
| Tests | pytest (`pytest.ini`: asyncio auto). ~190 test files in `tests/`, ~28 real-browser tests in `tests/browser/` (headless Chrome at `C:/Program Files/Google/Chrome/Application/chrome.exe`). |
| Lint | `ruff.toml`, baseline zero (see `LINT_BASELINE.md`). |
| Deploy | `Dockerfile` (python:3.12-slim), `entrypoint.sh` (seeds `/app/data` once), `fly.toml` (port 8080, volume `election_data`). |

Environment variables used: `DATABASE_URL`, `AP_ELECTIONS_API_KEY` (unused unless a subscription appears), `FEC_API_KEY`, `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` (Metternich answers only), `BC_ENR_CANDIDATE_URL`, `ISRAEL_CEC_EXPORT_URLS`, `POLL_ACCURACY_WEIGHTING`, `REMOTE_ALLOWED_ORIGINS`. `start_server.bat` expects a `.env` file.

## 4. Repository map

```
app/
  main.py                FastAPI app + lifespan (starts every background job)
  db.py                  engine/session, election-year scoping (§5)
  models/election.py     all ORM tables + enums (OfficeType, ElectionType, RaceStatus, CallBasis, PrimaryType)
  models/polling_history.py
  api/                   routes_map.py (~5,900 lines: pages + most /api JSON), routes_live.py (/ws/live, /api/ops/*),
                         routes_ticker.py, routes_calendar.py, routes_remote.py (tablet relay), routes_nz*.py,
                         routes_state_legislative.py, routes_swing_maps.py, routes_poll_grading.py, routes_metternich.py, live_send.py
  services/              ~200 modules: *_client.py (pure parsers), *_updater.py (run_forever loops), calling/projection math,
                         ticker_service.py, calendar_service.py, early_vote_*.py, polling_*.py, metternich_*.py ...
  geo/                   boundary loaders, timezone boundaries
  templates/             base.html (top bar, Settings menu, ticker, PWA tags), map.html (all panels for every country), faq/datasheet/polls pages
  static/js/             map_app.js (~39,300 lines, the whole map UI), country_key.js, ticker.js, declutter.js, remote_sync.js,
                         remote_sanitize.js, election_night_display.js, state_legislative.js, swing_maps.js, polls.js, metternich*.js ...
  static/css/style.css   one big stylesheet (+ metternich.css, swing_maps.css)
  static/data/           ~250 static GeoJSON / JSON files: every non-U.S. country's boundaries + results, polls, early vote, etc.
ingestion/               ~250 scripts: build_<country>_*.py (write static data), load_*.py (CSV -> DB), portrait_*.py, finalize_*.py, CSV inputs
tests/                   pytest suites; tests/browser/ = real Chrome tests; tests/fixtures/ = recorded responses (never hit live paid APIs)
scripts/                 operational helpers, daily check prompt (daily_election_data_check.md), audits, Task Scheduler installers
data/                    runtime data: election.db, caches, early-vote history, boundary shapefiles, backups (mostly gitignored)
output/                  audit reports, logs, PDFs
*.md (root)              ~30 dated audit / implementation notes (index in §13)
improvements.txt        11k-line plan/notes file kept by the owner and earlier sessions
```

## 5. Data model and election-year scoping

Core tables (`app/models/election.py`): `State`, `County` (also used for town / ward units in CT, VT, NH, MA, RI, DC...), `District`, `Office` (type + state + district),
`Race` (office, `election_type` PRIMARY/GENERAL, `party` for primaries, `election_date`, `status` UPCOMING/LIVE/CALLED, call basis), `Candidate`,
`ResultSnapshot` (race, nullable `county_fips`, candidate, votes, vote_pct, `pct_reporting`, `reporting_basis`, timestamp, `is_final`), `PollClose`, polling tables,
voter-registration / demographics tables, Alaska House district tables, historical county results, margin-scenario tables.

- `OfficeType` includes SENATE, HOUSE, HOUSE_SPECIAL, **SENATE_SPECIAL** (2027 Minnesota), GOVERNOR, LT_GOV, AG, SoS, BALLOT_MEASURE, OTHER_STATEWIDE, HYPOTHETICAL_MARGIN (never a real race), STATE_HOUSE (Alaska), STATE_LEG_UPPER / LOWER.
- `STATE_LEGISLATIVE_OFFICE_TYPES` are excluded from the live-results sweeps and the ticker (thousands of seats).
- **Election-year scoping** (`app/db.py`): every ORM select is filtered to one year's races. Default = 2026 and earlier; a request carrying header `X-Election-Year: 2027` sees only 2027 races. Statements can opt out with `execution_options(all_election_years=True)` (only `live_updater.cycle_years` does).
- Time zones: poll-close times are stored with explicit tzinfo and converted to ET **only at render time**. "Upcoming vs live vs called" is computed from the clock vs scheduled time, never from the presence of result rows. Split-time-zone states are handled per county (`district_timezones`, `calendar_service`).
- Seed/load order for a fresh DB is script-driven (`ingestion/load_*.py`); the DB file in `data/` is the source of truth locally and is the seed for Fly.

## 6. Live results pipeline (U.S.)

1. `app/main.py` lifespan: `init_db()`, geometry warm-up, `startup_catchup_sweep` (race-status reconciliation, uncontested legislative seats, general-candidate derivation), then `provider.start_background_tasks()` and the job loops.
2. `live_updater.run_forever` polls `get_results_provider()` for every race whose polls have closed, with lanes and an interval that tightens around poll close and backs off after calls. It writes `ResultSnapshot` rows, decides calls, and broadcasts over `/ws/live`.
3. Providers: one pure-function `*_client.py` parser (unit-tested on fixtures) + one `*ResultsProvider` class (fetch + DB/County matching). `CompositeResultsProvider` routes by state coverage (`state_results_coverage.py`). Every provider declares a **`reporting_basis`** (precincts / expected_vote / counties_reporting / source_progress / unknown) stored on each snapshot and shown honestly.
4. Calls: `race_calling_service` (arithmetic clinch + AP-style rules in `ap_style_call_service`), `call_characterization` (Too Early / Too Close), `chamber_call_counts`, `certification_windows` (final checks timed to canvass deadlines).
5. Ops endpoints: `/api/ops/live-status` (per-state fetch health), `/api/ops/jobs`, `/api/ops/us-general`.
6. U.S. progress lines: `pct_reporting`, `expected_votes_left` from `turnout_service` (historical-turnout baseline; AP-"expected vote"-style estimate, labelled as an estimate).

Background jobs started in `main.py` (names): live_results, voter_registration, polling_scheduler (one collector for U.S. + every country's polls), nz_results, poll_score_refresh, sweden, uk_holborn_stpancras, russia_duma, morocco, israel, brazil_results, us_senate_balance, us_house_balance, andorra_parties, slovenia_candidates, mongolia_candidates, switzerland_parties, bulgaria_president_results, bc_live, early_vote, alberta_referendum, serbia, us_source_watch, israel_cec_downloads, serbia_presidential, vic, datasheet, ballot_stats.

## 7. The world map and how a country is wired (the pattern to copy)

There is **no shared country abstraction**; every country follows the same hand-copied pattern in `map_app.js` + `map.html`:

1. A builder `ingestion/build_<country>_*.py` fetches the authoritative source and writes static JSON/GeoJSON atomically (`ingestion/atomic_write.py`, keep a last-good copy) into `app/static/data/`. A live feed gets a `*_updater.py` `run_forever` loop that reruns the builder.
2. Register each data file in `window.STATIC_DATA_VERSIONS` (`map.html`, `{{ static_version('data/<file>') }}`); fetch via `staticDataUrl("<file>")` so edits bust the cache.
3. Add the country's DOM blocks to `map.html` (toggle, detail panel, candidate list) and flag/label to `base.html`; CSS visibility rules in `style.css` keyed on layout classes (`.app-layout.country-mode.<country>-mode ...`).
4. In `map_app.js`: a layer group, `enter<Country>FromWorld`, `fetch<Country>*`, `render<Country>*` (map + sidebar), colour function, tooltip function, row helpers; `mode = "country"` with `activeCountryMap = "<country>"`. Add the country to the world-map highlight / tooltip dispatch lists and to the **Shade-by click handler** dispatch (§8).
5. Add the country to `COUNTRY_KEY_PROVIDERS` in `country_key.js` (**required**: `tests/test_country_map_keys.py` fails otherwise).
6. Tests: parser fixtures; data-completeness invariants.

Wired countries (`activeCountryMap` values): algeria, andorra, antigua, australia, barbados, brazil, bulgaria, canada, colombia, costarica, denmark, elsalvador, estonia, faroe, france, germany, hungary, iceland, israel, italy, japan, kazakhstan, latvia, malta, mongolia, morocco, nepal, nz, peru, poland, portugal, russia, serbia, slovakia, slovenia, spain, sweden, switzerland, thailand, uk (by-elections, Scotland, Senedd), vietnam; plus generic engines (`legislativeEventFor`, `presidentialEventFor`, `combinedEventFor`, `nationalShellActive`) that drive many 2026–2027 "shell" countries from manifests (`build_legislative_manifest.py`, `build_presidential_manifest.py`, `build_combined_manifest.py`).

Quick URL: `/?country=<ISO3>` loads a country (e.g. `?country=NZL`). `?hints=1` shows text the declutter script normally hides.

## 8. Frontend conventions (`map_app.js`)

- One IIFE-less global script (functions are page-global). Search by name; the file is too big to read — use Grep. Edit with exact-string patch scripts and run `node --check app/static/js/map_app.js` after every change.
- **Shading**: `MARGIN_TINT_RGB`/`MARGIN_CAP` + `marginShadeT(margin)` (with `MARGIN_FLOOR = 0.15`: a close race still leans visibly to its winner colour). ~35 sites repeat the tint math (a refactor to one `marginColor()` helper is a known, un-done improvement). `marginTintCss` feeds legends.
- **Shade-by modes** (`countyColorMode`: `MARGIN` "Candidate Strength", `RAW` "Flat", `VOTES_LEFT`): the toggle `#color-mode-toggle` is shown per layout via CSS lists; the click handler near the end of `map_app.js` re-renders per `activeCountryMap`. **Votes Left now shades by the NUMBER of votes left**: `votesLeftCountShade(votes, cap)` where `cap` is the biggest expected vote (counted + left) of any unit in the view (`votesLeftColorCap` US, `brazilVotesLeftCap`, `bulgariaVotesLeftCap`, `israelVotesLeftCap`, `nzVotesLeftCap`), square-root scaled; the Map Key shows real counts (`votesLeftCountKeyRowsHtml`). Maps whose source only has a share (Serbia, Alberta, Canada, early vote) still use `votesLeftShade(share)`.
- **Party rows for parliaments**: `parliamentPartyRowHtml` (line 1 votes left / % right; line 2 seats left / change since last election right) on top of `countryPartyRowHtml`; `parliamentSeatChangeHtml`, `parliamentChangeSinceLast`; `addGovernmentLabelsToLists` adds MAJORITY/MINORITY (needs "N seats" in the row).
- **Progress lines**: `reportingBarHtml(frac)` + `.reporting` text; `expected-votes-left` lines (`expectedVotesLeftHtml` for the U.S.). `app/static/js/declutter.js` hides grey explanatory text/hints (to be moved to the FAQ), **keeps** any `.reporting` line that carries a %, and appends "No votes left to count" under any "100% reporting" line.
- **Call labels**: `callStateBadgeHtml(state)`; backend decides (`call_characterization.characterize`), JS never re-derives.
- **Tooltips / cards**: U.S. county card is the look every country copies (icon, name, party, votes %, green reporting bar, "~N votes left").
- Remote display: `remote_sanitize.js` strips scripts/handlers from mirrored HTML; only `toggleRemoteBroadcast()` and `toggleFullscreen()` inline handlers survive — do not change those onclick strings.
- `localStorage`-style state is minimal; navigation state lives in URL params (`?country=`, `?office=`, `/state/{fips}?race=`).

## 9. Running, restarting, verifying (Windows)

- Interpreter: `./.venv/Scripts/python.exe` (never the system Python). Local server: `http://localhost:8000` (Fly uses 8080).
- **Restart procedure used all session** (the boot check must not fire):
  1. Kill the listener on 8000: `Get-NetTCPConnection -LocalPort 8000 -State Listen | % { Stop-Process -Id $_.OwningProcess -Force }`. (A stale `cmd /k uvicorn` the owner started can hold the port and silently serve old code — kill it too.)
  2. Start `run_server.py`-style launcher: it sets `app.services.boot_check.maybe_trigger_boot_check = lambda: False`, then `uvicorn.run("app.main:app", host="0.0.0.0", port=8000)`. (The launcher lives in the session scratchpad; recreate it — 6 lines.) The boot check is on a 20-hour cooldown via `scripts/.last_boot_check`, but do not rely on that.
  3. Poll `curl -s -o /dev/null -w "%{http_code}" localhost:8000/api/ops/live-status` until `200` (startup 20–40 s).
- The owner also has `start_server.bat` / `scripts/keep_server_running.ps1` for their own use.
- **Tests**: `./.venv/Scripts/python.exe -m pytest tests -q --ignore=tests/browser` (full suite is slow; run the relevant files). Browser tests: `tests/browser/` (they spawn their own server on a spare port, or use `ELECTION_TEST_SERVER_URL`). Do not run `pytest` from the repo root without `tests` (it collects `output/`).
- **Screenshots / DOM checks**: headless Chrome through the DevTools protocol (`websockets` + `chrome --headless=new --remote-debugging-port=NNNN --user-data-dir=<fresh dir>`), or `--screenshot`. Use a fresh profile dir each run; kill stray headless Chrome processes if one fails to start.
- Patching big files: write the edit as a Python script with exact `old -> new` pairs, assert each `old` occurs exactly once, then `node --check`. Avoid giant bash heredocs (quoting mangled regexes repeatedly); use the Write tool for scripts.
- Playwright MCP and `example-skills` (frontend-design, webapp-testing, ...) were installed at the end of the session; they only appear in a *new* session (`/mcp`, type `/`).

## 10. Subsystems worth knowing

- **Ticker** (`ticker_service.py`, `routes_ticker.py`, `ticker.js`): priority-ordered items (called key races, live, poll closes, headlines from `ingestion/headlines.csv`). Polling stories are deliberately excluded from the U.S. ticker. `ticker_interrupt` over `/ws/live` flashes new calls.
- **Calendar / poll closes** (`calendar_service.py`, `election_calendar_service.py`, `ingestion/election_calendar.csv`, `/api/election-calendar`). Index cross-check: `python -m ingestion.sync_election_index --check`. See the `election-night-ops` skill.
- **Polling**: `polling_scheduler.py` is the one collector (U.S. Wikipedia sweep + every country's polls), `polling_service.py`, pollster grading (`pollster_grading_service.py`, `/polls/grading`), `ingestion/collect_us_polls.py` (original toplines), `polling_review_queue.py`.
- **Early voting map** (Data Maps & Tools, `/?office=EARLY_VOTE`): civicAPI + NBC + official NC/FL, `early_vote_collector.py` daily; see the memory note and `EARLY_VOTE_PARTY_COVERAGE.md`. Counts are ballots by registered party, never votes; missing counts are never filled.
- **Swing Maps** (`swing_maps.py`, `SWING_MAPS.md`), **margin scenarios** (`margin_scenario_service.py`, hypothetical office type), **voter registration**, **demographic maps**, **datasheet PDF**, **state legislature** maps and balance of power (`routes_state_legislative.py`, `build_state_legislative.py`).
- **Remote / tablet** (`routes_remote.py`, `remote_sync.js`, `remote_guard.py`): the tablet is the "control" device, the PC the "display"; Settings menu -> "Turn Broadcasting On"; a LIVE badge shows only while broadcasting. Tablet reaches the PC at the PC's LAN address on port 8000 (server binds 0.0.0.0).
- **Election-night display / drawing tools**: `election_night_display.js` (lighter tint for uncalled leads, solid for calls), Pen / Eraser / Laser tools in the map toolbar.
- **Metternich** (`metternich*.py/js`, `METTERNICH.md`): voice navigation assistant, addresses the user as "Boss"; optional Anthropic answers (read-only).
- **Portraits**: `python -m ingestion.portrait_tool` (discover -> publish -> review visually -> `unpublish` on defects). Transparent 512x256 cutouts in `app/static/images/portraits/<QID>.png`; identity verified against Wikidata; freely licensed Commons only; credits in `portrait_credits.json`; never hotlink. Pilot of 12 done; backfill of ~282 opaque files still open.
- **Calling math**: `ap_style_call_service` (U.S.), `race_calling_service` (clinch rules), `vote_projection.py` + `seat_projection.py` (decision-desk model: 99.5 % to call, 95 % to withdraw; uncalibrated conservative error scales, say so), `country_calls.py`, `call_characterization.py`. Wired for Serbia, Brazil, Israel; New Zealand has characterization only.
- **Source freshness / health**: `static_freshness.py`, `data_generations.py`, `us_source_watch.py`, `live_ops_metrics.py`.

## 11. New Zealand (the most recent country work)

- Files: `ingestion/build_nz_election_results.py` (static base, polls, party table), `app/services/nz_results_client.py` (parses the Electoral Commission XML feed `https://media.election.net.nz/xml/` — **the feed returned 404 on 2026-11-09, so the app serves the last received data from 2026-11-07 14:45 UTC, flagged stale**), `nz_results_updater.py` (loop), `nz_results.py` (merge, electorate calls, characterization), `nz_vote_estimate.py` (national estimate of the outstanding vote using the 2023 valid-vote rate x current enrolment), `nz_voting_places.py` + `routes_nz_places.py` (per-voting-place API, **deliberately not shown in the UI**), `routes_nz.py` (`/api/nz/results`).
- 131 seats in the current data (120 + overhang): 64 general + 7 Māori electorates, 60 list seats. Party-vote rows show votes/%, seats and change vs 2023; **party rows are no longer clickable** (the party-list popup was removed on request).
- Electorates (single-member): winners are called by `electorate_call` (lead vs remaining places/special-vote margin) and shown with a **WINNER** label on the winner's row (card and hover; the old "X wins the electorate" line was removed). Shading: Candidate Strength, Flat (leader's solid colour), Votes Left (count-based, §8). Electorate "votes left" is an **estimate**: counted votes scaled by (voting places not reported + the national special-vote share ~17.6 %), because the Commission publishes the outstanding vote nationally only. The 2023 per-electorate turnout page blocks automated requests (403), so a real per-electorate estimate is not built; if the owner can supply those figures it can be.
- National classification: `callCharacterization` = Too Close to Call (82.4 % of the expected vote counted, special votes outstanding). **No government call is made**: no party can be called a majority, and special votes are unbounded. As of the data: National 42, Labour 36, Greens 16, ACT 13, NZ First 12, Opportunity 7, Te Pāti Māori 5; majority = 66 of 131; a National-ACT-NZF bloc is 67, Labour-Greens-TPM is 57 (64 with Opportunity). Several outlets reportedly called it for Labour; the app's data does not support that, and this was told to the owner.
- Seat panel `#nz-partylist-panel` rides in `#map-widget-layer` (dashed frame, centred in the Pacific, placed clear of controls).
- Tests: `tests/test_nz_results.py`, `test_nz_party_rows.py`, `test_nz_vote_estimate.py`, `test_nz_voting_places.py`, `tests/browser/test_nz_results.py`.

## 12. What changed this session (all uncommitted)

Work done across the last context window, by the owner's requests, in order: U.S. ticker (polling removed, battleground results); tablet link + Broadcasting moved into Settings with a LIVE indicator; 2027 "Senate (Special)" (Minnesota) map; NZ electorate card/hover/abbreviations/seat panel/green fill/party-vote seats/winner calls; the shared parliamentary two-line party row across ~16 countries; margin-shade floor (15 %); NZ Shade-by buttons; Votes-Left-by-count scale for the U.S., Brazil, Bulgaria, Israel, NZ; Too-Close classification for NZ; "% counted + votes left" on every panel (Serbia's was hidden by `declutter.js`, fixed); `/simplify` cleanup (shared helper reuse, per-render caps, dead NZ party-list code removed). Earlier in the same window: state legislative calls, Louisiana runoff / RCV rules, call-line pills, laser tool.

`git status` shows ~hundreds of `M` / `MM` files and `git log` has 53 commits, last `19402c6`. Review with `git diff --stat` before committing; commit in logical groups only when asked.

## 13. Existing documents (read the relevant one before touching that area)

`CLAUDE.md` (rules, data-source policy, country checklist) · `CODEBASE_AUDIT.md` (Oct 21 audit and plan) · `US_ELECTION_IMPLEMENTATION_2026-11-03.md`, `US_ELECTION_READINESS_2026-11-03.md`, `US_ELECTION_SCRAPER_AUDIT.md`, `US_ELECTION_COVERAGE_UPDATE_2026-11-03.md` (U.S. live-results sources and verified gaps) · `NZ_LIVE_RESULTS.md`, `NZ_ELECTION_READINESS_AUDIT.md` · `BROADCAST_AND_MAP_PERFORMANCE.md`, `UI_RESPONSE_AUDIT.md`, `LIVE_RESULTS_LATENCY_UPDATE.md`, `LIVE_RESULTS_DISPLAY_UPDATE.md`, `MAP_NAVIGATION_MOTION.md` · `ELECTION_NIGHT_DISPLAY_AUDIT.md` · `EARLY_VOTE_PARTY_COVERAGE.md` · `SWING_MAPS.md` · `METTERNICH.md` · `US_POLLING_AUDIT.md`, `POLL_GRADING_HISTORY_UPDATE.md`, `QUANTUS_INSIGHTS_*.md`, `scripts/US_POLL_COLLECTION.md` · `STATE_LEGISLATIVE_RESULTS_UPDATE.md` · `CALENDAR_POLLING_TIMES_VERIFICATION.md` · `LINT_BASELINE.md` · `STAGE4_DB_TRIAGE.md` · `VOTER_REGISTRATION_REFRESH.md` · `scripts/ISRAEL_CEC_ACCESS.md` · `scripts/PORTRAIT_*.md` / `US_PORTRAIT_IDENTITY_CORRECTIONS.md` · `improvements.txt`.

## 14. Skills, memory, tooling for Claude

- Project/user skills: `election-night-ops` (restart, health, pre-flight, triage), `new-country-map` (parity checklist for a new country or stage), plus `dataviz`, `code-review`, `simplify`, `plugin-authoring`, and (new session) `frontend-design`, `webapp-testing`, Playwright MCP.
- Memory: `C:\Users\Micha\.claude\projects\c--Users-Micha-Documents-AI-Projects-The-Election-Terminal\memory\MEMORY.md` indexes notes on architecture, call characterization, vote projection, early-vote map, portraits, and the "mimic architecture / no new UI" and country-presentation feedback rules. Those notes were true when written — verify names before using them.

## 15. Known issues and open work

- **Failing tests at the end of the session** (several pre-date this work; none were fixed because they were out of scope):
  `tests/test_call_characterization_countries.py` (two Israel tests: `KeyError: 'name'` in `ingestion/build_israel_election_results.py:656`, a fixture without party names), `tests/test_collect_us_polls.py` (4), `tests/test_country_polls.py::test_spain_build_averages_and_attaches_leaders`, `tests/test_election_calendar_general_2026.py` (FL / ND split-state close), a source-registry text assertion ("Verified Nov 3 general endpoints ... 6"), `tests/test_parliament_parity.py` ("Outgoing Parliament" text for Spain). Re-run before assuming they still fail. The browser suite was not fully re-run after the last UI changes.
- NZ: the Commission feed is gone/404; special votes arrive later (official results ~2-3 weeks). Re-run the builder / watch `nz_results_status.json` when results change. Per-electorate outstanding-vote estimate is uniform in spirit (see §11).
- NZ call line: `nz_results.py` labels a stale feed "live" while special votes are incomplete (so Too Close shows). A cleaner design is a separate `complete` input on `characterize`; not done.
- Shade-by for Serbia / Alberta / Canada / early vote is by share, not count (no vote counts in those sources).
- Margin shading math is duplicated at ~35 call sites; `declutter.js` post-processes text instead of the renderers emitting "% counted · votes left" themselves; both are refactors worth doing when the tree is committed and stable.
- Canada BC and Australia live panels have a % but no votes-left estimate (sources publish no totals).
- `map_app.js` (~39k lines) and `routes_map.py` (~5.9k lines) are monoliths; there is no split.
- Static data refreshes only while the server runs (Fly scales to zero unless `min_machines_running` is set).
- Upcoming elections to expect: Slovenia (Nov 29), Victoria (Nov 28), 2027 U.S. governors (KY, LA, MS) and the Minnesota special; Spain municipal-date data exists.

## 16. How to start a new session well

1. Read this file, `CLAUDE.md`, the memory index; run `git status --short | head` and `git log --oneline -5`.
2. If the owner reports something looks wrong: reproduce in headless Chrome or with `curl localhost:8000/api/...` first; check the server is the current code (the stale-uvicorn trap in §9).
3. Match an existing country / panel's pattern; never add new UI unprompted; never invent a number.
4. After changes: `node --check`, relevant pytest files, a screenshot or DOM probe, then tell the owner what was verified and to hard-refresh.
