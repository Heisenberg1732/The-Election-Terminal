# CLAUDE.md — 2026 Midterms Interactive Election Map

This file gives Claude (via Claude Code) the context and instructions needed to build,
extend, and maintain this project. Read this file in full before making changes.

## Project Overview

A Python web application that displays an interactive map of the United States showing
2026 midterm election races (U.S. Senate, U.S. House of Representatives, and statewide
offices such as Governor, Attorney General, Secretary of State, etc., where applicable).

Core interactions:
1. National map view — states shaded/colored by race status or leading candidate.
2. Click a state → drill down to a county-level choropleth for that state's races.
3. Click/hover a county → see vote share by candidate for the selected race.
4. Toggle between **primary** and **general** election views.
5. If an election hasn't happened yet, show the scheduled date and poll-closing time
   (Eastern Time, converted from local close time).
6. Once polls close in a state, the app pulls live results and updates the map and
   county detail views automatically (near-real-time, not simulated).

## Tech Stack

- **Backend**: Python 3.11+, FastAPI (async, plays well with polling/websockets).
- **Frontend rendering**: Server-rendered Jinja2 + Leaflet.js for the interactive map,
  OR Plotly Dash if we want to stay closer to pure Python — decide based on how much
  custom interactivity (state→county drill-down, live patching) is needed. Leaflet.js
  gives more control over click-to-zoom county drilldowns and is the default choice.
- **Geospatial data**: GeoPandas + US Census Bureau TIGER/Line shapefiles (state and
  county cartographic boundaries, simplified resolution for web performance).
- **Data store**: PostgreSQL (or SQLite for local dev) for races, candidates, results,
  and election calendar data. Redis (optional) for caching live result polls.
- **Scheduling / live updates**: APScheduler (or a simple asyncio background task) to
  poll results feeds at an interval that tightens as a state's poll-close time
  approaches, then pushes updates to connected clients via WebSocket or Server-Sent
  Events.
- **Testing**: pytest, with fixtures using recorded/fake API responses — never hit
  live paid endpoints in CI.

## Data Sources (must be wired up, not hardcoded)

Election data changes constantly and must come from live sources, not from training
data or assumptions baked into code:

- **Live results**: The Associated Press Elections API is the industry-standard feed
  for real-time race calls and vote counts, and is what most news organizations
  license for this purpose. This requires a paid AP Elections API subscription/key.
  Design the results-fetching layer behind an interface (`ResultsProvider`) so a
  different provider (e.g., a state Secretary of State feed, or a project like
  OpenElections for historical/certified data) can be swapped in.
  **Every new state-specific `ResultsProvider` must be designed for real
  county-level coverage from the start, not statewide-only with county support
  added later.** Before writing a scraper's first version, actively look for the
  source's own real per-county/per-locality data — a nested breakdown in the same
  JSON payload, a per-county drill-down page, an embedded map/tooltip, a detail
  endpoint alongside the summary one — the same way `florida_client.py`,
  `alaska_client.py`, `kansas_client.py`, and `enhanced_voting_client.py` all
  ended up finding one (in every one of those cases the real per-county data
  existed and simply hadn't been looked for yet). Resolve county names to this
  app's real `County.fips` rows (by name, or directly when the source's own id
  scheme already encodes the FIPS suffix, as Virginia's Enhanced Voting feed
  does) — never guessed or invented. Only skip county-level wiring, and say so
  explicitly in the provider's docstring, when you've actually confirmed (by
  fetching the real source, not by assuming) that no real per-county data exists
  at all yet — e.g. Wyoming's election-night PDF, which is genuinely
  statewide-only until county canvassing certifies weeks later.
- **Race calendar / candidates / office list**: Pull from a maintained reference
  source (e.g., Ballotpedia's API/data exports, or hand-curated + periodically
  verified data) rather than hardcoding candidate lists, since these change up to
  and past filing deadlines.
- **Election dates & poll closing times**: Maintain a `election_calendar` table keyed
  by state, keeping (a) primary date, (b) general date, (c) local poll-close time,
  (d) time zone, including states that span multiple time zones (e.g., KY, FL, IN,
  MI, ND, SD, TX, KS, NE) where poll close differs by county. This table should be
  sourced from each Secretary of State and reviewed for accuracy — don't assume
  standard times, since these vary and occasionally change by state legislation.
- **Geographic boundaries**: US Census Bureau Cartographic Boundary Files (state and
  county levels, 2024 vintage or later `cb_*_us_county_500k` etc.).

**Do not hardcode which seats are up, who is running, or results into source code.**
2026 is a live cycle at the time this project is being built (current date context:
mid-to-late 2026). Any of this baked into code will be stale or wrong. All of it
belongs in the database, refreshed by ingestion scripts.

## Data Model (suggested)

```
State(fips, name, abbr, timezone_ids[])
County(fips, state_fips, name, geometry)
Office(id, type[SENATE|HOUSE|GOVERNOR|OTHER_STATEWIDE], state_fips, district?)
Race(id, office_id, election_type[PRIMARY|GENERAL], party? (for primaries), election_date, status[UPCOMING|LIVE|CALLED])
Candidate(id, race_id, name, party, incumbent bool)
ResultSnapshot(id, race_id, county_fips?, candidate_id, votes, vote_pct, pct_reporting, timestamp, is_final)
PollClose(state_fips, election_date, local_close_time, timezone, notes)  -- supports split time-zone states
```

`ResultSnapshot.county_fips` is nullable: statewide/district totals get null,
county-level rows populate the drill-down view.

## Application Flow

1. **National view**: `GET /` renders the US map. States are colored by:
   - Gray/neutral if the relevant race hasn't happened yet (with a tooltip showing
     date + poll-close time in ET).
   - A "live" indicator/pulsing state once polls have closed and partial results
     are in.
   - Final party color once a race is called.
2. **State drill-down**: `GET /state/{fips}?race={race_id}` renders county-level
   geometry for that state, choropleth by county vote share/leader for the selected
   race. Include a race-and-election-type selector (Senate / House district / Gov /
   etc., Primary / General) since a state can have many concurrent races.
3. **County detail**: clicking/hovering a county shows a panel with vote share per
   candidate, votes counted, and % reporting for that county.
4. **Live updates**: a background job (`services/live_updater.py`) polls the
   `ResultsProvider` for any race whose `PollClose` time has passed and status isn't
   `CALLED`. New snapshots are written to the DB and pushed to open client sessions
   via WebSocket so the map/county panels update without a full page reload.
5. **Primaries**: identical UI pattern, filtered by `election_type=PRIMARY`, and
   scoped by party where relevant (open vs. closed primary states should be reflected
   in the UI, e.g. labeling "D Primary" / "R Primary" tabs).

## Suggested Project Structure

```
app/
  main.py                  # FastAPI app entrypoint
  api/
    routes_map.py          # /, /state/{fips}, /race/{race_id}
    routes_live.py         # websocket/SSE endpoint for live updates
  models/                  # SQLAlchemy models per the data model above
  services/
    results_provider.py    # abstract interface + AP implementation
    calendar_service.py    # election dates / poll close time logic, timezone math
    live_updater.py         # background polling + push scheduler
  geo/
    load_boundaries.py     # ingest Census TIGER/cartographic files into DB/GeoJSON
  templates/                # Jinja2 templates
  static/
    js/map.js                # Leaflet map, click handlers, WS client
    css/
  ingestion/
    load_calendar.py         # populate election_calendar/PollClose from SoS data
    load_races_candidates.py # populate races/candidates from reference source
tests/
  test_calendar_service.py
  test_results_provider.py
  fixtures/
CLAUDE.md
README.md
requirements.txt
```

## Key Implementation Notes

- **Time zones**: Always store poll-close times with explicit tzinfo and convert to
  ET only at render time — never store pre-converted ET values, since DST and
  county-level split-timezone edge cases are easy to get wrong otherwise.
- **"Not yet happened" state**: Compute this by comparing `now()` to the race's
  election_date + poll close time, not by the mere presence/absence of result rows,
  since a feed outage shouldn't make a completed election look "upcoming."
- **Partial data**: Vote share displays must show `% reporting` alongside vote share;
  never imply a result is final until the provider marks it `is_final` / called.
- **Rate limits & cost**: Live results providers are typically paid and rate-limited.
  Poll less frequently for races far from close, more frequently in the hours around
  poll close, and back off once a race is called.
- **Accessibility/perf**: Simplify county geometries (Douglas-Peucker or Census's
  500k/5m cartographic boundary files) so the map stays responsive; don't ship
  full-resolution TIGER/Line geometry to the browser.
- **U.S. cycles beyond 2026** (2027, 2028): same tables, one election year per request (`X-Election-Year`, `app/db.py`). One `Office` row carries every cycle's
  races, so (a) a rule that walks `office.races` must stay in one year (`race_calling_service.same_cycle_races`), (b) 2026 facts on the row (key race,
  Senate class, background note, previous party) apply to 2026 only, and (c) a 2027 or 2028 race (primary or general) lists declared candidates, never an
  uncontested winner, until 60 days out (`ballot_unsettled`). Who is on them is kept current by the declared-candidates updater (see "Upcoming elections list everybody"). 2028 primaries: `ingestion/primary_dates_2028.csv` (one dated, sourced row per state; edit it
  when a state moves its date). 2028 data: `python -m ingestion.build_us_2028`, the loaders it names, then `--prune` (candidates no longer listed) and
  `--photos` -- and all of it again on the server. **Do not run `--prune` any more**: the declared-candidates updater owns who is listed (the old prune removes people it added). A special election has
  primaries only where `ingestion/special_primaries_2028.csv` cites the statute that nominates at the regular primary (Tennessee's 2028 Senate special: 3 Aug 2028, Tenn. Code 2-16-101(a)); the others set theirs when the vacancy occurs.
  The 2028 U.S. map names the usual menu "Other Election Maps" and adds "Presidential Election Maps" (General Election, Democratic Primary, Republican Primary: `PRESIDENTIAL_MAPS`
  in `map_app.js`): maps with nothing to open, with the declared candidates in the right sidebar (`syncUsPresidentSidebar`). The **general election is an electoral-vote map** (`syncElectoralMap`; `data/electoral_votes_2028.json`, the 2020-census allocation, 538;
  `ingestion/build_presidential_electoral_votes.py`): grey states labelled abbreviation over electors, a column of boxes in the Atlantic for VT NH MA RI CT NJ DE MD DC (HI's box under its islands),
  Maine's and Nebraska's districts outlined (`pres_split_districts.geojson`) with their ME-AL/ME-01/ME-02 and NE-AL/NE-01/NE-02/NE-03 tables top right; no party counters. The two primaries
  show every state, a District box and a row of territory boxes.
  **Territories** are drawn as real islands (Census 1:500,000, `us_territories.geojson`, `ingestion/build_us_territories.py`; each box is fitted to the inhabited islands, `TERRITORY_FOCUS`).
  On the **Governor maps only the territories that elect a governor that cycle** are drawn and are treated exactly like states -- coloured by the same status rules, hoverable, clickable into the
  ordinary state view of their subdivisions (2026: Guam, U.S. Virgin Islands, Northern Mariana Islands; 2028: Puerto Rico, American Samoa; the statuses endpoint says which: a territory with no
  governor race that year reads NO_DATA). They are real `State`/`County` rows (FIPS 66, 78, 69, 72, 60); the Census-based national geometry still excludes them. Data: `ingestion/extract_guam_2026_governor`,
  `extract_usvi_2026_governor`, `extract_cnmi_2026_governor` read each election office's own official files into `ingestion/territory_data/*.json`; `ingestion/load_territory_governors.py` loads them
  (idempotent; **run it again on the server after a publish**). Honest limits: the Virgin Islands publish by district only (St. Croix; St. Thomas-St. John), the Marianas count early and absentee
  ballots for the whole Commonwealth (island figures are election-day votes; the Northern Islands are not drawn), the Marianas' 20 Nov runoff is unofficial until absentee ballots close 4 Dec
  (basis `progress_unknown`: no "% in" figure is shown). Re-run the extractors and loader to refresh.
  The **Year** menu (`static/js/seat_year.js`, `/api/state/{fips}/seat-years`) is a top-bar dropdown beside the state / district title ("Year: 2028 ▾", `#nav-dropdown-seat-year`, the same look as
  the world map's Year menu) that switches a seat between years: every House district (2026 / 2028; a district that also held a 2026 special election reads 2026 Regular / 2026 Special / 2028) and
  the Senate seats that were special in 2026 and are up in 2028 (Ohio, Florida: 2026 Special / 2028). Other states' 2026 and 2028 Senate races are different seats and get no menu.
  **Territory boxes stand in the empty top-right of the national map and never take room from it** (owner, 2026-12-02): the lower 48, Alaska and Hawaii are drawn as on every other map
  (`territoryLayout` keeps the boxes clear of states, shrinking or sliding left). Territories' registered voters come from `extract_territory_registration` and city pins follow the
  states' ten-plus-capital rule from `extract_territory_places` (USVI/Marianas towns without a stated 2020 figure are left out); both load through `load_territory_governors`.
  **Seat bars**: the 2028 Senate and House maps have the 2026 maps' bar (`ingestion/build_us_balance_2028.py`: seats each party keeps without an election, the 2028 ballot in grey). A few undecided
  seats get their own "N undecided" label under the sliver (`syncUndecidedCallout`).
  **Polls**: `/polls` is 2026; `/polls?year=2027` and `?year=2028` are those cycles' pages (Year menu in the top bar; polls appear there once loaded for those races). **Poll Grading is one
  cumulative page for every year -- never split it.** 2028 incumbents' portraits: `ingestion/us_2028_incumbent_portraits.py` (`apply` on the server).
- **2027 and 2028 statewide offices other than governor** (owner, 2026-12-09: handled exactly like 2026's): lieutenant governor, attorney general, secretary of state (the state view's "Other"
  menu, per state, per year) and treasurer, auditor and the other statewide offices (`OTHER_STATEWIDE`, one Office per `title`; a seat reuses the Office its 2026 race has, so one row carries every
  cycle). `python -m ingestion.build_us_statewide` reads Wikipedia's national lists for each office ("<year> United States lieutenant gubernatorial / attorney general / secretary of state / state treasurer /
  state auditor elections") into `ingestion/races_candidates_2027_statewide.csv` and `..._2028_statewide.csv` (new `office_title` column of `load_races_candidates`); 2027 dates are the governor
  race's (Kentucky 18 May and Mississippi 3 August primaries, Louisiana's open 9 October ballot and 20 November runoff), 2028's are `primary_dates_2028.csv`, except a convention-nominated office
  (`CONVENTION`: Indiana's attorney general), which has a general election only. Kentucky and Mississippi's other statewide offices (agriculture, insurance) come from their state articles' headings;
  Louisiana has no such article, so its agriculture and insurance commissioners are **not built**. **There is no 2028 attorney general article**: the seats are the 2024 winners' states (the count must equal
  "Ten states" in "2028 United States elections" or nothing is written) and no incumbent or candidate is named. Joint-ticket lieutenant governors (Indiana, Montana, Utah, North Dakota, Kentucky) have no
  race of their own, as in 2026. Then `python -m ingestion.load_races_candidates` on each CSV (**changes the database: run them again on the server**), `python -m ingestion.build_us_statewide --photos`,
  `python -m ingestion.draft_primary_backgrounds --as-of DATE` and `build_election_backgrounds`. `declared_candidates_us` keeps the lieutenant governor, attorney general (2027), secretary of state,
  treasurer and auditor seats current from the same lists (`seat_id`: the other `OTHER_STATEWIDE` offices have no list and are left alone). Judicial and district-elected commissions are not built.
- **2027 and 2028 state legislatures** (owner, 2026-12-09: like 2026's): the same State Legislative map and endpoints, one cycle per request. `python -m ingestion.build_state_legislative_cycles build`
  writes `legislative/manifest_<year>.json` and `state_legislature_control_/balance_<year>.json`; `load` adds the offices and races (**run `load` on the server too**). 2027: LA, MS, NJ, VA; 2028: the other
  44 less AL and MD. A staggered chamber's districts are the ones that did not vote in 2026; where that cannot be shown (the 2-4-4-term senates of AR, DE, FL, HI, IL, TX, and CO and UT) the chamber is
  `unsourced` and never reads "not up". Later years are orange until seats are called. 2028 uses 2026 boundaries and lists no candidates; the declared-candidates updater does not cover legislatures.
- **2027 ballot measures**: `ingestion/ballot_measures_2027.csv` (one file per year) via `load_ballot_measures`, poll hours in `election_calendar_2027_more.csv` (`load_calendar`; **both on the server too**).
  Only two are certified: Louisiana 17 April and Oklahoma SQ 848 6 April (under challenge in the Oklahoma Supreme Court as of 9 December 2026: remove it if the court strikes it). A state with a measure and
  no governor race can be opened from the 2027 map (`ballot_measure_date`).
- **Ballot measures: a number can be used twice in a year** (Alabama and Louisiana in May and November, Kansas August and November, North Dakota June and November). Each vote has its own
  `Office` row and its summary is keyed `STATE|number|YYYY-MM-DD` in `ingestion/ballot_measure_summaries.json` (`python -m ingestion.fix_ballot_measure_offices --apply` made the split; run it
  on the server). Before adding or renaming a measure, match it to its vote totals, not to its number alone.
- **Municipal results from county precinct reports**: `ingestion/county_precinct_reports.json` (one row per county) read by `python -m ingestion.county_precinct_reports [--county FIPS]
  [--apply]`. A report is stored only if its sums hold and its Governor vote agrees with the county result already held; a precinct name the matcher cannot place needs a `precincts` (or
  `precinct_patterns`) entry with its evidence (Census 2020 voting districts and a report's own local ballot questions settle most). Layouts cover county PDFs, Erie's precinct spreadsheet and
  Clarity "detail XML" (Cambria, Crawford, Hamilton OH). Where a county site refuses the server, copy the cached file and its `.url` into the server's `data/county_precinct_reports/`.
  Scanned reports (`scan-*` layouts, `county_scan_reports.py`) are read from OCR words in `{fips}.ocr.json`; a town with any precinct that cannot be proved by its own sums is left out.
  **Town results cover primaries too** (owner, 2026-12-14): `load_wisconsin_ward_results FILE --primary`, `load_minnesota_precinct_results --primary`, `municipal_expansion --dataset
  il-primary|pa-primary`. A `candidate_aliases.json` entry applies only when the source's spelling names nobody in that race (one person can be listed twice under both spellings).
- **Minnesota's municipal map** (owner, 2026-12-14): cities and townships are built from the Secretary of State's precinct layer (`app/geo/minnesota_municipal_boundaries.py`, crosswalk
  `ingestion/minnesota_precinct_units.json`); results from the state's precinct files with `python -m ingestion.load_minnesota_precinct_results --apply` (**run it again on the server**).
  New York City: `python -m ingestion.municipal_expansion --dataset ny-city`. Loads change the database: **run them again on the server** (or copy the new rows across).
- **Kansas's municipal map** (owner, 2026-12-22: cities and townships, built from the Secretary of State's official precinct-level workbooks, 2026 general and primary: Senate, House, Governor, Secretary of State, Attorney General,
  Treasurer, Insurance Commissioner). A precinct name says its city or township; `ingestion/kansas_municipal.py` places it only when the name is exactly one city or one township of its county (a name that is both, like "Gardner",
  is placed only in Johnson County, whose sheet writes "Township" for a township), checks the precinct's Census 2020 voting-district outline against the unit where the VTD code is known, and **blocks a whole city / township / county when
  a precinct cannot be proved** (no place for it, outline outside it, a "REDACTED" cell). `ingestion/kansas_municipal_geography.json` (`python -m ingestion.kansas_municipal units --write`) lists the 177 cities with precincts of their
  own; `app/geo/kansas_municipal_boundaries.py` draws each, taken out of its township. Results: `python -m ingestion.kansas_precinct_results [--stage GENERAL|PRIMARY|both] [--apply]` (dry run by default; workbooks in
  `data/cache/kansas_precinct/`, `--download` fetches them; **changes the database: run it again on the server, workbooks copied first**). Sums were checked against the county results (general: 32 whole counties, 0 differences) and
  Johnson's against the workbook's own county totals. **Honest limits**: Sedgwick, Wyandotte and Shawnee have only bare numbers or codes for precinct names, so they (and about a quarter of the other areas) show "no results yet";
  state legislative, judicial and board contests, the August constitutional amendment and the uncontested Treasurer / Insurance primaries are not loaded; **3D heights are the 2020 Census blocks of each city or township** (`python -m ingestion.load_municipal_population 20`, which also writes `data/municipal_blocks/20.json`; not the annual estimates, whose township rows still hold the cut-out cities), and a district map counts only the blocks inside each piece. Kansas district files keep every real part of a municipality (`python -m app.geo.municipal_boundaries 20`; keeping only the largest took lived-in ground off the map). **The August primary's county rows in the database are election-night figures, a little below the official
  workbook** (Allen governor: 244 vs 253); the municipal rows are the official ones.
- **Nebraska's municipal map** (owner, 2026-12-24: cities, villages and townships, from the Secretary of State's precinct-level exports, November general only: Senate, House, Governor, Secretary of State, Attorney General, Treasurer,
  Auditor and the four measures). The owner's choices: **cities follow their precinct lines** where the county publishes current outlines (Douglas, Sarpy, Lancaster, Hall), so their edges differ a little from the city limits; **lumped rural
  precincts stay grey** ("Cuming/Everett Twps", "Village of Elba & Rural"). `python -m ingestion.nebraska_sources` fetches the files (`data/cache/nebraska_precinct/`); `python -m ingestion.nebraska_municipal --write` decides which precinct is
  which unit (`ingestion/nebraska_municipal_geography.json`; every unit's vote must be a believable share of its residents; `NOT_WHOLE` lists towns and `MERGED_SINCE_2020` rural areas blocked by hand, each with its evidence -- a county that has merged precincts since 2020 is not placed by the old names); then `python -m app.geo.municipal_boundaries 31`,
  `python -m ingestion.nebraska_precinct_results [--apply]` (each contest must add up to the county results first; **changes the database: run it again on the server, cache copied first**) and `python -m ingestion.load_municipal_population 31`
  (2020 Census blocks inside each drawn area). **Honest limits**: about 65% of the vote is shown (176 areas, 63 cities and villages); Kearney (Buffalo County names polling places, not wards), Schuyler, Sidney, built-up unincorporated areas west of Omaha and most rural areas are grey; no primary
  results by town.
- **South Dakota's municipal map** (owner, 2026-12-24: cities, towns and townships, from the Secretary of State's precinct-level exports, November general only: Senate, House, Governor, Secretary of State, Attorney General, Treasurer,
  Auditor, the two commissioners and Amendments I-L; same choices as Nebraska: cities follow precinct lines, rural combinations stay grey). `python -m ingestion.southdakota_sources` fetches the files (`data/cache/southdakota_precinct/`);
  `python -m ingestion.southdakota_municipal --write` places precincts (current outlines in Minnehaha, Lincoln and Pennington; elsewhere the hand list `TOWN_PRECINCTS`, each town checked against its 2020 voting districts), then
  `python -m app.geo.municipal_boundaries 46` (drawn by Nebraska's module), `python -m ingestion.southdakota_precinct_results [--apply]` (the files are **unofficial**: a county that differs from the county results is left out of that
  contest; **changes the database: run it again on the server, cache copied first**) and `python -m ingestion.load_municipal_population 46`. **Honest limits**: about 43% of the vote is shown (39 areas: 29 city and town pieces, 10 townships).
  The ten counties that report a separate Absentee Precinct are all grey (Aberdeen, Brookings, Spearfish, Yankton, Pierre); Watertown, Huron, Summerset, Union County and most rural areas are grey; no primary results by town.
- **Delaware has no municipal map** (built 2026-12-20, removed the same day at the owner's request; do not re-add unasked). The state reports votes by election district, not town, so the map had been an approximation made of whole districts.
- **Maryland has no municipal map** (built 2026-12-20, removed the same day at the owner's request; do not re-add unasked; Delaware's was removed the same way). The state reports votes by precinct, not town, so the map had been
  an approximation made of whole precincts.
- **Iowa has no municipal map** (removed 2026-12-03 at the owner's request). The June 2026 primary's county and race figures are corrected from the Secretary of State's precinct files with
  `python -m ingestion.iowa_primary_official --apply` (election-night pulls had left them short or wrong; safe to re-run).
- **"3D Population Map" replaced the Tree Map, only where a Tree Map existed** (`static/js/population_3d.js`; owner, 2026-12-04: a map that never had a
  Tree Map gets no 3D map; do not bring the Tree Map back). Offered on: a U.S. state's county, town, precinct, district-county and early-vote views, the
  Swing Maps, and the Peru, Colombia, Portugal, Costa Rica, Brazil, Australia, Serbia, Israel, Bulgaria presidential, Latvia constituency, Taiwan
  constituency and Alberta referendum maps (`hadTreeMap` in the script; the switch rules in `style.css`), and on The Gambia's presidential map (owner, 2026-12-07). The owner then added the parliamentary maps
  that open into constituencies or smaller areas (2026-12-07): Hungary, Sweden, Denmark, Latvia (national view too), Bulgaria's assembly, the German state-election constituency maps and the British Columbia and
  Quebec riding maps. **The 3D hover card is the flat map's own, word for word** (owner, 2026-12-07): nothing is added or reworded in 3D. Each area's own outline raised in true proportion to its
  population, coloured exactly like the geographic map. It reads whatever the flat D3 map draws (any path in `svg.app-svg > g.zoom-layer` or
  `#map-widget-layer svg` whose datum holds a Polygon/MultiPolygon), so a new map needs no code of its own, only figures. The choice is the Map Type
  toggle in the sidebar (the Swing Maps have it in their own top bar).
  Heights: U.S. county maps use registered voters when every county on the map has them; U.S. town maps use each town's Census population when the
  shape is the whole town (`population_describes_shape`); every other map uses estimated residents from the European Commission's GHS-POP 2025 grid
  (`app/static/data/population/pop_<x>_<y>.json`, one file per 10-degree cell, keyed by the shape's longitude/latitude box). One map never mixes
  sources; an area without a figure is flat and the page says how many there are.
  **After adding a map or changing boundaries**: `python -m ingestion.collect_map_areas WORK/areas --base <running site>`, then
  `python -m ingestion.build_map_population --grid WORK/pop.f32 --areas WORK/areas` (the first run also needs `--tif`; needs numpy).
  The flat map stays underneath, hidden, and answers hover, taps and drill-down; its city pins stand on their area's pillar (`layoutPins`). It opens
  where the flat map sits (owner, 2026-12-04): same centre and width on screen, drawn smaller about that centre only when a tall pillar would leave the top
  (`homeView`). Only the layers of the map on screen stand up (`ownLayer`), so maps never pile on each other when switching countries. The view is two attributes of `#population3d`
  (`data-scene`, `data-camera`), so a broadcast display draws its own canvas; three.js is self-hosted in `static/vendor/three/` and loaded only when
  the view is opened. Keep movement smooth: the whole map is three merged buffers (tops, walls, outlines -- never one mesh per area), every redraw
  goes through one animation frame, and a mirroring display glides between the controller's camera positions.
  **Only land stands up, and the flat map is the reference for water** (owner, 2026-12-23): a lake the flat map paints over its areas (`.state-lakes-layer`) is cut out of them
  (`landOf`, with the self-hosted `static/vendor/polygon-clipping/`) and lies flat at ground level -- never paint water on top of pillars. A lake layer painted *under* the areas is
  not water in 3D (`readWater` checks the paint order: the world map's lakes stay hidden under a state clicked into from it, and once cut lake shapes into Texas); a country map's
  lakes are holes in its own outlines. Check 3D water by clicking in from the world map, not only by opening a state's address. **It moves** (same date): switching
  from the geographic map starts looking straight down where the flat map sits, then tilts while the land rises (`startIntro`; a display too), and a change of colouring fades
  like the flat map's (`startFade`, one shader uniform; never rewrite every area's colour each frame). The flat map is hidden only once the model has drawn
  (`population3d-drawn`); both animations are skipped for reduced motion.
  **Closing runs the opening backwards** (owner, 2026-12-24: `startOutro`): the land settles, the view straightens over the flat map's place and the two cross-fade; anything else the visitor does ends it at once. **County <-> Municipality
  is animated on both maps** (same date): the flat map's old units fade away over the new ones (`dissolveSubdivisions`, `.subdivision-ghost`), and in 3D the land settles, then the new units rise (`data-scene`'s `of`; a viewpoint the
  visitor chose is kept). A broadcast display hears of a closing from the host's class -- never set an inline style on `#population3d`, which would resend the whole map. The flat map's fading copy is never sent to a display either (it doubled the data);
  the display makes its own when the county layer's `data-swap` changes (`holdSubdivisionGhost` in `remote_sync.js`).
- **State legislative maps** (owner, 2026-12-06): the national state-legislative map colours each legislature by **control** (blue = Democrats hold every chamber, red = Republicans, purple = split;
  darker blue/red = the whole legislature flipped; lighter = not decided yet), from `/api/state-legislative/control` (`routes_state_legislative.legislature_control_payload`; baselines in
  `state_legislature_balance.json` / `state_legislature_control.json`, built by `python -m ingestion.build_state_legislature_balance PEOPLE_DIR` from the Open States people repository --
  every partisan chamber has a seat bar). A seat's flip is `Office.previous_party` (`python -m ingestion.legislative_previous_party build|apply`; **`apply` changes the database: run it again on the
  server**), shown with the same dark shading and "+FLIP" label as every other office. Hawaii's and Oklahoma's Senate districts with no election box come from `ingestion/load_summary_table_chambers.py`
  (winner only, no vote counts; run it on the server too). **Plainly decided multi-seat and single-seat races are called by `race_calling_service.call_clear_legislative_races`** (a lead larger than
  the vote still to count, or a landslide; 14 days after the election at the latest for the estimate rule), run every legislative cycle by `live_updater` and at start-up.
  Candidate photographs for legislators: `python -m ingestion.legislator_portraits plan|fetch|publish` (official legislature photographs from the Open States roster, matched on state, chamber,
  district and name; challengers have no source) then `python -m ingestion.official_portrait apply` (district-aware; **run on the server too**).
  **Filling district holes from each state's own results site** (owner, 2026-12-06): `python -m ingestion.official_state_legislative KY|VT|OR|ME|ND|AL|TN|SC|UT [--apply]` (dry run by default; `Contest`
  rows -> the shared writer, which only touches races not already CALLED, writes the state's votes, flags winners from the state's own flags or a complete count with a margin over 0.2% of the vote per seat,
  and reports conflicts). **Changes the database: run it again on the server** (check the source answers there first). Sources that refuse automated clients -- NY, NH, NV, MO (Cloudflare / Imperva /
  403), OK -- are NOT worked around; NH's NHPR page is AP-licensed data, not used. Not yet wired: CT, CO, HI, IA, OH, WY, AZ, AK. `load_state_legislative_races --open-only` refills Wikipedia boxes
  without overwriting races already CALLED (the Wikipedia cache is not published: copy the files to the server first).
- **The U.S. 2026 map's menus** (owner, 2026-12-24): "Election Maps" ends with **Local Elections** (`office=LOCAL_ELECTIONS`), grey states, no key, no waiting text, and only places with a local election on the map are shaded and open. So far that is **D.C.'s Mayor**: the data still files it under `GOVERNOR`, and `arrangeLocalStatus` in `map_app.js` shows it here and leaves the District blank (no inset box) on the 2026 Governor map; D.C.'s Mayor, Attorney General and ballot measures go "back" to this map, its delegate to the House map. The 2027 and 2028 maps offer Local Elections too (city mayors, below).
  **Data Maps & Tools is on 2026, 2027 and 2028** (owner, 2026-12-31). First the maps that are not tied to a year and always show the latest data: Margin Maps, Voter Registration Map, Demographic Maps (`US_DATA_MAPS` in `map_app.js`;
  a later year's address is `/?country=USA&year=Y&view=OFFICE`). Below them, on 2026 only, the maps built on the 2026 election: **2026 Early Voting Map** (`office=EARLY_VOTE`) and **2026 Swing Map** (`office=SWING_MAP`).
  The Margin Map's two scenarios are stored as 2026 races, so the fetch wrapper leaves `X-Election-Year` off those requests only. A new year-free data map goes in `US_DATA_MAPS` and both year rules in `style.css`.
- **A city stands on the U.S. map like a state** (owner, 2026-12-24: Los Angeles, St. Petersburg, Oklahoma City): a `State` row with a pseudo-fips and two letters (91 `XL`, 92 `XS`, 93 `XO`; "LA" is Louisiana), its areas as the counties (5-char
  fips), the Mayor filed as `GOVERNOR` (labelled "Mayor"), a `PollClose` row for each date, no feature in `states.geojson`. It appears only as a pin with a bubble on the 2026 Local Elections map (`LOCAL_PLACES` in `map_app.js`, kept equal to
  `app/services/local_places.py` by a test) that opens the ordinary state view (`/state/92`). Each city is one built file in `ingestion/local_elections/`, loaded by `python -m ingestion.load_local_election FILE --apply` (**run it on the server too**).
  **Rounds, holds and flips** (owner, 2026-12-24): an officially nonpartisan city (`nonpartisan: true` in `LOCAL_PLACES`) has **no Primary button**; its rounds are listed together under General as "Mayor First Round" and "Mayor Runoff"
  (a single round is just "Mayor"), a first round says "Advances to Runoff", and `/polls` lists both under General. The stored race type stays `PRIMARY` for the first round. D.C.'s mayor has party primaries and keeps the button.
  A mayor's result reads as a hold or flip like any U.S. race: the loader sets `Office.previous_party` from the sitting mayor's party (or the file's `previous_party`); D.C.'s is a row in `previous_office_parties_2026.json`.
  **Areas** (owner: wards or council districts first, precincts or county parts only when nothing else works): Los Angeles 15 council districts (`build_los_angeles_mayor`); St. Petersburg 84 precincts (`build_st_petersburg_mayor`; precincts straddle its
  council districts, so district figures cannot be summed exactly; figures from Pinellas County's Clarity `json/ALL.json`, because its `detail.xml` hides small cells); Oklahoma City its part of four counties (`build_oklahoma_city_mayor`; **unofficial
  election-night figures** via Wikipedia because the official results sites refuse scripts -- never call them certified; with a precinct export the owner downloads, it could go to wards). Party is shown only where sourced ("NP" otherwise).
  **3D heights**: registered voters where every area has them (Los Angeles), else the file's `population` (2020 Census blocks inside each area, served as `unit_type` "local_area").
  **Candidates' own parties** (owner, 2026-12-25): listed even where the office is nonpartisan, only where a source states it (registration, party office or membership, a run under that party, or an outlet or the candidate saying so; never an endorsement or donation). Additions go in
  `ingestion/city_candidate_parties.json` with the source (the loader merges them, so a rebuild keeps them; **reload the city, on the server too**); everyone else reads "NP". The sidebar shows an "Officially nonpartisan" bubble under "Citywide Results" (`addNonpartisanPill`).
  Another city is one more built file, a code in `local_places.py` and `LOCAL_PLACES`, a flag (`images/flags/states/<abbr>.svg`), a colour for every candidate (`CITY_CANDIDATES` in `party_palette.js`), a county noun and abbreviation in `map_app.js`,
  and a background note; anything that walks every `State` row must skip it or cope. Polls come from the city's own Wikipedia article (`CITY_ARTICLES` in `ingestion/load_wikipedia_polls.py`; `--state XS`; **load them on the server too**), are listed
  under "Mayor" on `/polls`, and are left out of the Kalshi matcher and pollster grading.
  **The rest of the 100 largest cities that voted in 2026** (owner, 2026-12-25; 25 cities in all, codes in `local_places.py`) are built by `python -m ingestion.build_city_mayors CITY` (shared checks in `city_mayor_common.py`: every area
  table must add up to the official totals). A mayor's party is shown only where the references agree; otherwise no party and no hold/flip. Raleigh is two county parts and Chandler one whole-city area (the finer sources refuse scripts, so
  Chandler has no 3D view); Laredo's figures are unofficial and hand-transcribed (`city_mayor_tables/`), and so is Chandler's runner-up (Wikipedia). Henderson, North Las Vegas and Port St. Lucie have no freely licensed flag. McKinney and Huntsville had no 2026 mayoral election.
  Certification rows for rounds from 3 November on are in `certified_elections.json`, each with its source (earlier rounds count as certified by date); Laredo has none. **A city has no `Place` rows**: an endpoint must never reload a whole table because one state code is empty
  (that reload made city pages take 15 seconds to 9 minutes on the live site).
  **2027 city mayors** (owner, 2026-12-29: 26 cities on the 2027 Local Elections map; codes `A1`-`C8`, so a city code is digits or letter + digit: `local_places.PLACE_CODE`). Each file has an `upcoming` section and no results:
  `python -m ingestion.build_upcoming_cities WORK [city]` (districts or wards from the city's own layer; Anchorage and Fort Wayne are one area), then `load_local_election --apply` (**on the server too**). Who is running is re-read every
  3 hours from each city's Wikipedia article (`app/services/declared_candidates_city.py`). The count is civicAPI's (`app/services/city_elections.py`: citywide only, never certified, called only on the feed's winner / advanced marks
  and only as the city's `upcoming.rule` allows; a runoff race is created when one is needed). A contest is matched **by its title only** (`names_city`), never by civicAPI's district, which is often the county (Slaton's mayor
  is filed under Lubbock). A first round counts live on the map; won outright it colours the pin and the listed runoff (nobody in it) is neither shown nor counted (`calendar_service.without_empty_runoffs`). Hold / flip
  for an open seat comes from `Office.previous_party`; a winner of no stated party ("NP") is neither. **Honest limits**: civicAPI leaves some contests empty (Lexington, May 2026) and can stop short of the final count; there
  are no ward results until official totals are loaded; runoff dates for Anchorage, Fort Worth, Garland, Nashville, Boise, Dallas, Houston and Orlando are not set (`runoff` null: add the sourced date to the file and run
  `load_local_election --apply`, which also carries two already-called finalists into the new runoff; until then the pin of a city with two advancing keeps the counting shade).
  **Check every date against the city's own article or election law** (Madison was entered a week late). Spokane (103rd) is outside the top 100.
  **2028 city mayors** (owner, 2026-12-29: 31 cities on the 2028 Local Elections map; new codes `D1`-`F9`). Built and kept current like 2027's (same builder, updater and count). Irvine, Santa Ana, Lubbock and Corpus Christi vote
  again and keep their 2026 codes, areas and registration (`prior` in the builder, so loading 2028 leaves their 2026 pages unchanged); St. Paul moved to presidential years; Arlington (2029) and Raleigh (2030) do not vote.
  Two extra rules take the feed's winner mark as it stands: `ranked` (San Francisco, Portland, St. Paul) and `districts` (Richmond: five of nine districts, else a 19 December runoff). A ranked city's "First Choice" tally is never a
  call. The fixed candidate colours in `party_palette.js` apply to 2026 ballots only. A mayor's party is set only where Wikipedia states it (none for Stockton, Riverside, Gilbert). **Honest limits**: Gilbert, Chesapeake and
  Scottsdale elect at large and Huntsville's district layer needs a sign-in, so each is one area; runoff dates are not set for Austin, El Paso, Corpus Christi, Lubbock, Phoenix (its runoff is in 2029, outside the year) and the other
  first rounds with `runoff` null; Huntsville, Glendale and Scottsdale show no flag (none free without a credit, or none listed).
- **Prediction-market odds are Kalshi's** (owner, 2026-12-06; Polymarket is gone). `app/services/kalshi_service.py` asks Kalshi's public trade API (no key) live for every U.S. Senate / Governor
  race that has polls (or had odds): `ingestion/match_kalshi_markets.py [--commit]` stores the event pointer in `kalshi_mappings` (**changes the database: run it again on the server after a publish**);
  Brazil, The Gambia and France use fixed events (`KXBRPRES-26`, `KXTHEGAMBIAPRES-26`, `KXFRENCHPRES-27`). Events Kalshi settled before its live-data cutoff are read from its `/historical` endpoints
  (markets and candlesticks). A price is the middle of the best bid and ask (the last trade when they are far apart); a settled market shows 100% / 0%. **Odds show the same picture as results and polls**:
  Kalshi sends none, so U.S. candidates use `Candidate.photo_url`, Brazil the `*_cut.png` cutouts the map uses (the polls API uses them too), Gambia `portrait_manifest.canonical_for`, France
  `france_candidates.json`; a candidate no poll covers is coloured by `race_polling.js` the way the polling bars are. Do not add markets Polymarket never had.
- **Result history keeps no idle repeats**: the writer skips rows a source has already sent; `python -m ingestion.compact_result_history --apply` removes older repeats without changing any shown
  figure (back the database up first; then `--vacuum`).
- **News ticker** (owner, 2026-12-06: every country has current political news about itself): feeds and each country's words are in `app/services/news_sources.py`, filtering and expiry in
  `election_news.py` (refreshed every 30 minutes into `data/election_news.json`), selection in `ticker_service.py`. Results stories live 48 hours, others 7 days; a country with fewer than 3 gets
  older ones (up to 30 days) shown with their date; once a country has voted, earlier stories drop. **A new country needs a source and `ALIASES` there** (a test fails otherwise). Add only feeds that
  answer the live server and whose robots.txt permits them. **English headlines only** (owner, 2026-12-09): no source is in another language, and `election_news.is_english` drops any headline written in another script or made of other languages' function words (when a feed, stored story or ticker row fails it, it is not shown; nothing is machine-translated, since a headline is never rewritten). Andorra, Burundi and Guatemala therefore rely on the Guardian, BBC and wire reports until an English local source is found.
  **A country's ticker holds only news about that country** (owner, 2026-12-09): `election_news.about` -- a headline that names places belongs to the country it leads with (or one joined to it,
  "Nepal, Japan ...", or where it happens, "... in Hungary"), never to one only mentioned later ("Zelenskyy urges pressure on Russia" is not Russia's). It is checked when a story is read, so stories stored
  earlier and hand-curated ones are held to it too. When a foreign story still gets through, add its place or leader to `ALIASES` / `ELSEWHERE` (and a person to `story_grouping._PEOPLE`) and a case to `tests/test_election_news.py`.
  **One headline per story** (owner, 2026-12-06): `app/services/story_grouping.py` groups reports of the same event on every ticker and shows one publisher's own headline for it (never a
  composed or rewritten one: no AI is used). When two repeats slip through or two different stories are merged, fix the rule there and add the headlines to `tests/test_story_grouping.py`.
  **Every year's map shows today's news**: `/api/ticker` ignores `X-Election-Year`, and a later year's national map uses its country's ticker (`ticker` in `NATIONAL_SHELLS`).
- **Never run `ANALYZE` or `PRAGMA optimize` on the election database**: the statistics it writes (`sqlite_stat1`) turned the national map's 0.05 s status query into 4.5 s (35 s on the live site,
  2026-12-04). If the site is suddenly slow after database work, check for that table and drop it.
- **Only very big lakes are water; everything else is county land** (owner, 2026-12-22 land borders only, then 2026-12-23: only bodies of water the size of Lake Okeechobee or larger -- do not add
  smaller ones): Great Salt Lake, Lake Pontchartrain and Lake Okeechobee, in `app/static/data/state_lakes.geojson` (`ingestion/build_state_lakes.py`, Census Area Hydrography). `app/geo/land_only.py` cuts
  them out of county geometry (the two seeders for new rows; `python -m ingestion.apply_county_water --apply` for rows already held -- **changes the database: run it on the server**; it also gives a changed
  county its 3D population figure under the new outline, and it only removes: water is put back by restoring `counties.geometry_geojson` from a backup). `static/js/state_lakes.js` draws the same file over
  every state view (`.state-lakes-layer`, follows the county layer), so towns and districts show the lakes too; every state-level renderer calls `drawStateLakes(projection, fips)` and a new one must.
  Not covered: the Swing Maps.
- **District county maps keep their islands** (owner, 2026-12-24: the Florida Keys in FL-28): the district shape is trimmed to a coarse world coastline, so membership is asked of the district **as enacted**
  (`load_boundaries._restore_islands`): a county at least 99% inside it is drawn with its own whole outline (New England town states excepted), and `district_places` picks cities from that drawn land. A county
  a district line splits gets its detached islands only where listed by hand (`_SPLIT_COUNTY_ISLANDS`). Not covered: the statewide district map and the state-legislative district views.
- **The state hover box on the U.S. maps** (owner, 2026-12-20): `Results: Republican hold` / `Republican flip` (`ElectionNightDisplay.tooltipLine`), then `Click for more` -- no "Senate race -- results available" line.
  House districts, governors and the other national maps use the same builders (`nationalTooltipHtml`, `districtTooltipHtml`).
- **Keep whole-map fits cheap**: `fitClearOfControls` projects a country once and answers every further question by scaling that drawing (`projectedShape`); re-projecting borders inside its
  search froze the page ~10 s per national map. State outlines fetched again are given the first copy's geometry (`keepStateOutlines`) so fitted layouts are reused.
- **No fabricated data**: If a data source is unavailable, show "data unavailable"
  in the UI rather than generating placeholder numbers.
- **Every list of vote shares adds up to exactly 100** (owner, 2026-12-30: this was to be the last time it had to be said). A share is the row's part of the votes for all the rows of
  the same list, rounded together (largest remainder; `app/services/vote_shares.py`), never a source's own figure that divides by spoilt ballots or was rounded row by row. Votes
  for somebody without a row get a real "Others" / "Other votes" row from the official total (page: `otherVotesRowHtml`; it is never a leader, class `other-votes`); never scale the
  listed rows up, and never cut a list short without that row. Guards: `app/services/share_guard.py` (every results and map file written through `atomic_write_json`; misses it cannot
  put right go to `data/share_check.json`; a builder never writes published data with plain `json.dump`; German constituency lists are worked from their votes by `germany_statewide_votes.settle`), `static/js/share_totals.js` (rounds each painted list from the votes it shows), `tests/test_vote_shares.py` (run by every publish),
  `python -m ingestion.tidy_shares [--apply]` for files already on disk (**on the server too**). A new writer of published results uses `atomic_write_json`; a list that is
  rightly not 100 (Spain's multi-vote Senate) goes in `share_guard.EXEMPT` with its reason. Polls are shown as the pollster states them.

## Multi-Country Expansion — the US Map is the Reference Standard

**Adding or copying a presidential or parliamentary election**: use the `presidential-election` / `parliamentary-election` skills (`~/.claude/skills/`). **The models (owner,
2026-12-05)**: popular presidential elections outside the U.S. are built like **Brazil**; parliamentary elections like **New Zealand** (single-member seats), **Spain** (multi-member;
both its Congress and Senate) or **Israel** (one nationwide vote). Before calling it done answer every line of `python scripts/election_parity.py NEW ISO3 "Name" --like REF ISO3 "Name"`
and compare the pictures from `python scripts/election_view_check.py ISO3 --like ISO3 --out WORK`.

This project now covers more than the US (e.g. Peru's regional/department-level
results are already wired into the world map landing screen). **The US map's
existing build is the baseline every other country's map is expected to match** —
not a rough model to loosely gesture at, but the actual bar for feature parity.
When building or reviewing a map for any other country, hold it to the same
standard as the US implementation:

- **The world map's colours say whether polls have closed, never what the results are** (owner, 2027-01-01): orange until the first polls of that year close, green/orange stripes while more are still to close (a later date
  or a later time zone), solid green once the last have closed. Every paint goes through `worldPollFill` (`static/js/world_year.js`; `tests/test_world_poll_colours.py`), from `/api/world/poll-closes`
  (`election_calendar_service.world_poll_closes`: the calendar's closing times by country and year), and an open page repaints itself. Where no closing hour is published, the polls count as open until election day ends
  there (`WORLD_DAY_END_ZONES`; add a new country), so it turns green late, never early; add sourced hours to `election_calendar_verified_2026.json` (it serves every year). An election with no date leaves the country
  orange; a runoff nobody has dated does not count. **A dated runoff that will not be held must be taken off the calendar**, or the country stays striped until its date. A new 2026 country built into `map_app.js` goes in `WORLD_2026_COUNTRIES`.
- **The calendar lists every time zone of a country that spans more than one** (owner, 2027-01-01): one close row per zone in `election_calendar_verified_2026.json`, overseas territories
  included (France has twelve rows a round), even where the whole country closes at one instant (Brazil: say the local hour in the row's name). A place that votes on another day gives its row its
  own `date` (France's Americas and French Polynesia vote on the Saturday). Only sourced hours, never one zone's hour copied to another.
- **Real per-locality data, not statewide/national-only.** Same rule as the
  `ResultsProvider` guidance above: actively look for the source's own
  real sub-national breakdown (region/department/province/county-equivalent)
  before settling for a country-level total. Only skip it, with an explicit
  docstring note on why, after actually confirming no such data exists yet.
- **Drill-down interaction**: national view → click a region → county/department-
  equivalent choropleth → click/hover a locality → candidate-level vote share,
  votes counted, and % reporting — the same three-level pattern as
  state → county → county-detail in the US map.
- **Parliamentary constituency clicks depend on usable child results**: open a
  smaller map only when that constituency has connected, correctly matched child
  results and geography. Otherwise show its existing result card on the left and
  preserve the national/state map, zoom, shading, insets and right-hand summary.
  Use `selectParliamentaryLeaf` in `map_app.js` for these sidebar-only selections.
  Geometry alone, a source found but not yet integrated, and whole municipalities
  spanning several seats do not qualify for result drill-down. Voting-place
  results require verified points or source-defined reporting areas. Preserve real
  region-to-member-constituency navigation. See `PARLIAMENTARY_SUBDIVISION_AUDIT.md`.
- **A constituency that opens a smaller map keeps its results on the RIGHT**: when a parliamentary constituency click opens child results (municipalities, nomination districts, precincts --
  Denmark, Greenland, Sweden, Latvia, Bulgaria's assembly, Hungary's reconciled seats), the constituency's own results replace the national results in the right sidebar, laid out the same
  way (leader photo and `Leader (ABBR)`, seats won, votes and share). The left card stays empty until a child is selected, and then holds only that child's results. Register the right-hand
  list with `showConstituencySummary(prefix, heading, render)` in `map_app.js` (clear it with `clearConstituencySummary` on back/enter); `moveResultsToLeftCard` then moves only child
  results left and redraws the constituency summary on the right, and `result_presentation.js` draws no projection/government labels on it. Leaf seats without a child map still use the left card.
- **One count-progress block for every election, the U.S. included**: the green bar, then `X% Expected Vote In`, then under it `N Votes Left` (`0` once final; omitted, never
  invented, when the source gives no figure). U.S. panels draw it with `expectedVoteInHtml` in `map_app.js`; every other map is normalized by `declutter.js`, which also adds the bar where a map
  had none.
  **Every election has the block, ones still to come included** (owner, 2026-12-31): `0.0% Expected Vote In`, `0 Votes Left` under the candidate or party list and on a selected area's card,
  2027 and 2028 too. U.S. race panels draw it in `renderRaceSummaryBody` (`upcomingCountHtml`, only before polls close); every other panel gets it from `static/js/upcoming_count.js`, which adds it
  only while the election date has not passed and the panel shows no figure. A multi-round election with a hand-written entry in `certified_results.js` names its last round in `LAST_ROUND` there. Hover boxes for upcoming races do not carry it.
- **Early votes that post before precincts** (owner, 2026-12-12, Louisiana's runoffs): there the precinct share says nothing about the share of the vote (it gave 14 million "votes left" in one
  parish). `app/services/early_first_estimate.py` estimates each parish from its own early vote (its share of the vote on 3 November, `ingestion/early_vote_reference.json`, built by
  `python -m ingestion.build_early_vote_reference`), moves toward what the precincts show once 20% are in, and the district, parish maps, hover boxes, cards and ticker all use that one
  figure. Display only: calls keep their own arithmetic. **Never size a runoff's early vote from statewide early voting** (it put both races at 48% in when about 29-37% was). A new state
  that posts early votes first gets a row in the reference file; before a later election, its statewide early-vote count can be entered under `earlyVotesBeforeElection` to show the bar before polls close.
- **An election authority's official final results are the final results** (owner, 2026-12-30): they are what is posted, and once a U.S. race shows them it has no "Votes Left" or count progress,
  whether or not a certification has been recorded (`certification.official_races`: every candidate's newest certified statewide row is from an authority; a state feed in `OFFICIAL_WHEN_FINAL` -- Alaska, whose final mark is the state's own `certified` flag -- counts too). An office's map is final only when
  every one of its races in the state (nationally: everywhere) is. A figure copied from Wikipedia is never official and **is no longer stored** (`ingestion/apply_wikipedia_figures.py` is dry-run
  only). Other countries still follow the certification rule below.
- **Certified elections show no count progress** (owner, 2026-12-04): once an election's results are certified, its maps have no "Votes Left" shading and no progress bar / "X% Expected Vote In" /
  votes-remaining lines, hover boxes included (`static/js/certified_results.js`). Certified U.S. races lose them even where the figures held stop short of the full count (owner,
  2026-12-05); in other countries a block saying its own area is under 99.5% counted is still shown.
  Certification is a fact, never assumed from time passed: hand-checked rows in `ingestion/certified_elections.json`, plus what `app/services/certification.py` finds. **Every election has a fixed date
  its official results are expected** (owner, 2026-12-31: every U.S. state and every country): an `expected` row in the registry, else the Global Election Index's own window (read the day after the
  election), else 30 days after it; from that date it is checked daily until found, never given up (`data/certification_status.json`; a builder that reads an official declaration calls
  `record_certification`). Where it stands, and what still needs a person: `/api/ops/certification` or `python -m app.services.certification` (on the server).
  A new country map names its election in `COUNTRY_ELECTIONS` (a test fails otherwise); when certified figures differ from election night's, load them.
- **Certified totals replace election-night figures by themselves** (owner, 2026-12-12): `app/services/certified_results.py` with one reader per state
  in `ingestion/certified_readers.py`, run hourly by `certification_updater` (general elections and runoffs; U.S. Senate, House, statewide offices and
  measures). A contest is matched by surnames and figures and left alone when in doubt; certified rows (`reporting_basis = "certified"`) are never
  overwritten by a feed. A state is read daily until every race there holds the official figures (never given up). Status and what still waits:
  `data/certified_results_status.json`, `/api/ops/certified-results`. On the server AL, CA, GA, KS, KY, LA, MA, MD, MN, NC, NE, NM, OR, RI, UT, VA and WA read by
  themselves (GA, RI, UT, VA, WA are Enhanced Voting, whose election says `isOfficialResults`); IL, MO, NY, CO and IA refuse the server (the last two answer
  it with a bot check): where the site answers this computer, `--save FILE` here and `--from FILE --apply` on the server; WI needs its downloaded ward report
  (`python -m ingestion.certified_results --state WI --file ... --apply`, **run it on the server**); AZ, ME, MI, NH, NV, OH, TN, TX refuse scripts and
  the others have no reader yet -- never work around a refusal.
- **Local result cards use the U.S. county layout for every election**: portrait
  and full name/party, votes and share on the next line, the existing map-color
  vote bar, then source reporting/remaining-vote information. The shared
  `local_results_card.js` and `local_results_card.css` apply this to the left
  result panels. Wrap long names instead of clipping them or requiring horizontal
  scrolling. Local candidate lists use the sidebar's vertical scroll rather than
  an artificial three-row scroll box. Preserve unknown values, seat-only data,
  ballot distinctions and source reporting units; never invent missing vote counts
  or remaining-vote estimates to fill the card.
- **Poll-close / election-date handling**: explicit tzinfo, converted only at
  render time, "upcoming vs. live vs. called" computed from the actual
  scheduled time vs. now — not from presence/absence of result rows.
- **Geometry**: simplified boundaries fit for web rendering, sourced from that
  country's own authoritative cartographic boundary files — not hand-drawn or
  approximated.
- **No fabricated data anywhere** — same "data unavailable" rule as the US map.
- **Results maps are shaded by the leader's share of the vote, never by margin** (owner, 2026-12-13, on trial): `shareTintCss(baseRgb, share)` and
  `SHARE_BANDS` in `map_app.js` (ten-point bands from under 10% to 80%+; under 40% very pale, 40-50% the national map's light "leading" tint); a key lists only the bands painted on screen. Multi-seat areas stay flat.
  Margin shading (`marginTintCss`) is left to the Early Voting Map and the hypothetical Margin Map. The previous version of the five scripts is in
  `output/shading_margin_backup/`.
- **Same visual/UX language**: same choropleth shading conventions (vote share vs.
  raw vs. votes-left toggle), same ticker/ticker-service integration, same
  primary/general (or that country's equivalent electoral-stage) toggle pattern,
  same ResultSnapshot-shaped data model so a new country's `ResultsProvider`
  slots into the existing live-updater/websocket pipeline rather than needing
  its own bespoke plumbing.
- **Parliamentary party rows show the leader, UK-style**: wherever a parliamentary
  (legislative / party-list) election lists parties in a sidebar, label each row
  `Leader Name (ABBR)` -- the party leader followed by the party's abbreviation or
  commonly used condensed name in parentheses (e.g. `Keir Starmer (Labour)`,
  `Nayib Bukele (NI)`), with the leader's photo. **No full party name is printed
  under the row** (owner, 2026-12-08: unnecessary information); a short note such as
  "interim leader" may be. Fall back to `Party Name (ABBR)` only when no leader is known.
  Never show the bare full party name or a separate "Leader: X" line instead. This
  applies to every parliamentary election added from now on.
- **Upcoming elections list everybody Wikipedia has as declared** (owner, 2026-12-08; replaces the confirmed-ballot rule): no official admission is needed. The headings are
  "Primary Results", "Statewide Results" / "Districtwide Results" and "Nationwide Results" -- never "Declared Candidates" or a notice, and nothing under it while nobody has declared.
  Only a "Declared" / "Announced" / "Nominee" heading counts (never potential, filed-paperwork, interested, declined or withdrawn) -- or a plain "Candidates" list whose first line says it is the final ballot. `declared_candidates_updater.py` re-reads
  Wikipedia every 3 hours on the server: world presidential lists (`declared_candidates_world.WORLD`; a new presidential election needs a row there), 2027/2028 U.S. Senate,
  governor and House races in the database and the 2028 presidential lists (`declared_candidates_us.py`; `python -m app.services.declared_candidates_us` previews, `--apply` writes).
  Fetches use `declared_candidates.fetch_articles` (generic client name) and download no pictures.
  **People the owner confirms before Wikipedia does** (owner, 2026-12-22: Kelly Morrison on Minnesota's 2027 special primary): `ingestion/declared_candidates_confirmed.json` (each row needs a source and its quote); the updater keeps them
  on their race beside whatever the article lists and never drops one for being absent from it -- delete the row when the person drops out. `incumbent_when: "senate_roster"` marks the person the incumbent once the Senate's own member
  list (senate.gov `senators_cfm.xml`) shows them sitting for that state (never taken away again). **Every run is recorded in `data/declared_candidates_status.json`** (last run and last success of each job, every change of 14 days);
  it runs every 3 hours, so at least daily. `tests/test_declared_candidates.py` fails when a presidential or combined event in the manifests has no row in `declared_candidates_world.WORLD`. Parties of upcoming parliamentary elections
  are rebuilt every 6 hours by `legislature_polls_updater` (`build_legislature_parties.ARTICLES`); parliamentary elections outside that list (Canadian provinces, NSW, German states, Saarland) have their own builders and no
  daily party check yet.
- **Upcoming parliamentary elections list the parties** (owner, 2026-12-07): every party Wikipedia shows as expected to field candidates, as `Leader (ABBR)`, and **never the seats any party
  holds now**; parties come from the election article,
  hand-checked corrections from `ingestion/expected_parties_2027.json` (`python -m ingestion.expected_parties_2027` after rebuilding a party file).
- **An election still to come shows no waiting text and nothing from the last one** (owner, 2026-12-08): no "No votes cast / counted yet" or Election Day line on a map, panel or card before polls
  close (world-map hover boxes and the calendar keep the date); every constituency is the upcoming orange (`STATUS_COLORS.UPCOMING`), never coloured by the sitting member or the previous result.
- **Polls for upcoming elections** (owner, 2026-12-07: fill the gaps): only voting-intention tables, never a day assumed for a month-only date. Legislative: `app/services/legislature_polling_client.py`
  (`PAGES`; header-driven `LAYOUTS` for new ones) + `ingestion/build_legislature_polls.py`, `"polls": true` in the manifest. Presidential (Argentina, Kenya, Guatemala, Palestine):
  `upcoming_president_polling_client.py` + `build_upcoming_president_polls.py` (names polled before ballots are settled, so a name is not a confirmed candidate). Both refresh through
  `ingestion/polling_sources.py`. The U.S. loader (`load_wikipedia_polls`) also reads 2027/2028 Senate and governor races from that year's article.
- **Germany 2027 is the 2026 German map run for 2027** (owner, 2026-12-08: shown just like 2026): one set of renderers with `germanyYear`; dates in `GERMANY_STATE_ELECTION_DATES_2027` and
  `app/services/german_state_elections.py`; parties and lead candidates (hand-checked, sourced) in `ingestion/germany_2027_parties.json`; then `python -m ingestion.build_germany_2027 --work DIR` and
  `python -m ingestion.build_legislature_polls germany_saarland ...`. **Lower Saxony's 90 constituencies** are put together from the units the election law names
  (`germany_niedersachsen_wahlkreise_2027.json` + `niedersachsen_wahlkreise.py`: BKG VG250, Oldenburg's own layer, OpenStreetMap city districts); replace them when the state publishes its own files,
  and never use the 2022 division. **Saarland has its results feed** (`app/services/saarland_client.py`, `build_saarland_results.py`, updater in `main.py`); the other four states have none yet
  (Schleswig-Holstein and NRW vote 18 and 25 April 2027).
- **Australia 2027 is New South Wales** (13 March), on the Australia map with `australiaYear`: `python -m ingestion.build_nsw_2027 --work DIR` (government district boundaries; parties and leaders in
  `australia_nsw_2027_parties.json`), polls with `build_legislature_polls australia_nsw`. No candidates (nominations not open) and no results feed yet: wire one before election night.
- **South Korea 2028 is the National Assembly election, on the shared legislative map** (owner, 2026-12-09; `key south_korea`, `worldYear 2028`, the 2028 world map shows it beside the U.S.): manifest event in `ingestion/build_legislative_manifest.py` (no date is invented: Wikipedia gives "no later than 12 April 2028", so the status is `deadline`), the 17 provinces and metropolitan cities from geoBoundaries ADM1 (`build_legislature_units south_korea`) each carrying its count of the 254 single-member constituencies (2024 districting, counted from Wikipedia's list and checked against each heading), 46 list seats nationally, parties from the election article (`build_legislature_parties south_korea`, hand fix in `expected_parties_2027.json`), polls from Wikipedia's polling article (`build_legislature_polls south_korea`), background note `EV-south_korea`, news from Yonhap and the Korea Herald. **Honest limits: the 254 constituencies are not mapped** (no boundary file fetched; they are redrawn before 2028), and **no party leader has a portrait** -- the only free-licensed photos found (Jang Dong-hyeok, Kim Jong-hoon, Shin Jang-sik) are video frames of them speaking, Kim Min-seok's is KOGL-only; `CUTOUTS_ONLY` in `build_legislature_parties.py` keeps opaque thumbnails out.
- **Argentina 2027 is the President and both chambers** (24 October; owner, 2027-01-01: the combined countries' legislative offices, removed earlier, are back **for Argentina only**). Three buttons in the
  combined shell (`setCombinedOffice` in `map_app.js`): President as before; Chamber of Deputies (130 of 257 seats, the class elected in 2023) and Senate (24 of 72: Catamarca, Chubut, Córdoba, Corrientes,
  La Pampa, Mendoza, Santa Fe, Tucumán; the other 16 provinces are grey and say no seats are up), with one hollow dot per seat, the expected parties and no polls (no party voting-intention table was used).
  Seats are in `build_combined_manifest.py`; party lists come from `build_legislature_parties argentina:deputies` (it writes the Senate list too, without parties of provinces with no Senate race; rebuilt every
  6 hours). **Before results are wired**: these are partial renewals, so the MAJORITY / MINORITY pass must not run on the seats contested (`result_presentation.js` treats its chambers as upcoming lists only, with no labels); base any label on the
  whole chamber. PASO, governors and PARLASUR are not built.
- **Nigeria 2027** (16 January; President, 109 Senate seats, 360 House seats; `static/js/nigeria.js`: President built like Brazil, the chambers like other single-member parliaments).
  **There is no results feed** (INEC publishes only pictures of polling-unit sheets): official declarations are **typed in** to `ingestion/nigeria_declarations.json`, each with the page it
  was read from (format in `ingestion/build_nigeria_results.py`; run it to see what it rejects). Publishing that file is enough: the server rebuilds within 20 seconds on election week,
  no restart. Before a figure a hover box lists three names (national party order) and no numbers, and no card shows registered voters (owner, 2026-12-31). The President's winner is only ever INEC's declaration (a plurality is not enough); **no runoff view is built**. Candidates are INEC's final list
  (`build_nigeria_candidates`), so Nigeria has no row in `declared_candidates_world.WORLD`. No polls were found. Five split local government areas are one shape carrying two House
  seats. The President's map has the 3D Population view (owner, 2027-01-01; the Senate and House maps do not).
  While the Commission's usual download is down, `build_map_population` reads its copy on the AWS Open Data registry (address in the script).
- **Live counts say "Too Early to Call" or "Too Close to Call"**: whenever live results are coming in and the contest is not yet called, the results panel shows one of those two
  pills (`callStateBadgeHtml` in `map_app.js`), decided by the single shared rule in `app/services/call_characterization.py` -- *too early* = too little of the expected vote
  counted, or too few separate vote batches to see how it is breaking; *too close* = plenty counted from several batches, yet the system's own calling rules cannot call it.
  Nothing is labelled when the contest is called, final, empty, uncontested, or the results are not fresh. A country's builder computes it (`characterize`, a
  `ingestion/batch_log.py` batch count where the feed keeps no history) and writes `callCharacterization` into its results file; the frontend never re-derives it.
- **Every U.S. election date needs a call source** (owner, 2026-12-12: NBC had called Louisiana's runoffs and we had not; the owner wants calls of our own, earlier if we can). Three routes, whichever
  comes first: **our model** (`app/services/us_call_model.py` + `model_call_service.py`, every 20 s, basis `MODEL_PROJECTION`: U.S. Senate, House and Governor general elections and runoffs, on election
  day and the two days after; county by county through `vote_projection`; 99.5% win probability, at least 35% counted, the same pick held 5 minutes, a sudden jump or drop in the count restarts it;
  only where the feed gives counting progress or the early-vote estimate), **NBC** (the Nov 3 feed; U.S. House runoffs read their own page, `runoff_network_call.py`; stays as a backstop: the owner's decision,
  30 December 2026) and **arithmetic** (`race_calling_service`). Replayed on 504 races of 3 Nov 2026 (`python -m ingestion.backtest_us_calls`): 495 called, 0 wrong, median 34 minutes after NBC, earlier in
  109 -- the parameters were chosen on that same data, so it is not an independent test. On 12 December it would have called LA-05 at 10:05 and LA-06 at 10:12 p.m. ET against NBC's 9:59.
  Before a new election night check every race has a route besides arithmetic (none yet for legislative races, feeds with precinct counts only, or contests a state's provider does not cover --
  `LouisianaResultsProvider` reads House races and Senate specials only, not the 2027 governor or statewide ballots). Where early votes post before precincts, the old display-only county model is off.
- **Flips are decided the same way for general elections and runoffs, every year** (`election_night_summary.parties_going_in`): 2026 uses `Office.previous_party`; later years use the winner of the
  seat's latest decided general before that year (its runoff if it had one), else the sitting member marked `incumbent` on this year's candidates, else no flip is claimed. A state's two Senate seats share
  one Office row, so only the same seat counts (six years earlier, or the 2026 special). Gap: the 2027 governor seats have no earlier race held; an open one shows no flip until a sourced holder is loaded.
- **Calls are decision-desk projections, not just arithmetic**: a country with a live count by sub-national unit (municipality, state, district) with counting progress calls its contest through
  `app/services/vote_projection.py` -- each unit's uncounted vote estimated from its own progress, its split predicted from the unit's own count pooled with its region's, the final margin's
  uncertainty built from station, unit, regional, national and remaining-vote errors, and a call made at a 99.5% win probability (withdrawn only below 95%) once the count is past "too early".
  Unmodellable vote (abroad, nothing counted) is assumed to go against the leader. The error scales are conservative defaults, not fitted to past elections, and must be said so. The
  arithmetic rule (`race_calling_service`) remains an outer check. Wired for Serbia (assembly + presidential), Brazil and Israel (national totals only: the CEC feed has no geography, so the model carries a wide extra error); proportional
  legislatures also project seats (`app/services/seat_projection.py`: D'Hondt for Serbia, Bader-Ofer for Israel) with a range until the count is complete; the U.S. uses `ap_style_call_service`.
  Countries with no live results feed yet (New Zealand 7 Nov, Victoria 28 Nov) get the same treatment when one is wired. A new country's builder
  passes its units to `vote_projection.project` and stores the result under `projection`.
- **Parliamentary winners say how they can govern**: beside the WINNER / LARGEST PARTY label of every parliamentary result list (national, state and provincial), a MAJORITY label (the party holds more
  than half the seats) or MINORITY label (the most seats, short of half) appears once seats are settled. Lists that already draw their seat counts get it from the shared pass
  `addGovernmentLabelsToLists` in `map_app.js`; Serbia draws its own from the seat projection (`governmentTypeBadgeHtml`). A new parliamentary list must show "N seats" in or right after each
  party's row for the pass to find it.
- **Once a government forms, the tags become GOVERNMENT / OPPOSITION** (owner, 2026-12-10): in the party colour, replacing LARGEST PARTY / MAJORITY / MINORITY, majority governments included. Government = parties with
  cabinet posts; outside supporters are opposition; parties without seats and independents get no tag. Hand-checked, sourced rows in `ingestion/government_formations.json`, keyed like
  `certified_results.js` (`ISO3:date`, plus `:DE3` / `:scotland` / `:senedd` where a date is shared), parties written exactly as the map's rows show them. `app/services/government_formation.py` looks up every row without a government
  once a day from the day after its election (Wikipedia cabinet pages; published only when every party matches and two daily looks agree; `data/government_status.json`, with unreadable cases under `review`), then stops.
  **A new parliamentary election needs a row there** (with its party names). A government that changes later (a collapse, a new partner) is not re-checked: edit the row.
- **Multi-member constituencies show their seats on the map**: a parliamentary election whose constituencies elect several members draws one dot per seat over each (party colour; hollow while
  unallocated), shrinking as the map zooms until every dot is inside its own borders, then growing with the map. No constituency's dots may cover another's at any zoom
  (crowded ones are set beside their place with a thin line back to it). Add the map to `SEAT_DOT_MAPS` in `app/static/js/seat_dots.js` (the shared
  legislative map needs only `geography.electoral` and a `seats` figure per unit). Single-member and nationwide-list maps have none.
- **Every map has a Map Key**: each country map (and each election stage of it)
  must show the "Map Key" panel explaining its fills. Add the country's provider
  to `COUNTRY_KEY_PROVIDERS` in `app/static/js/country_key.js` (the parties /
  candidates whose colours the map uses; upcoming elections included, so the key is
  right when results arrive). `tests/test_country_map_keys.py` fails when an
  `activeCountryMap` has no provider.
- **Every election has a Background note, written the way NBC News introduces a race** (owner, 2026-12-07): a headline and two or three plain sentences (at most 420 characters, no bullet list,
  no "key issues") on who is running and what they are, why the office is in play and what is at stake. **The note sits behind a "Summary ▸" line, closed by default** (owner, 2026-12-07: out of the way until asked for), above the
  figures in a results sidebar and over the map, under the tools, where a map has no sidebar (`static/js/election_background.js`). A new country map names its note in `COUNTRY_BACKGROUNDS` (a test fails
  otherwise); write the note in `ingestion/election_backgrounds/*.json` from sources it names (only what they say), then `python -m ingestion.build_election_backgrounds`. **The notes show no links** (owner, 2026-12-05): the sources stay in the ingestion files and are not published.
  **Every U.S. primary has its own note** about the primary, never the general election's (keys end `_PRIMARY`; owner, 2026-12-05): 2026 Senate, governor, House and special primaries
  and 2027 are hand-written; 2026 statewide offices and legislatures and all 2028 primaries are drafted from the database by `python -m ingestion.draft_primary_backgrounds --as-of DATE`
  (re-run it, then build, when primary dates or candidate lists change). Notes are dated snapshots.
  **Keeping upcoming notes current cheaply** (owner, 2026-12-07): `python -m ingestion.watch_election_backgrounds` (free; no AI) compares each upcoming note's Wikipedia openings with what was there
  last time and lists only the changed ones in `output/background_watch/queue.md`. Asked to refresh the backgrounds: run it, rewrite **only** the queued notes (check the new facts), set their `asOf`,
  build, then run it again with `--reviewed KEY...`. A 2026 election still ahead needs `"watch": true` on its entry.
- **Presidential-election insets are part of the map**: overseas-vote boxes and far-flung
  regions (San Andres, Azores, Madeira, Isla del Coco, ...) are drawn *inside* the
  country's zoom layer as captioned dashed frames, France-style, via `bakedInsetLayout` /
  `renderBakedInsets` in `map_app.js` -- never as floating HTML corner cards -- so they
  zoom with the map and are never hidden.
- **The default view of a map with insets is the election map itself**: entering such a country shows the real results geometry with the same
  projection and the same inset maps, shaded neutral and not clickable, so choosing an election moves nothing and only brings in the results -- no
  silhouette, no zoom or cross-fade. Draw the default view with the results renderer (`renderPortugalSilhouette` and its siblings), add its neutral
  rules to "Default view of a map with insets" in `style.css`, and list the country in `FIXED_LAYOUT_COUNTRY_MAPS` (`map_app.js`). Elections of one
  country share one frame (Bulgaria's assembly keeps the room its presidential Abroad inset takes). `tests/browser/test_fixed_layout.py` checks it.
- **Parliamentary-election components ride on the map too**: overseas-constituency insets
  and national seat lists (top-up / party-list seat grids) live in `#map-widget-layer`
  (`map.html`), whose transform `map_app.js` keeps equal to the zoom transform, so they pan
  and zoom with the map and never hide. They are placed on the map as before -- the main
  country is NOT resized to make room. Inset maps use the dashed, captioned frame look.

If a shortcut is taken for a new country (e.g. a data source genuinely has no
sub-national breakdown yet, mirroring Wyoming's PDF case), call it out
explicitly rather than silently shipping something less capable than the US map.

## Open Decisions for the Implementer

- Which live-results provider will actually be licensed (AP is standard but paid;
  confirm budget/access before building the integration, and build
  `ResultsProvider` as a swappable interface either way).
- Leaflet+FastAPI vs. Dash — pick based on whether more value is placed on custom
  map interaction (Leaflet) or Python-only development speed (Dash).
- Whether statewide judicial/ballot-measure races are in scope alongside
  Senate/House/statewide executive offices.

## Testing Guidance

- Mock `ResultsProvider` and `calendar_service` in tests; never call live paid APIs
  in automated tests.
- Include fixture data for at least one split-timezone state (e.g., Kentucky) to
  verify poll-close-time logic.
- Include a test for the "upcoming vs. live vs. called" state-machine transitions.

## Security: the site is public (SECURITY_AUDIT.md)
The rules new work must keep; `tests/test_security.py` enforces most of them.
- **Text from sources is never markup.** Names, notes and links come from other people's pages. Data files reach `app/static/data` only through
  `ingestion/atomic_write.py` (`atomic_write_json` / `publish_generation`), which removes HTML tags; JSON answers are cleaned the same way by
  `security.JsonMarkupMiddleware`. A builder that wants emphasis or a link sends it as data (a field), never as HTML inside a string.
- **Pages run only their own scripts.** Every inline `<script>` carries `nonce="{{ csp_nonce(request) }}"`; no inline `on…=` handlers (wire controls
  with `addEventListener`), no `javascript:` links, no `eval`, no script or frame from another site. A link taken from data must be an ordinary
  `http(s)` address.
- **Owner-only tools ask `security.is_trusted_network(scope)`**, never "is the address local": anything that spends money, changes data, lists
  broadcast rooms or shows the server's workings. On a public site (`security.public_mode()`) nobody is trusted; `/api/ops/*` needs `OPS_TOKEN`.
- **An endpoint that calls an outside service or does heavy work** is added to `security.COSTLY_PATH_RE` and answers through `security.upstream_cache`.
- **A request parameter never becomes part of a file name** without a strict pattern (`^[0-9]{4}$` for a district id).
- **Google Tag Manager (GTM-MZR78WDF) loads on the public site only** (`security.analytics_container()`; owner, 2026-12-06): `base.html` adds the nonce'd loader and the CSP lets `www.googletagmanager.com`
  and Google's measurement hosts through only then. EEA/UK/Swiss visitors default to consent denied (no banner exists yet). `ANALYTICS_CONTAINER_ID` replaces or (empty) disables it.
- **Before a deploy**: `python scripts/osv_scan.py constraints.txt` reports 0 advisories; secrets go in the host's secret store, never in `fly.toml`.

## The data maps refresh themselves
(owner, 2026-12-31). `app/services/registration_updater.py` (run from the voter-registration loop) checks each state with a reader in `registration_readers.py` daily, and again from 00:00 Eastern on 1 January: DC, DE, FL, ID, KS, KY,
LA, MD, NC, NE, NJ, OK, OR, PA, UT, VA (NH keeps its own). A report replaces what is held only if it is newer, lists exactly the counties held, keeps the party split and moves believably; each figure keeps the report's own date. Status:
`data/registration_status.json` on the server. **A "rejected" or "failed" state there means a changed layout: fix its reader.** Sites that refuse scripts are loaded by hand, never worked around. The same job loads a newer Census 5-year survey when one
is published. An open home page moves to the new year at midnight (`worldYearRollOver` in `world_year.js`).

## A refresh keeps the page you were on
(owner, 2026-12-31; it used to go back to the world map). Many views have no address of their own, so `static/js/view_memory.js` (map page only, first script) keeps, per tab, the address the page was opened at and the
clicks and selections made since, and after a refresh -- only a refresh, never a new visit or link -- makes them again. A broadcast display screen is left alone. It finds things by id, by `data-*` attributes and words, or by a map
shape's d3 datum (`properties.name` / `fips`): give a new control or shape one of these. A control that is not a change of view (drawing, zoom) goes in `IGNORED`. Do not add code that sends a reload home.

## Phones and tablets
Usable **both upright and sideways** (owner's decision, 2026-12-01; the earlier "rotate your device" screen is gone). The viewport script in `base.html`
lays the page out larger than the screen and the browser shrinks it.
**Sideways they show the computer's own layout, scaled to the screen** (owner's decision, 2026-11-30): at least 1040 x 520 on a phone (about 0.75 scale),
1200 x 760 on a tablet, never enlarged on a big tablet. The owner then found the first, 1440-wide version too small and asked for **the sweet spot between
function and looks**: do not shrink further. The only sideways sizing rules allowed are in the `(pointer: coarse) and (max-height: 640px)` block of
`style.css` (phones: narrower sidebars, one-line top bar, smaller boxes over the map); nothing may move or hide.
**Upright** (600 wide on a phone, at least 900 on a tablet): the map on top, the two sidebars side by side under it, each scrolling by itself, the top bar
free to wrap, the drawing tools in a row. Rules: the "phones and tablets held upright" block of `style.css`; behaviour: `static/js/portrait.js`. A new box
placed over the map needs a place there too. Whole-map fits go through `fitClearOfControls` (`map_app.js`) so the zoom buttons and keys stay off the
country on every screen. `tests/browser/test_mobile_layout.py` checks it.

## Dark mode (Settings > Appearance)
Light is the default; the choice is kept in the browser. **Never write a second dark rule for a stylesheet rule**: `app/services/dark_theme.py` derives `/theme-dark.css` from the light sheets
(a new sheet goes in its `SOURCES`). Neutral colours turn dark; status colours never change (no `filter: invert()`). Colours that scripts set on shapes or keys are left
alone, so a new "nothing to show" grey needs a row in `NEUTRAL_FILLS`. Look at a new map in both themes.
**U.S. party colours come from `static/js/party_palette.js`** (owner, 2026-12-18) and differ by theme so a blue reads as blue and a red as red on the dark page: dark Democratic `#5a96ee`, Republican `#e9505c`,
flips `#2147d6` / `#b50f2e` / `#8248c8` (never near-black; holds are kept light so a flip reads as clearly deeper, owner 2026-12-20), a result row's winner highlight laid down four times (`WINNER_ROW`). Every U.S. painter (map, keys, bars, polls, legislature control) reads it;
the CSS-side twins are `PARTY_DARK` in `dark_theme.py` (a test keeps the two equal), and `_deep_script_colours` lifts any other very dark saturated hex a script writes (other countries' palettes) by exact value.
**Third parties and independents** (owner, 2026-12-18): Green and Libertarian have their own colours, a regular independent / minor party / write-in is grey, and only the named major independents
(`MAJOR_INDEPENDENTS` there: Osborn, Bodnar, Bengs, Achilles, Bennett) share one purple, found by name (`partyRgbFor(party, name)` in `map_app.js`). Add a name there when another independent earns it.
  **City mayoral races are the exception** (owner, 2026-12-25): no two candidates on a city's ballot look alike, in first rounds, runoffs and generals. Every no-party or independent candidate (and a second
  Democrat or Republican) has a named hue (`CITY_HUES`: never a blue or a red); only "Write-in" is grey. `CITY_CANDIDATES` lists every name (a test fails when one is missing or two share a hue), D.C.'s two
  independents for mayor are in `DC_MAYOR`, and `usesPerCandidateShading` must stay true for a city's mayoral race -- without it a general or runoff paints by party and two no-party finalists are both grey.
  Teal and the Democratic blue look alike as pale map tints: never give teal to someone who leads areas in a race where a blue Democrat does too (also tested).
  The pins on the Local Elections map still show the winner's party. A city still to vote is the upcoming orange, partisan or not (2026-12-30: that map has no key, so the blue of "primary still to come" read as a Democratic win).
**A key race's gold outline** is raised to the front of its layer (an observer in `map_app.js`), or the next state's border covers half of it.

## Keep it fast (owner, 2027-01-01)
- **No query per row.** An endpoint that walks states, races or chambers loads them together (`routes_state_legislative._load_chambers`, `election_night_summary.pending_general_runoffs`); check with a
  statement count. A new column that is searched or joined on gets `index=True` in `app/models/` (`db._ensure_indexes` creates it on an existing database). **Say the order you want** (`.order_by`):
  SQLite's order without one changes when an index is added.
- **`app/services/response_cache.py`** holds the answers of the read-only map endpoints named in `CACHEABLE_PATH_RE` for at most 15 s and drops them as soon as the database changes. Add only
  endpoints whose answer depends on the path, query, year header and database alone.
- A static file asked for with its current `?v=` is cached for good (`static_freshness`); the portrait table is `/portrait-display.js`, never inlined in a page. Images in menus and lists are `loading="lazy"`.
- The ~13 MB boundary bundles are fetched after the page has loaded, never preloaded from its head, and at low priority (at normal priority they doubled the wait for a state clicked meanwhile).
- **A click repaints before the answer.** Switching office shows neutral states (`status: "LOADING"`, `placeholderNationalGeojson`), never the old office's colours or key; picking another race strips the
  previous one's figures off the county shapes (`clearOtherRaceResults`: colour, hover box, key, multiselect; `map_transitions.js` fades from the last painted colour); a late answer must not paint over a newer choice. The stripped shapes keep the place's own fields (`RACE_FREE_PROPERTIES`: the 3D view's heights), and a county clicked meanwhile fills itself when the figures land (`refillCountyCard`). The other offices are asked for in the background and checked again when shown.

## Movement between maps (owner, 2027-01-01: one continuous motion, no breaks)
`static/js/map_transitions.js` flies the camera from the clicked shape to where the new map draws it, and back again; the old and new maps are photographed and move together. It finds view changes
**by global function name** (`enter*`, `backTo*`, `zoomInto*`, ...), so call such a function by name and never hand it straight to `addEventListener` (the Back button did, and was never animated).
**Everything on a new map must be there when the camera lands**: a renderer that draws after a fetch returns its promise (`renderBakedInsets`), so inset maps and seat dots do not pop in afterwards.
**Never give the flight or the landing a start time**: the browser starts each with its first painted frame (pinned to the click, the page's own drawing swallowed the beginning and the end).
A country's map files are fetched while the pointer rests on it (`static/js/country_preload.js`); its table is recorded by `python scripts/record_country_preload.py --base <running site>`: **run it after adding a country or renaming its files**.
Animations are Web Animations only, their copies live outside `#map` (a broadcast display is not sent frames), reduced motion skips them, and a second click or Back ends one cleanly.

## Publishing to the live website (theelectionterminal.com)
The site runs a separate copy on the owner's Windows server. **Changes here go live by themselves** (owner's decision, 2026-11-28): a scheduled
task runs `scripts/auto_publish.py`, which publishes once program files have stayed unchanged for 10 seconds and no assistant is working (Claude
Code's hooks or `busy` markers). The owner wants changes live about a minute after the work ends: keep new tests that a
publish runs (changed files under `tests/`, outside `tests/browser/`) quick -- a few seconds each file.
- **Assume anything you save will be public within minutes of your finishing.** Never end a turn leaving the program half-changed or broken. If you
  must stop partway, or the owner wants to look first, pause it: `.venv\Scripts\python.exe scripts\auto_publish.py pause` (and `resume` when
  done), and tell the owner. Claude Code marks itself busy through hooks in `.claude/settings.local.json`; other tools use `busy`/`done` (AGENTS.md).
- `scripts\auto_publish.py status` says what it is doing; its log is `scripts/logs/auto_publish.log`.
- To publish at once when the owner asks, preview then publish by hand:
  `.venv\Scripts\python.exe scripts\publish.py --dry-run`, then `.venv\Scripts\python.exe scripts\publish.py -m "what changed"`.
  It runs quick checks (compile, import, security and changed tests -- not the full suite), sends what changed, restarts if program code changed,
  puts the old files back if the site is unhealthy, then commits and pushes `main` to the GitHub repository (**public** since 9 December 2026, the owner's choice: never commit anything private). `--only PATH` publishes part (and then nothing is committed or pushed to GitHub).
- **Live data belongs to the server.** `data/` is only ever added to, the database is never touched, and a data file both sides changed keeps the
  server's copy (`--overwrite PATH` only if the owner asks). A database change made here has to be run again on the server.
- It needs the network and the login key in `~/.ssh` (`ssh ovh-terminal`); a sandboxed tool must ask to run it outside the sandbox.
- Server settings kept in `scripts/server/` (web server, start script, environment, backups) are applied by hand on the server, not by publish.

## Search results and shared links
The title, description and picture shown by search engines, Discord and other link previews are in the head of `base.html`; the icons and `share.png` in
`static/images/app/` are all the logo's trend line (`favicon.svg`) on navy (owner, 2026-12-05). `/favicon.ico`, `/robots.txt` and `/sitemap.xml` are served by `main.py`.
Views inside the home page (`/?...`) are `noindex`, their menus and headlines are `data-nosnippet`, and a visitor a search engine sends to one is moved to `/` (`routes_map._search_visitor_home`;
owner, 2026-12-06: Google had listed a 2027 view). The FAQ and the datasheet PDF are left out of search too, and a search visitor to `/faq` is moved to `/` (owner,
2026-12-13: searching the site's name opened the FAQ). A search listing changes only when the engine reads the site again, so check what the live pages serve before changing them again.

## Portraits for new elections
Candidate/leader photos go through `python -m ingestion.portrait_tool` (discover -> publish, review the result visually, `unpublish` on any defect). A portrait is a transparent
cutout (512x256 canvas) so the party colour shows behind it; never hotlink or store an opaque thumbnail. Country builders resolve photos with `portrait_manifest.canonical_for(name)`
and must not overwrite manifest-approved files. Identity must be verified against a Wikidata id; only freely licensed Commons files are used; credits live in `portrait_credits.json`.
**Framing is by the head** (owner, 2026-12-09: no large torso beside a small head): `portrait_pipeline.head_and_shoulders_box` finds the face with OpenCV's frontal-face *detector* (location only, never identity)
and cuts the figure so the head is about half of it; `python -m ingestion.portrait_framing survey|reframe [--apply]` finds and tightens loose existing cutouts (backup in `data/portrait_framing_backup`; a file with no
face found is left alone). **Faces are centred** (owner, 2026-12-09): `portrait_framing.centre` slides each cutout so the face sits on the canvas centre line (the round display is centred on it); `process()` does it for every new portrait and `python -m ingestion.portrait_framing centre --apply DIR ...` for existing ones. After reframing, refresh the manifest hashes (`portrait_manifest` assets) or `tests/test_portraits.py` fails. Only posed photos are used: a candidate whose only free photo is mid-speech keeps the placeholder.
