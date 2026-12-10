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
  [--apply]`. A report is stored only if its sums hold and its Governor vote agrees with the county result already held; a precinct name the matcher cannot place needs a `precincts` entry
  with its evidence. New York City: `python -m ingestion.municipal_expansion --dataset ny-city`. Loads change the database: **run them again on the server** (or copy the new rows across).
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
- **Keep whole-map fits cheap**: `fitClearOfControls` projects a country once and answers every further question by scaling that drawing (`projectedShape`); re-projecting borders inside its
  search froze the page ~10 s per national map. State outlines fetched again are given the first copy's geometry (`keepStateOutlines`) so fitted layouts are reused.
- **No fabricated data**: If a data source is unavailable, show "data unavailable"
  in the UI rather than generating placeholder numbers.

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
- **One count-progress block for every election, the U.S. included**: the green bar, then `X% Expected Vote In`, then under it `N Votes Estimated Remaining` (`0` once final; omitted, never
  invented, when the source gives no figure). U.S. panels draw it with `expectedVoteInHtml` in `map_app.js`; every other map is normalized by `declutter.js`, which also adds the bar where a map
  had none. 2027 elections are excluded from the bar.
- **Certified elections show no count progress** (owner, 2026-12-04): once an election's results are certified, its maps have no "Votes Left" shading and no progress bar / "X% Expected Vote In" /
  votes-remaining lines, hover boxes included (`static/js/certified_results.js`). Certified U.S. races lose them even where the figures held stop short of the full count (owner,
  2026-12-05); in other countries a block saying its own area is under 99.5% counted is still shown.
  Certification is a fact, never assumed from time passed: hand-checked rows in `ingestion/certified_elections.json`, plus what `app/services/certification.py` finds -- every election is looked up
  30 days after it and then daily until found (Global Election Index; `data/certification_status.json`; a builder that reads an official declaration calls `record_certification`).
  A new country map names its election in `COUNTRY_ELECTIONS` (a test fails otherwise); when certified figures differ from election night's, load them.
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
- **Same visual/UX language**: same choropleth shading conventions (margin vs.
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
  Only a "Declared" / "Announced" / "Nominee" heading counts (never potential, filed-paperwork, interested, declined or withdrawn). `declared_candidates_updater.py` re-reads
  Wikipedia every 3 hours on the server: world presidential lists (`declared_candidates_world.WORLD`; a new presidential election needs a row there), 2027/2028 U.S. Senate,
  governor and House races in the database and the 2028 presidential lists (`declared_candidates_us.py`; `python -m app.services.declared_candidates_us` previews, `--apply` writes).
  Fetches use `declared_candidates.fetch_articles` (generic client name) and download no pictures.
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
- **Live counts say "Too Early to Call" or "Too Close to Call"**: whenever live results are coming in and the contest is not yet called, the results panel shows one of those two
  pills (`callStateBadgeHtml` in `map_app.js`), decided by the single shared rule in `app/services/call_characterization.py` -- *too early* = too little of the expected vote
  counted, or too few separate vote batches to see how it is breaking; *too close* = plenty counted from several batches, yet the system's own calling rules cannot call it.
  Nothing is labelled when the contest is called, final, empty, uncontested, or the results are not fresh. A country's builder computes it (`characterize`, a
  `ingestion/batch_log.py` batch count where the feed keeps no history) and writes `callCharacterization` into its results file; the frontend never re-derives it.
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
  puts the old files back if the site is unhealthy, then commits and pushes `main` to the private GitHub repository. `--only PATH` publishes part.
- **Live data belongs to the server.** `data/` is only ever added to, the database is never touched, and a data file both sides changed keeps the
  server's copy (`--overwrite PATH` only if the owner asks). A database change made here has to be run again on the server.
- It needs the network and the login key in `~/.ssh` (`ssh ovh-terminal`); a sandboxed tool must ask to run it outside the sandbox.
- Server settings kept in `scripts/server/` (web server, start script, environment, backups) are applied by hand on the server, not by publish.

## Search results and shared links
The title, description and picture shown by search engines, Discord and other link previews are in the head of `base.html`; the icons and `share.png` in
`static/images/app/` are all the logo's trend line (`favicon.svg`) on navy (owner, 2026-12-05). `/favicon.ico`, `/robots.txt` and `/sitemap.xml` are served by `main.py`.
Views inside the home page (`/?...`) are `noindex`, their menus and headlines are `data-nosnippet`, and a visitor a search engine sends to one is moved to `/` (`routes_map._search_visitor_home`;
owner, 2026-12-06: Google had listed a 2027 view). A search listing changes only when the engine reads the site again, so check what the live pages serve before changing them again.

## Portraits for new elections
Candidate/leader photos go through `python -m ingestion.portrait_tool` (discover -> publish, review the result visually, `unpublish` on any defect). A portrait is a transparent
cutout (512x256 canvas) so the party colour shows behind it; never hotlink or store an opaque thumbnail. Country builders resolve photos with `portrait_manifest.canonical_for(name)`
and must not overwrite manifest-approved files. Identity must be verified against a Wikidata id; only freely licensed Commons files are used; credits live in `portrait_credits.json`.
**Framing is by the head** (owner, 2026-12-09: no large torso beside a small head): `portrait_pipeline.head_and_shoulders_box` finds the face with OpenCV's frontal-face *detector* (location only, never identity)
and cuts the figure so the head is about half of it; `python -m ingestion.portrait_framing survey|reframe [--apply]` finds and tightens loose existing cutouts (backup in `data/portrait_framing_backup`; a file with no
face found is left alone). **Faces are centred** (owner, 2026-12-09): `portrait_framing.centre` slides each cutout so the face sits on the canvas centre line (the round display is centred on it); `process()` does it for every new portrait and `python -m ingestion.portrait_framing centre --apply DIR ...` for existing ones. After reframing, refresh the manifest hashes (`portrait_manifest` assets) or `tests/test_portraits.py` fails. Only posed photos are used: a candidate whose only free photo is mid-speech keeps the placeholder.
