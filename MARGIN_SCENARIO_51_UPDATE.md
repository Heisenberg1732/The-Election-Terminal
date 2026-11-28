# Calibrated 51% Margin Map scenarios

The displayed target used to be inflated by a historical-swing buffer, and the
old turnout/conversion arithmetic could overshoot it. The ingestion driver now
publishes `compute_close_state_scenario`: a common shift in historical party odds
at fixed modeled turnout, calibrated to the requested 51/49 two-party target.
Largest-remainder allocation preserves each reporting unit's turnout and hits
the statewide target within half a vote. Both alternatives use the same turnout.

Historical inputs remain in the database. The ordinary baseline uses loaded
2024 presidential and available 2022 Senate/Governor results. Alaska uses 2024
presidential party patterns, with 2022 still informing turnout; its independent
and multi-Republican midterm fields are not comparable D/R baselines. Missing
source geography is excluded, not filled with invented votes. The legacy lever
calculator is retained for compatibility but is not published by the driver.

Office/race/candidate IDs, scenario keys, result APIs, colors and layouts remain.
Optional `modeled_method` metadata distinguishes the current model from legacy
conversion details. Sidebar descriptions and county tooltips identify the
fixed-turnout hypothetical model. No modeled independent conversions are shown.
Real results, polling, candidate races and projections are outside this rebuild.

Validation: 37 model tests, including exact totals, bounds, symmetry, missing
data and Alaska baseline selection; all 102 generated statewide scenarios were
validated before publication. Previous hypothetical records are backed up in
`tmp/pdfs/margin_records_before_51.json`. Rebuild using
`python -m ingestion.compute_margin_scenarios` after historical input updates.

The standalone PDF is retained under `output/pdf/` and published
under `app/static/documents/`, with a one-click FAQ download. The current print
edition has 150 US Letter pages (75 sheets printed double-sided): 113 content
pages and 37 blank pages. It contains 12 statewide reference maps, two Maine
Township Number Key pages, one New Hampshire Township Number Key page, and
24 colored scenario maps (one per party's 51% victory for each state), followed
by 70 repaginated table pages and the source pages. The former 24 enlarged township
detail maps are removed. Reference maps retain completely blank reverses.
Maine's two Township Number Key pages share the front and back of one sheet;
New Hampshire's single key page retains a blank back. Each state's Democratic
51% scenario is on the front of one sheet with its Republican 51% scenario on
the back. All original maps, keys, tables, and source pages are preserved.
Each state's tables start on a new front; tables belonging to
the same state print back-to-back. A full blank divider sheet separates adjacent
states, with an additional blank reverse where an odd table count requires it.
The sources start on a new front. Original content-page footer numbers are
retained; blank pages have no printed footer. Print all pages, one PDF page per
side, with blank-page skipping disabled so physical sheet alignment is preserved.
The reproducible post-processing step is `tmp/pdfs/duplex_layout.py`; its manifest
records physical page positions and all blank-page purposes.
Maine and New Hampshire use their original 10-digit township/MCD units on EVERY
map; no township is split, aggregated into a county, or omitted. Their reference
maps carry numeric labels for all 529 Maine and 259 New Hampshire town-level
units. The separate keys give each number's full township name, in alphabetical
order; repeated names are distinguished by county and map identifier as needed.
Each key is on the next sheet after its state's reference map, following the
map's blank reverse. A prominent blue NUMBER KEY: NEXT SHEET link jumps to it,
and PDF bookmarks expose both keys. Map numbers also appear before township
names in every Maine and New Hampshire table. The County column is removed from
those tables and the first column is titled Township. Table pagination measures
actual row heights instead of imposing the old 18/23-row limits; most continuation
pages now carry 28 rows while retaining the previous body font size.
Labels are single-line, without hyphenation or leader lines. A short numbered
full-name key handles names too long for an interior label. Every map label's
true font glyph bounds are strictly inside its own polygon; the old outside-
boundary fallback is removed. Numeric labels shrink where necessary. At Letter
size, some very small coastal/urban units require PDF zoom to read their numbers;
none are omitted or moved outside their boundaries. Alaska uses just
district numbers, with urban inset panels. The three bottom boilerplate notes
are removed and map frames are enlarged; only a page number remains below maps.
Colored maps omit unit names and use the application's continuous D/R margin
colors, capped at 40 points; missing model output stays gray. The former gradient
legend strip is replaced by horizontal, labeled swatch rows for each party:
0-10%, 10-20%, 20-30%, and 30%+, matching the application's margin key. All 24
scenario maps show both parties' statewide modeled vote counts and shares above
the map. These totals are summed from the original saved figures, not new
estimates. All tables remain landscape.
The superseded one-page-per-state compact table layout is not used.
Maine lists all 529 town/township map units individually:
440 have existing modeled votes and 89 are marked unavailable. The Maine town
snapshots reconcile exactly to the former 16 county roll-ups; the other five
states' figures are unchanged. Alaska retains its 40 State House districts.
The added states are Georgia (159 counties), Minnesota (87), Nevada (17
counties/county-equivalents), New Hampshire (259 town-level map units, 241 with
model results and 18 unavailable), Oregon (36 counties), and Wisconsin (72).
Their figures come from existing published scenarios; no application election
data was recalculated. The legacy PDF URL stays stable, while downloads now use
the filename `51_percent_margin_scenarios_print_edition.pdf`.
Regenerate the print layout with
`python -m tmp.pdfs.build_margin_report --reuse-values`.
Geometry helpers are in `tmp/pdfs/reference_maps.py`; page rendering is in
`tmp/pdfs/clean_map_pages.py`. A read-only session loads existing geometry.
`python -m tmp.pdfs.verify_reference_maps` checks township identifiers and exact
number-key coverage, all 1,729 identified units, zero leader lines/hyphenated
labels, strict glyph-boundary containment, working key links, scenario colors
and statewide totals, horizontal margin legends, and Letter sizing.
`python -m tmp.pdfs.verify_duplex_layout` checks every physical sheet boundary,
all 12 blank reference-map reverses, Maine's front/back key pair, New Hampshire's
blank key reverse, all 12 front/back scenario pairs, and the 11 full state-divider
sheets. The spacing-only revision was also checked for pixel-identical preservation
of all 111 map/key/table/source pages; only the two introductory pages changed
their printing instructions. `python -m tmp.pdfs.verify_tables` checks all 8,705 rendered
table cells against the original saved scenario figures, confirms every locality
and total appears once, and checks the Township headers and fuller page layout.
Table placement and row bounds are recorded in `tmp/pdfs/table_manifest.json`.
Its twenty-four scenario tables were compared row-by-row with the saved
scenarios and running API. Maine discloses unresolved returns; Alaska uses 40 actual House reporting districts
and is explicitly not presented as a borough/county model. Tables are illustrative
51% sensitivity scenarios, not forecasts or unique minimum-winning distributions.
