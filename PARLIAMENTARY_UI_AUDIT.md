# Parliamentary election layout and constituency audit

November 13, 2026

## Applied layout

The cleaned-up Victoria view is the reference for the existing parliamentary interfaces.

- The right sidebar holds the election-wide party summary. This remains the national, provincial or state summary when a constituency or locality is selected.
- A map selection opens that area's information in the left sidebar. A subsequent selection replaces the previous card. Local back links return to the parent area's results.
- Overview screens use compact scrolling party rows through the existing parliamentary components. Election timelines, outgoing seat blocks and automatic constituency directories are removed from the affected overviews.
- Upcoming elections show the available party metadata and count status. Current votes, percentages, seats and changes appear when the corresponding result data exists.
- Existing geographic/tree-map controls, shading, election/chamber choices, electoral tiers and overseas components remain available according to their existing data and supported views.

## Inventory

The selectable parliamentary inventory contains **55 views**, counted by election interface rather than individual geographic constituency. Tests open each interface and select a map unit. Additional tests exercise deeper localities and alternative electoral geographies.

| Group | Views inspected |
| --- | --- |
| Existing national parliamentary maps and reporting geographies | Hungary, Thailand, Nepal, Vietnam, Malta, Denmark, Faroe Islands, Japan, Barbados, Sweden, Russia, Morocco, Algeria, Antigua and Barbuda, Kazakhstan, Latvia, Israel, New Zealand, Bulgaria's National Assembly and Serbia's National Assembly |
| UK and devolved parliaments | Westminster by-elections, Scottish Parliament, Senedd |
| Spanish chambers | Congress and Senate |
| Other combined-election interface with an active legislative office | El Salvador Legislative Assembly |
| Upcoming national constituency interfaces | Italy, Poland, Estonia, Slovakia, Andorra, Switzerland |
| Australian state parliaments | South Australia and Victoria |
| Canadian provincial parliaments | British Columbia and Quebec |
| German state parliaments | Baden-Wuerttemberg, Sachsen-Anhalt, Rheinland-Pfalz, Mecklenburg-Vorpommern and Berlin |
| Manifest-based national legislative interfaces | Mexico, UAE, Greece, Montenegro, Fiji, Papua New Guinea, Angola, Lesotho and Finland |
| Manifest-based provincial/devolved interfaces | Manitoba, Alberta, Prince Edward Island, Northwest Territories and Northern Ireland |

The inventory includes the existing reporting-area displays used by national list elections. Their map units retain their source definitions. A reporting district or reference region does not acquire seat-allocation powers through this layout update. Nonpartisan membership categories, national list seats, constituency seats, leveling seats and overseas constituencies keep their existing data models and components.

## Findings and implementation

All application changes for this audit are in `app/static/js/map_app.js`. Regression coverage is in `tests/browser/test_parliamentary_layout.py`, with the existing Victoria and parliamentary parity checks updated for the requested layout.

| Priority | Confirmed issue | Implemented fix |
| --- | --- | --- |
| High | Selecting an upcoming constituency replaced the party summary with a candidates-not-announced placeholder. | Italy, Poland, Estonia, Slovakia, Andorra, Switzerland and El Salvador keep their party overview on the right. Their selected-area status remains on the left. Spain's municipality drill also keeps the election overview. |
| High | The shared card mover could treat an arriving national summary as constituency results, move it left and clear the right sidebar. | Record overview headings and recognize the established summary headings, including summaries arriving after a fast selection. |
| High | A municipality or precinct selection could leave the previous constituency card in place because an existing card prevented another transfer. | Replace the old local card on each selection, including empty-result states. Retain the actual constituency name when a renderer uses the generic heading “Constituency Results.” |
| High | Repeated local selections could bind a back link to an older element with the same ID. | Scope the Hungary, Denmark, Greenland and Sweden back-link lookup to the newly rendered panel. Verify repeated selections and the return to parent results. |
| High | Kazakhstan's asynchronous country outline could arrive after its election opened and replace the interactive regions with an unclickable outline. | Check the current country and election selection before drawing the outline. Apply the same current-view check to delayed region rendering. Browser regressions hold the outline response until after election selection or a return to the world map. |
| Medium | UK by-election candidates were rendered into the overview panel and depended on a generic restoration function with a different name. | Write the by-election candidates directly into the constituency card and retain the UK party-leader summary on the right. |
| Medium | South Australia's older renderer still appended the full district directory. Its pending-results branch contained the old timeline and historical seat block. | Use the compact Australian parliamentary summary for both state elections. Remove the obsolete directory renderer and listener. |
| Medium | Canadian summaries used uncapped seat rows with a separate format and selected the first party as largest even in a tie. | Use the shared parliamentary row format and one scrolling group. Display Quebec's existing vote totals and percentages. Determine the largest party through the shared tie-aware rule. Keep the published BC ballot-box percentage. |
| Medium | German upcoming-state summaries exposed the outgoing Landtag composition and an outgoing-seat heading. | Use metadata-only party rows while current results are unavailable. Completed-state summaries keep sourced results and use the shared largest-party rule. |
| Medium | Russian regional selection produced all single-mandate candidate lists at once. | Show the selected region's summary or selected district's candidates on the left while retaining the national summary on the right. Unmapped disputed-territory constituencies use a compact left-side chooser backed by the existing constituency records. |
| Medium | Morocco split the overview into two separately scrolling party lists. | Combine the existing party rows into one compact scrolling summary. |
| Medium | Government labels were suppressed on provincial/state summaries because their containing map was classified as drilled in. | Allow government labels on election-wide summaries in the right sidebar while keeping local cards scoped to their selected area. |

The implementation reuses `legislativePartyRowHtml`, `parliamentPartyRowHtml`, `parliamentLargestParty`, `parliamentSeatChangeHtml` and `parliamentStatusLineHtml`. Election totals, seat-allocation calculations, source files and race-calling rules are outside the changes made for this layout audit.

## Verification

All **55 selectable parliamentary interfaces** passed the entry and map-selection checks across the survey and targeted rerun. There are **70 passing browser checks** across the inventory, deeper navigation, delayed rendering and compatibility checks. The data/helper suite passed another **57 checks**.

- `output/parliamentary_layout_verified.log` records the 55-interface survey, with 53 passing cases and two failures in Russia and Kazakhstan. Both defects were repaired. `output/parliamentary_remaining_verified.log` records the two passing reruns and three additional regressions, five passing checks in 24.35 seconds. The additional checks cover the delayed Kazakhstan outline after election selection or country exit and the Russian constituency chooser's candidate/back navigation.
- `output/parliamentary_secondary_verified.log` records **9 passing deeper-navigation checks**, covering repeated municipality/precinct selections and back links, Greenland's Folketing constituency, Japan's single constituencies, Scottish regions, Maori electorates, a real configured UK by-election and the Faroe Folketing constituency.
- `output/audits/parliamentary_ui_2026-11-13/` contains per-view JSON records of entry, overview heading, selected map unit, sidebar content and JavaScript errors.
- Current screenshots for Victoria, Kazakhstan and Baden-Wuerttemberg were visually reviewed at a 1440-by-1000 viewport. They show the selected-area card on the left and the compact election-wide party summary on the right. The PNG files are in the same evidence directory.
- The parliamentary data/helper suite passed **57 checks**, covering the reference helpers, Australian/Victorian data, legislative manifests and map-key providers. JavaScript syntax and Ruff checks also passed.
- `output/parliamentary_compatibility_verified.log` records **3 passing checks** in 17.73 seconds. Victoria retains compact pending, counting and final summaries, district selection, tree-map and shading controls. The shared explanatory-text filter retains short state messages and supports the existing hints option.

The first automation included five combined-country shells without configured legislative offices and used an incorrect UK button selector. Those inventory/setup issues were corrected. The El Salvador selection defect and the deeper card/back-link defects were fixed in application code. An intermediate browser run encountered Windows network suspension. Its results were rerun and the raw logs are retained. Browser tests use isolated Chrome pages on this laptop and manipulate only their own DOM/test snapshots.

## Coverage gaps

The current combined manifest configures **presidential offices only** for Libya, Kenya, Argentina, Guatemala and Palestine. These country shells do not currently expose a legislative election that can be certified against the parliamentary interaction contract. The audit records this implementation gap rather than treating a hidden legislative control as a completed parliamentary interface. Adding those elections requires the corresponding legislative office metadata and source-backed constituency/result data, then the same browser checks.

Several existing maps intentionally use reference/reporting units or have pending candidate data. Their current boundaries and unknown-data messages remain authoritative for the interface. This audit verifies layout and navigation against the program's available datasets. It does not independently certify external election dates, complete candidate rosters, source freshness or certification flags.

For the Russian disputed-territory records, individual constituency boundaries are unavailable in the current data. The left-side chooser provides access to the existing candidate records and keeps the territory qualification visible. It creates no new boundary geometry.

## Reproducing and reviewing

From the program directory, use the project's virtual-environment Python. Set `ELECTION_TEST_SERVER_URL` to the normal running server when testing against it.

```powershell
$env:ELECTION_TEST_SERVER_URL='http://127.0.0.1:8000'
.venv/Scripts/python.exe -u -B -m pytest tests/browser/test_parliamentary_layout.py tests/browser/test_victoria_layout.py -q
.venv/Scripts/python.exe -u -B -m pytest tests/test_parliament_parity.py tests/test_australia_states.py tests/test_vic_live.py tests/test_legislative_shells.py tests/test_country_map_keys.py -q
node --check app/static/js/map_app.js
```

The pre-audit application copy is `output/backups/parliamentary_ui_2026-11-13/map_app.js`. Review task-specific differences against that copy when investigating a regression. It includes the earlier Victoria and border-dot fixes, so reverting unrelated repository changes would lose separate work. Refresh the program pages to load the updated script.
