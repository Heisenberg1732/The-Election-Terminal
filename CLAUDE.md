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
- **No fabricated data**: If a data source is unavailable, show "data unavailable"
  in the UI rather than generating placeholder numbers.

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
