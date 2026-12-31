# Parliamentary constituency and subdivision audit

Reviewed November 13, 2026. Covers the 55 selectable parliamentary interfaces identified in `PARLIAMENTARY_UI_AUDIT.md`, their alternative electoral tiers, and the available local-result datasets. The inventory below accounts for all 55 interfaces. The recommendations establish the requested click behavior and identify the implementation work.

## Navigation implementation following approval

The constituency click rule has now been implemented using existing program data.
The research tables below describe the pre-implementation snapshot; their code
line numbers refer to that snapshot.

- Vietnam and the other interfaces that previously isolated a single outline
  without usable child results now show their existing left result card while
  retaining the overview, pan and zoom. This includes both Japanese ballot views,
  Scottish constituency/list-region selections, UK by-elections, and the existing
  geometry-only Swiss and Spanish paths. National summaries and their styling stay
  in place. The legislative side of El Salvador follows the same rule.
- Existing municipality/precinct navigation remains for Denmark, Sweden, Latvia,
  Bulgaria and Greenland. Real administrative-region-to-member-constituency
  navigation remains available. Morocco now uses parallel nationwide regional-list and local-list maps (December 3, 2026); a region click opens a result card, not the other ballot tier.
- Hungary checks child geometry, source parent identifiers and exact candidate
  reconciliation at selection time. With the audited files, 73 of 106 seats qualify
  for child maps. The other 33 use the constituency card: the union of 23 seats
  with unmatched totals and 17 primary parents containing a whole municipality
  spanning multiple seats. These sets overlap. Official constituency totals are
  retained; no votes are allocated or modified to force a match.
- Denmark's Faroe Folketing constituency currently has only territory totals
  connected. Its selection therefore keeps the Danish overview. Greenland retains
  its five-municipality drill.
- Requests are scoped to the latest selection, country, world year, office and
  map granularity. Leaving a country, changing electoral context, closing a card
  or selecting another shape cancels pending card updates. Delayed silhouettes
  for 14 parliamentary country maps are also prevented from replacing an already
  revealed election map. This fixes a reproduced Barbados loading race.
- New Zealand retains its current electorate-card behavior. New voting-place
  adapters and the other additional source integrations below remain future work;
  this navigation implementation does not represent them as connected coverage.

No election result files, ingestion scripts or CSS styling were changed for this
implementation. Future maintainers can find the navigation rule in `CLAUDE.md`.

Implementation verification covered all 55 audited interfaces. The broad browser
run passed 82 of 83 cases and reproduced the delayed UK silhouette overwrite.
After that fix, six UK checks passed, including the failed case, an added delayed
UK silhouette regression, and a live-card/context-change regression. Combining
the latest result for each case gives **85 browser cases passed**. Ten additional
offline data/API checks passed, along with JavaScript syntax validation and Ruff
on the browser tests. The latest-case accounting and original JUnit reports are
retained in `output/audits/parliamentary_subdivisions_2026-11-13/` as
`navigation_implementation_validation.json` and the referenced XML files.

The actual JavaScript reconciliation helper was also checked against all 106
Hungarian seats, including recorded zero votes and unknown counts. Its per-seat
decision record is `hungary_navigation_coverage.json`. Vietnam's zoomed overview
and left result card were visually inspected in
`output/audits/parliamentary_ui_2026-11-13/Vietnam_leaf_zoom.png`.

## Click rule

A constituency with published, correctly matched local results should open its local reporting map when selected. Selecting a local reporting unit opens its results in the left sidebar. A constituency with constituency-level results alone should open its results in the left sidebar while retaining the current map, zoom and pan. The election-wide party summary stays on the right in both cases.

Apply the rule to the particular election, chamber, ballot, constituency and boundary version. A country-wide `hasSubdivisions` flag cannot express all the cases found in this audit.

| Evidence for the selected constituency | Required behavior |
| --- | --- |
| Verified child reporting polygons, source identifiers and matching election results | Open the constituency's subdivision map. Color each child from its own results. Click a child for its results on the left. |
| Verified child reporting roster and current boundaries, with an upcoming count | The same child map can open with pending-result styling. Fill it as the current election's results arrive. |
| Published voting-place results with verified coordinates | Open a voting-place point map inside the constituency. Click or hover a point for that place's results. Preserve separate nongeographic returns. |
| Child results exist, but the matching boundaries or coordinates have yet to be connected | Show the constituency's results on the left. Record the missing integration as work to complete. Enable the child map when that integration is ready. |
| Constituency-level publication is verified, with no usable smaller breakdown for this contest | Show the constituency's results on the left. Retain the current map extent. |
| Smaller results are unverified or the source cannot currently be accessed | Use the constituency result card and retain an explicit research gap in the capability record. Recheck when the source publishes a new release. |
| A previously working child feed fails temporarily | Keep its last valid child map and identify stale data. Retain the established geography capability across retries. |

Polling locations require particular care. A school or hall receiving votes has a point location. Its votes can come from several residential areas. A polygon choropleth requires evidence that the reported votes belong to that polygon. Geographic clipping can fix display boundaries, but allocating votes across a split municipality requires source results for those constituency portions.

## Findings requiring attention

| Priority | Finding and evidence | Recommended action | Confidence / effort |
| --- | --- | --- | --- |
| High | New Zealand publishes voting-place information, and the project has a voting-place parser/API. `showNzElectorateDetail` currently creates only a result card. There is no frontend call to `/api/nz/electorate/{name}/voting-places`. The configured XML metadata and electorate-directory URLs both returned HTTP 404 in this audit. | Validate the current official voting-place source, repair or replace the source adapter, then connect an on-demand point map. Treat the present backend as incomplete integration. | Code and HTTP findings confirmed. Medium. |
| High | Hungary has 3,177 municipality polygons and 3,177 result records. However, candidate totals rolled up by the recorded parent match only 83 of 106 constituency results. Twenty-three municipality polygons list multiple constituencies in `all_oevk`, while the renderer filters a single `constituency_id`. Some constituencies have no municipality rows under that filter. | Obtain constituency-specific polling-area or municipality-portion returns and matching geography for affected seats. Validate parent totals before claiming complete coverage. Preserve usable local data in the other constituencies. | Counts and filtering confirmed. Medium to large. |
| High | British Columbia's 2024 voting model combines multiple residential voting areas at voting places. Elections BC explicitly states that voting-area-level results are no longer available for that election. | Use the applicable election's voting-place returns as points or source-defined combined reporting units. Verify the 2026 contract independently. A residential voting-area boundary file alone cannot establish local vote counts. | Official publication confirmed. Medium. |
| High | Sweden's 6,312 mapped precinct records join exactly to 6,312 polygons, but their party totals fall short of all 29 constituency totals. The parser deliberately excludes nongeographic collection districts while constituency totals include them. The national metadata records 6,626 reporting districts, a difference of 314. | Keep geographic precinct shading. Add explicit collection/late-vote buckets and coverage accounting so mapped precincts plus the published nongeographic buckets reconcile to each constituency. Retrieve those bucket records from the same source generation. | Exclusion and residual confirmed. Medium. |
| High | Many click handlers zoom to and redraw a single constituency outline even though no child result layer is loaded. UK Westminster, Thailand, Nepal, Malta, Japan's single-member seats, and several upcoming-country renderers contain this pattern. Scotland and Senedd also zoom without loading smaller result areas. | Route leaf selections directly to the left result card. Use a shared capability check before starting a geographic transition. Apply it to both geographic maps and tree maps. | Code confirmed. Medium. |
| Medium | Russia's district detail loads municipality/raion outlines, but they are transparent and provide name-only tooltips. The code explicitly says it has no per-raion votes. Switzerland has municipality polygons and upcoming-state tooltips, but no corresponding local election-results adapter. | Track geometry and result availability independently. Preserve boundary previews where appropriate, and enable result shading only when verified child results are connected. | Code confirmed. Medium. |
| Medium | Several country shells display administrative reference units before real electoral constituencies have been implemented. | Establish actual seat constituencies before adding a constituency-to-locality path. Keep reporting-area navigation identified in the data model. | Manifest confirmed. Large for missing constituency layers. |
| Medium | Postal, overseas, special and combined-box returns can be omitted from a geographic map even when included in the parent total. | Keep those returns in named nongeographic buckets and use source totals for the constituency. Validate mapped totals plus all explicit buckets. | Confirmed in Sweden and Latvia. Small to medium per adapter. |

New Zealand's preliminary-results release confirms voting-place results are published. The current official electorate page inspected here exposes aggregate candidate and party totals. Discovery of a functioning current per-place endpoint remains necessary. The failed XML URLs are evidence about the configured adapter, rather than proof that the country withholds local data. [Electoral Commission release](https://elections.nz/media-and-news/2026/2026-general-election-preliminary-results), [current Auckland Central page](https://electionresults.govt.nz/electionresults_2026_preliminary/electorate-details-01.html).

British Columbia's publication explains both the older residential-area reporting system and its replacement by voting-place reporting. Quebec has a different rule. Election-day polling-station results can correspond to a polling subdivision, while advance and other voting methods combine areas. The appropriate map treatment therefore differs by province and voting method. [Elections BC reporting explanation](https://elections.bc.ca/news/2024-provincial-election-sov-available/), [Elections Quebec reporting explanation](https://www.electionsquebec.qc.ca/en/understand/understanding-voting/provincial-election-results-by-polling-station/).

## National parliamentary interfaces, 20 views

“Confirmed” in the publication column means a smaller official breakdown was located, with the stated year or timing. Current-year ingestion, boundary matching and reconciliation remain separate checks. “Unverified” means the investigation did not establish a usable public smaller breakdown for that contest.

| Interface | Published local breakdown | Current program and prescribed path | Sources |
| --- | --- | --- | --- |
| Hungary | Municipality/polling-station reporting exists. | Existing municipality drill. Keep it for validated parents and repair split-municipality coverage in the 23 unreconciled constituencies. | [NVI 2026 publication guide](https://portal-api.valasztas.hu/files/697781cbaf353d0002c0b904/2026_press_fuzet.pdf) |
| Thailand | ECT provides constituency and party-list count reports through central/provincial offices. A complete machine-readable station feed and current parent crosswalk remain unverified. | Current detail redraws one constituency. Show the left result card until the smaller reporting rows and locations are verified. | [ECT 2026 count-report notice](https://www.ect.go.th/ect_th/th/db_119_ect_th_cms_1/8091) |
| Nepal | Inspected EC result service exposes parliamentary constituency totals. A complete smaller parliamentary result dataset remains unverified. Local-government ward election results concern a separate contest. | Current constituency-only drill. Use the result card while researching the parliamentary source. | [EC parliamentary results](https://result.election.gov.np/ElectionresultCentral.aspx) |
| Vietnam | Official 2026 publication reports candidates by electoral unit within provinces. Smaller precinct/ward candidate returns remain unverified. | Current polygons are 34 administrative provinces. Loaded candidate records carry electoral-unit numbers and null vote counts in the inspected roster. Implement actual member constituencies first, then determine child eligibility per electoral unit. | [Official National Election Council document on a government host](https://truongchinhtri.laichau.gov.vn/index.php/tin-tuc-su-kien/cong-bo-danh-sach-500-nguoi-trung-cu-quoc-hoi-khoa-xvi-2214.html?download=1&id=0) |
| Malta | Official candidate results provide electoral-district STV count stages. Public smaller geographic candidate totals were unverified. | District result card. Retain STV counts and transfers as count stages. | [Electoral Commission 2022 results](https://electoral.gov.mt/ElectionResults/General?v=887&year=248) |
| Denmark | Results are published by storkreds, nomination district and polling district. | Existing storkreds-to-92-opstillingskredse drill is appropriate. All ten storkreds reconcile by party in loaded data. Smaller polling-district integration can follow verified source/boundary matching. Greenland is a separate Folketing constituency with five loaded municipality records. | [Statistics Denmark geographic reporting levels](https://www.dst.dk/en/Statistik/dokumentation/documentationofstatistics/national-elections-in-denmark/statistical-presentation) |
| Faroe Islands | Voting-place breakdowns are published. The Logting has used one nationwide constituency since the 2008 election. | The program's six region shapes are reporting/navigation areas. Preserve that role. Add verified voting places within the reporting view when data is integrated. Keep the separate Folketing contest identified. | [Government electoral reform](https://www.government.fo/en/news/news/national-elections-in-january-2008), [public broadcaster's election archive](https://kvf.fo/val/) |
| Japan | Official candidate vote tables include municipality or constituency-part-of-municipality breakdowns. | Current single-member detail redraws one seat. Add municipality/ward-part results after an exact constituency crosswalk. PR-block views need their own party-vote hierarchy and totals. | [Official candidate-by-municipality table](https://www.pref.saitama.lg.jp/documents/260119/r06_bs_kaihyo_k.pdf), [Tokyo 2026 candidate count](https://www.senkyo.metro.tokyo.lg.jp/election/shuugiin-all/shuugiin-sokuhou202602/syosenkyo-result) |
| Barbados | The official 2022 report contains candidate votes by polling station within constituencies. Equivalent 2026 local data still needs verification. | Current constituency detail has no smaller result layer. Add matching polling divisions or points for elections with verified returns. Keep a constituency card for a year whose local data is unavailable. | [Official report and station tables](https://www.barbadosparliament.com/uploads/sittings/attachments/0e1fd7232f0c1e5ab13df94b06e5cfd5.pdf) |
| Sweden | Official precinct results and precinct polygons are available, including 2026 geography. | Existing valkrets-to-valdistrikt drill is appropriate. Retain the separate collection-district votes in reconciliation and coverage. | [Valmyndigheten raw data and GIS files](https://www.val.se/valresultat-och-statistik/statistik-och-data/radata-val-2026) |
| Russia | The current app has region and single-member-district totals. It has 213 files of internal administrative geometry. This audit did not verify a complete accessible current per-station/subdistrict result source. | Preserve the real district-selection tier. A single-member district currently has a result card plus name-only internal boundaries. Enable a result subdivision drill only after smaller returns are verified. Keep disputed-territory qualification. | Current code and data evidence in the findings table. Smaller-source availability remains unverified. |
| Morocco | Public constituency results exist. Commune/station vote publication below each local electoral constituency remains unverified in accessible primary material. | Two left-sidebar buttons select the nationwide regional-list (90 seats) or local-list (305 seats) map. Region and local-constituency clicks show leaf result cards without changing ballot tier. Shared local outlines retain their separate constituency results; no finer boundaries are invented. | [Official election portal](https://www.elections.ma/) |
| Algeria | Map removed 2026-12-10 at the owner's request; do not rebuild. | — | — |
| Antigua and Barbuda | Current smaller result publication remains unverified. ABEC's site timed out during direct inspection. | Constituency card. Recheck ABEC's constituency result sheets and polling-division maps before selecting points or polygons. | [ABEC](https://www.abec.gov.ag/) |
| Kazakhstan | The current 2026 Kurultai uses a nationwide party-list constituency. The inspected national/region material does not establish a complete smaller result feed. | The 20 current shapes are regional reporting units. A region card is appropriate until local returns are verified. Regional shapes have no individual MP seat allocation. | [Government 2026 election explanation](https://gov.kz/org/mfa-strasbourg/press/news/details/1282841?lang=en) |
| Latvia | CVK publishes constituency, municipality and polling-station results. | Existing five-constituency-to-42-municipality drill is appropriate. All five constituencies reconcile after the separately reported overseas bucket is included in Riga. | [CVK current results](https://www.cvk.lv/saeima-2026-rezultati) |
| Israel | CEC publishes locality and ballot-box results within one national Knesset constituency. | Current regional map is reporting geography. The app currently shades district aggregates. A region-to-locality reporting drill needs child geometry and result joins, with special/unmapped votes accounted for separately. | [CEC locality/ballot results](https://votes26.bechirot.gov.il/ballotresults?lang=en) |
| New Zealand | Electoral Commission confirms preliminary voting-place results. Source locations and special-vote handling require the current published contract. | Current electorate click creates only the left card. Backend exists, frontend is disconnected, and both tested XML sub-place URLs returned 404. Implement verified point navigation for general and Maori electorates after source repair. | [Official preliminary-results release](https://elections.nz/media-and-news/2026/2026-general-election-preliminary-results) |
| Bulgaria National Assembly | CIK publishes polling-section protocols and open data. | Existing MMC-to-municipality/Sofia-district drill is appropriate. All 31 parent party totals reconcile to the 288 loaded mapped units. Preserve abroad separately. | [CIK assembly results and open-data navigation](https://results.cik.bg/pe202604/rezultati/index.html) |
| Serbia National Assembly | RIK supports municipality and polling-station selections and downloadable results. | Whole-country list election with an existing municipality map. A municipality-to-station view is a reporting drill, requiring station geography or points. | [RIK result selectors and exports](https://www.rik.parlament.gov.rs/542645/sr/rezultati) |

## Other national and devolved interfaces, 12 views

| Interface | Publication finding | Prescribed behavior and remaining work | Sources |
| --- | --- | --- | --- |
| UK Westminster by-elections | The ordinary declaration is constituency-wide. Ballots from boxes are mixed during the count. No universal official below-seat candidate-vote dataset was established. | Constituency result card with the current national map retained. A separately verified local release could qualify for an election-specific exception. | [House of Commons count explanation](https://commonslibrary.parliament.uk/research-briefings/cbp-11099/) |
| Scottish Parliament | Official results cover constituencies and regions. Regional-ballot totals are reported through constituency returning officers. Standard constituency counts mix ballot boxes. | A selected single-member constituency opens its card. A selected list region can open its constituent constituencies if the program connects the regional-ballot breakdown and region membership. Keep constituency candidate votes and regional party votes distinct. | [Official 2026 results](https://www.parliament.scot/msps/elections/2026-election-results), [returning-officer guidance](https://www.electoralcommission.org.uk/full-guidance/guidance-returning-officers-administering-a-scottish-parliament-election) |
| Senedd | The 2026 election has new constituencies and a new voting system. No complete official smaller candidate/list-vote dataset was established here. | Selected constituency opens a result card. Source a specific local breakdown before adding children. Old assembly constituencies or wards require verified election-specific correspondence. | [Electoral Commission 2026 statement](https://www.electoralcommission.org.uk/media-centre/post-count-statement-2026-senedd-election) |
| Spain Congress | Interior publishes municipality results and electoral reporting methodology. | Province/constituency-to-municipality navigation has geometry already. Connect current congressional results and the matching identifiers. Preserve CERA/overseas returns separately. | [Interior downloads](https://infoelectoral.interior.gob.es/es/elecciones-celebradas/area-de-descargas/index.html), [provisional/final reporting explanation](https://infoelectoral.interior.gob.es/es/proceso-electoral/preguntas-frecuentes/resultados-electorales/) |
| Spain Senate | The Senate has its own constituencies and candidate vote basis. Municipal publication must be checked for that ballot and constituency. | Reuse the reporting framework with Senate-specific units and results. Canary/Balearic island constituencies need their own parent mapping. Congress's province membership alone is insufficient. | [Interior election-data methodology](https://infoelectoral.interior.gob.es/export/sites/default/pdf/metodologia/Metodologia.pdf) |
| El Salvador Assembly | TSE explicitly lists departmental, municipal, voting-center and JRV legislative results. | Implement department-to-municipality results using the legislative ballot. Associate the applicable district and overseas return groups with their source-defined parent. | [TSE published legislative breakdowns](https://transparencia.tse.gob.sv/laip_tse/index.php/component/content/article/2-uncategorised/57-resultados-de-los-escrutinios) |
| Italy | Interior's archive and Eligendo provide municipal results, with overseas results by consular area. | Add municipality or municipality-part returns to the appropriate constituency and chamber. Preserve coalition/candidate/list vote bases. Keep a constituency card until the join is ready. | [Interior archive description](https://dait.interno.gov.it/elezioni), [Eligendo](https://dait.interno.gov.it/elezioni/app) |
| Poland | PKW provides constituency, municipality and polling-precinct reporting, with protocol scans. | Add gmina/precinct results inside each Sejm constituency. Preserve overseas and special precinct membership and list/candidate relationships. | [PKW official result portal](https://sejmsenat2023.pkw.gov.pl/sejmsenat2023/) |
| Estonia | Official real-time open data has been published since the 2023 Riigikogu election. Voting-district committees publish their counts. Electronic and abroad votes need distinct handling. | Implement constituency-to-source reporting units after inspecting the applicable schema and geography. A station is eligible for polygons only if it has a valid area correspondence. | [Real-time open-data announcement](https://www.valimised.ee/en/node/2219), [counting process](https://www.valimised.ee/en/estonian-elections-nutshell/ascertaining-results/ascertaining-voting-results-and-election-results) |
| Slovakia | Statistical Office publishes town and precinct returns. Parliamentary seats are allocated nationally. | Current regions are reporting navigation. Add municipalities/precincts as reporting children, with overseas postal votes retained separately. | [Official downloadable geographic results](https://volby.statistics.sk/tree-en.html) |
| Andorra | The page reached at the general election domain currently shows communal results. A correct parliamentary sub-parish publication was unverified. | Parish result card for the territorial ballot. Resolve the correct general-election archive and national/territorial ballot definitions before adding a smaller tier. | [Inspected official results page](https://www.eleccions.ad/resultats) |
| Switzerland | Federal statistics publishes National Council party strength by municipality, including special extraterritorial units and combined counting groups. | The program already has municipality polygons in 26 canton files. Connect an election-specific municipal result source before current-result shading. Keep combined urns and overseas units grouped as published. | [Federal live/historical election portal](https://elections.admin.ch/de/ch/), [official municipality table notes](https://www.pxweb.bfs.admin.ch/pxweb/de/px-x-1702020000_105/px-x-1702020000_105/px-x-1702020000_105.px/) |

## State, provincial and territorial interfaces, 14 views

| Interface | Smaller publication and timing | Current gap and prescribed behavior | Sources |
| --- | --- | --- | --- |
| Victoria Legislative Assembly | VEC's 2022 spreadsheets include own-district election-day and early voting-center results. Current election release timing/schema still needs verification. | Current district click shows a left card. Add verified center points and preserve early/postal/declaration groups. Center locations alone do not define residential vote areas. | [VEC detailed results description](https://vec.vic.gov.au/results/state-election-results/2022-state-election-results) |
| South Australia House of Assembly | ECSA's 2026 briefing describes booth and early-voting-center counts transmitted to its website and media feed. | Add district-to-booth points with first-preference/2CP stages kept distinct. Existing app data is district-level. | [ECSA 2026 counting briefing](https://www.ecsa.sa.gov.au/images/Compliance%20branch/Briefings/ECSA_Candidate_Briefings_Jan_2026_published.pdf) |
| British Columbia Legislative Assembly | Confirmed 2024 voting-place results. Residential voting-area results were discontinued for that model. Verify the applicable 2026 release. | Riding-to-place points after current-source validation. Account for absentee/mail results as published. | [Elections BC explanation](https://elections.bc.ca/news/2024-provincial-election-sov-available/) |
| Quebec National Assembly | Official 2026 archives include a polling-station CSV. Election-day stations can correspond to geographic subdivisions, while combined/advance boxes need special treatment. | Riding-to-polling-subdivision map for verified election-day areas, plus separately reported combined/advance returns. Existing app stores riding totals. | [2026 archive](https://www.dgeq.org/en/archives.html), [reporting-unit definitions](https://www.electionsquebec.qc.ca/en/understand/understanding-voting/provincial-election-results-by-polling-station/) |
| Baden-Wuerttemberg Landtag | State statistics provides constituency, municipality and precinct downloads. | Add matching municipal portions/precincts within each seat. Current renderer lists candidates in the left card. Preserve first/second vote fields. | [State result downloads](https://www.statistik-bw.de/staat-und-gesellschaft/wahlen/landtagswahl/) |
| Sachsen-Anhalt Landtag | Current official portal and election-specific split-municipality definitions exist. The precise smaller 2026 export still needs schema validation. | Verify that export, then connect municipalities/precincts using constituency portions for divided cities. | [2026 state election source](https://statistik.sachsen-anhalt.de/themen/gebiet-und-wahlen/wahlen/landtagswahl-2026) |
| Rheinland-Pfalz Landtag | Official 2026 results include municipal levels and downloadable precinct CSV/XLSX files. | Add constituency-to-municipality/precinct drill using the source's parent keys. Keep postal grouping explicit. | [2026 state results and downloads](https://www.wahlen.rlp.de/landtagswahl/ergebnisse) |
| Mecklenburg-Vorpommern Landtag | Official 2026 municipality and precinct CSV files are published. | Add matching child polygons and explicit postal groups. Keep first/second votes separate. | [2026 state result files](https://www.laiv-mv.de/Wahlen/Landtagswahlen/2026/Ergebnisse/) |
| Berlin Abgeordnetenhaus | Official 2026 polling-area geometry and constituency mappings exist. Validate the exact current precinct-result export before ingestion. | Connect precinct results to current area codes and constituency membership. Treat postal counting groups separately. | [2026 polling-area GIS](https://daten.berlin.de/datensaetze/geometrien-der-wahlbezirke-fur-die-wahl-zum-20-abgeordnetenhaus-von-berlin-und-bvv-2026), [constituency definitions](https://www.berlin.de/wahlen/wahlen/berliner-wahlen-2026/wahlgebietseinteilung/artikel.1600253.php) |
| Germany 2027: Schleswig-Holstein, North Rhine-Westphalia, Saarland, Bremen, Lower Saxony (added 2026-12-08) | No count yet. Smaller publication for 2027 is unverified. | Same map as the 2026 German states; a constituency click shows its left card only. SH (35) and NRW (128) use their official constituency files, Saarland its 3 districts, Bremen its 2 areas. Lower Saxony's new 90 constituencies have no published boundary file, so they are assembled from the units the election law names (replace with the state's files when published). Saarland has its official results file connected (district level); the other four have no live-results source. | [Election dates](https://www.bundeswahlleiterin.de/service/wahltermine.html), [NRW 2027 constituencies](https://www.im.nrw/wahlkreiskarten-zur-landtagswahl-2027), [Lower Saxony election law](https://www.landtag-niedersachsen.de/parlamentsdokumente/gesetzesmaterialien/19_wp/Matband_19-08645.pdf) |
| New South Wales Legislative Assembly 2027 (added 2026-12-08) | No count yet. Smaller publication for 2027 is unverified. | 93 districts from the state government's boundary service; a district click shows its left card only. No candidates (nominations not open) and no live-results source connected. | [NSW administrative boundaries](https://portal.spatial.nsw.gov.au/) |
| Manitoba Legislative Assembly | Official 2023 results provide detailed voting-area spreadsheets. The authority distinguishes election-night summary reporting from later official area results. | The 2027 shell currently has member divisions only. Connect its actual-year area definitions and source. Historical publication establishes a feasible later drill. | [Official area downloads](https://www.electionsmanitoba.ca/En/Results/Elections/2023), [reporting-stage explanation](https://www.electionsmanitoba.ca/downloads/EMB_Preliminary_Report_2023_General_Election_FNL2.pdf) |
| Alberta Legislative Assembly | Official reporting resources provide poll-by-poll results and subdivision maps. | The 2027 shell currently has divisions only. Add applicable-year polling subdivisions and keep advance/special totals explicit. | [Elections Alberta results](https://www.elections.ab.ca/elections/election-results/), [official election-night reporting description](https://www.elections.ab.ca/wp-content/uploads/Elections_Alberta_Your_One_Stop_Shop.pdf) |
| Prince Edward Island Legislative Assembly | Elections PEI confirms that its 2023 unofficial results were reported poll by poll, with advance votes. | The 2027 shell needs current polling-division geometry and results. Use polygons if verified, otherwise located poll points. | [Official 2023 reporting notice](https://www.electionspei.ca/sites/www.electionspei.ca/files/April%203%2C%202023%20Provincial%20General%20Election.pdf) |
| Northwest Territories Legislative Assembly | The 2023 official report contains results by polling division and distinguishes acclaimed seats. The future boundary roster needs checking. | Add current district-to-polling-division results where available. Acclaimed seats open their status card. Retain nonpartisan candidate identity. | [Official 2023 results report](https://www.electionsnwt.ca/sites/electionsnwt/files/2023_nwt_general_election_results_report_en.pdf) |
| Northern Ireland Assembly | EONI publishes constituency STV result sheets by count. A public current below-constituency candidate-vote release was unverified. | Constituency card with count-stage data. Constituency boundary changes and the 2027 election roster must be validated independently. | [Official Assembly result sheets](https://www.eoni.org.uk/results-data/ni-assembly-election-2022-results/) |

## Other manifest-based national interfaces, 9 views

| Interface | Research finding | Prescribed behavior and missing integration | Sources |
| --- | --- | --- | --- |
| Mexico Chamber of Deputies | INE publishes district/casilla results and geographic search by district, municipality and section. | Current shell maps 32 states and explicitly lacks the 300 single-member district boundaries. Build state-to-district selection first, then verified section/casilla reporting inside each district. Keep MR and PR vote interpretation distinct. | [INE official statistical system](https://sicee.ine.mx/), [district computation definition](https://www.ine.mx/voto-y-elecciones/computos-distritales/) |
| UAE Federal National Council | Official 2023 report provides emirate/electoral-college results and voter participation. A public smaller candidate-vote dataset was unverified. Voting-center listings establish locations alone. | Emirate result card. Keep elected and appointed membership categories distinct. Add center-level navigation only after an actual result source is verified. | [Official NEC report](https://www.mfnca.gov.ae/app_themes/fg21016/publications/NEC%202023-en.pdf) |
| Greece Parliament | Official parliamentary material points to election results by polling station. Ministry documents describe station-level result transmission. | Current shell has 13 administrative regions and explicitly lacks real parliamentary constituency geometry. Build the actual constituencies, then municipalities/stations with source parent keys and special-voter handling. | [Official parliamentary response on detailed results](https://www.hellenicparliament.gr/UserFiles/67715b2c-ec81-4f0c-ad6a-476a34d732bd/12992079.pdf), [Interior reporting specification](https://www.ypes.gr/wp-content/uploads/2023/06/fekB-3833-apof51958-20230613.pdf) |
| Montenegro Parliament | DIK publishes results by polling station. The shell correctly records nationwide seat allocation. | Municipal reporting map followed by verified station points/areas. Municipalities retain a reporting role. | [DIK station results](https://dik.co.me/images/DIK-media/izbori/parlamentarni/2023/Konacni-rezultati-po-birackim-mjestima.pdf) |
| Fiji Parliament | FEO's official report documents polling-venue reporting and a location map. Parliament is elected through a national list. | Replace the current divisions-only reporting limit with verified venue navigation when its adapter and coordinates are ready. Keep postal/pre-poll groups as published. | [FEO official 2022 report](https://www.feo.org.fj/wp-content/uploads/2025/06/2022-General-Election-SoE-Report.pdf) |
| Papua New Guinea Parliament | Official public results site exposes provinces/open electorates and preference-count progress. A complete ward/booth candidate-result feed was unverified. | Current shell lacks open-electorate boundaries. Implement the actual open/regional seat hierarchy first. A counting round or transmitted batch needs its published geographic identity before it can be mapped. | [PNGEC public results system](https://results.pngec.picl.co.uk/maps/) |
| Angola National Assembly | CNE published national, provincial and consulate results for 2022. A complete usable municipal/station list-result dataset was unverified. | Rebuilt December 7, 2026 as its own map (`angola.js`): the 21 current provinces (5 seats each) are the seat constituencies, a province click opens a leaf result card, the 130 national seats and the vote abroad ride on the map. The six provinces drawn from larger 2022 ones show that former province's result without a comparison. A municipal drill needs published municipal returns and matching boundaries. | [CNE results portal](https://resultados2022eleicoesgerais.cne.ao/), [official published national result](https://c2a.portais.gov.ao/uploads/Proclamacao_do_PR_e_VPR_317805386f.pdf) |
| Nigeria Senate and House of Representatives | INEC declares each seat from its collation centre and publishes polling-unit result sheets as images only. No usable ward or polling-unit data was found (December 31, 2026). | Built December 31, 2026 (`nigeria.js`): 109 senatorial districts and 360 constituencies on 355 shapes (five split local government areas carry two seats each). A seat click opens a leaf result card and the party summary stays on the right. Figures are entered by hand in `ingestion/nigeria_declarations.json`. A ward drill needs published ward returns and ward boundaries. | [INEC result viewing portal](https://www.inecelectionresults.ng/) |
| Lesotho National Assembly | IEC describes station-to-constituency tabulation. The EU observer mission found station-disaggregated results were not published on the IEC website in 2022. Future publication remains unverified. | Current shell has ten administrative districts and lacks actual constituency polygons. Build the constituency tier, then show constituency cards. Enable station navigation for a future verified public release. Preserve national compensation seats separately. | [IEC tabulation description](https://iec.org.ls/storage/2025/06/Fact-Sheet-2022.pdf), [EU election observation report](https://www.eisa.org/storage/2023/05/eom-report-2022-final-report-lesotho-eu-eisa.pdf?x32686=) |
| Finland Eduskunta | Statistics Finland explicitly covers electoral district, municipality and voting-area results. | Current shell has electoral districts. Add municipality/voting-area results using the applicable election's geometry. Account for combined reporting groups and the separately represented Aland district. | [Official dataset coverage](https://stat.fi/fi/dokumentaatio/tilastojen-dokumentaatio/evaa), [candidate/area tables](https://pxdata.stat.fi/PxWeb/pxweb/fi/StatFin/StatFin__evaa/) |

## Local data validation

### Implementation entry points

Line numbers refer to the code inspected during this audit and may move as other work proceeds.

| Concern | Code location |
| --- | --- |
| Shared manifest-based legislative click behavior | `app/static/js/map_app.js:8760`, `renderLegislativeUnits` |
| Switzerland municipality detail | `app/static/js/map_app.js:9685`, `renderSwitzerlandConstituencyDetail` |
| Hungary constituency-to-municipality filter | `app/static/js/map_app.js:13528` |
| Russia internal-boundary detail | `app/static/js/map_app.js:23851`, `renderRussiaDistrictDetail` |
| New Zealand electorate click and left result card | `app/static/js/map_app.js:28777` and `app/static/js/map_app.js:29179` |
| Existing New Zealand voting-place API | `app/api/routes_nz_places.py:23` |
| New Zealand configured voting-place metadata request | `app/services/nz_voting_places.py:95` |
| Sweden geographic-only precinct filter | `app/services/sweden_client.py:336`, especially line 351 |

The read-only inventory is saved in `output/audits/parliamentary_subdivisions_2026-11-13/local_data_inventory.json`. Its joins establish identifier coverage in the loaded files. They do not certify that every source total is geographically represented.

| Dataset | Child polygons | Child result records | Geometry/result ID gaps | Parent reconciliation |
| --- | ---: | ---: | --- | --- |
| Hungary municipalities | 3,177 | 3,177 | None | 83/106 parents match candidate totals. Twenty-three need split-municipality/parent coverage work. |
| Denmark nomination districts | 92 | 92 | None | 10/10 storkreds match by party letter. |
| Sweden geographic precincts | 6,312 | 6,312 | None | Geographic rows alone fall short of 29/29 parent totals. Source-defined nongeographic collection districts explain the omitted category. Exact residual/bucket reconciliation remains to be implemented. |
| Latvia municipalities | 42 | 42 | None | 4/5 match geographic rows alone. All 5/5 match when the explicit overseas bucket is included in Riga. |
| Bulgaria local units | 288 | 288 | None | 31/31 match party totals. |
| Greenland municipalities, within Denmark's Folketing view | 5 | 5 | None | Identifier joins checked. A separate candidate/party reconciliation was outside this arithmetic probe. |

`rollup_checks.json` records the complete candidate/party differences. The Swedish residual is expected to contain nongeographic returns because `precinct_results` filters them out deliberately. The existing parent totals include those returns. The required fix is explicit representation and reconciliation of that category.

Other confirmed geometry-only resources are 52 Spanish municipality files, 26 Swiss canton municipality files and 213 Russian internal-district files. Their existence alone does not establish child-result coverage.

## Source and geographic rules for implementation

1. Store the election identifier, year, chamber, round, ballot type, constituency identifier and parent mapping on every local result. Municipality codes can repeat or move between constituencies across years.
2. Classify each map layer as seat constituency, administrative navigation, reporting polygon, polling location, or nongeographic return group. Only the seat constituency owns the relevant member/seat allocation.
3. Require a source-defined parent relationship. Use official identifiers first. For split municipalities use constituency-specific portions or source-defined precincts. Spatial clipping is a rendering operation, and cannot allocate aggregate votes.
4. Keep source-defined combined areas together. A combined box, shared urn or advance-vote group needs its own identity. Respect suppressed local results and identify their coverage.
5. Store both candidate and party ballots where they exist. New Zealand electorate and party votes, German first and second votes, and Japanese constituency and PR ballots require distinct totals and hover contents.
6. Maintain a complete expected child roster separately from the current reporting rows. Missing rows retain a pending/unknown state. Preserve legitimate reported zero votes as zero.
7. Reconcile each candidate or list using `parent total = mapped children + published nongeographic groups + explicit unresolved residual`. Compare the same source generation and vote basis. Preserve the official parent figure while diagnosing mismatches.
8. Keep publication timing explicit. Historical final precinct data demonstrates feasibility. It does not establish election-night availability for another year. Stage changes from preliminary to final preserve the source's status and corrections.
9. In the left sidebar show the selected constituency summary on entry and replace it with a selected child's result card. Keep the election-wide party summary on the right. Existing chamber, ballot and shading controls retain their positions.
10. Leaf selections preserve map extent. Child-map entry fits the parent once. Child selections preserve that fit. Back restores the saved parent map transform and selection. Apply the same behavior to tree-map clicks.
11. Use observed vote totals for optional child tree-map areas. Where weights are unavailable, retain the geographic view or provide a clearly defined alternative based on existing program data. Nongeographic return groups can be tiles with their own identity.
12. Propagate the same election/constituency/child identifiers and viewport transition through broadcasting. Guard asynchronous loads so a response for a previous country, constituency, ballot or year cannot repaint the current map.

## Implementation stages

### Stage 1. Capability definitions and consistent leaf behavior

Add a reviewed capability record keyed by election and electoral tier, with parent-level overrides for differences within one country. Record publication status, timing, child kind, boundary version, expected child roster, source, result adapter, coverage and validation state. A runtime selector chooses a child polygon map, a child point map, or the existing left result card.

Start with UK Westminster, Senedd and NI Assembly as result-card defaults. Route currently empty single-outline drills through the same selector. Add the Scottish regional-ballot exception using verified region/constituency membership. Upcoming elections with verified child geography can display the pending child map.

Acceptance requires a single click to open the correct result card without changing map extent for a leaf seat. Repeat selections and back navigation work from both geographic and tree maps. Country, year, chamber and constituency transitions retain the correct right summary.

### Stage 2. Repair coverage in existing subdivision maps

Use Denmark and Bulgaria as the first polygon examples because their loaded parent/child party totals reconcile. Preserve Latvia's overseas bucket and verify Hungary's constituency portions. Export Sweden's collection-district result groups alongside the existing geographic rows and expose their accounting.

Acceptance requires unique child identifiers, valid parents, no cross-constituency duplicated votes, and exact reconciliation for final snapshots or an explicitly recorded source residual for partial snapshots. A municipality spanning seats has a source-backed result for each displayed portion.

### Stage 3. Connect New Zealand voting-place navigation

Discover the current public per-place release from the official results site or an authority-documented feed. Resolve the two configured 404 endpoints and validate source year, electorate and ballot identifiers. Keep the existing parser/API where their contracts match. Fetch an electorate's places on demand, reuse the cache, and display points only for verified locations. Mobile/special/overseas records retain named nongeographic groups. Coordinates describe the voting place, including any place outside the electorate where its votes were accepted.

Acceptance requires at least one general electorate and one Maori electorate to open actual local results, hover/click cards to show both correct vote bases, and unresolved locations to remain accounted for. Recorded-source tests cover missing coordinates, partial files, retries and source corrections. A real-source check is required in addition to the current synthetic tests.

### Stage 4. Add the strongest remaining sources

Integrate Spain's municipality returns, Swiss municipal returns, Quebec's election-day polling subdivisions, the five German Landtag adapters, Finland, and the Canadian provincial sources with verified applicable-year geography. Add Victorian/South Australian booth points and British Columbia's correct voting-place representation. Then extend Japan, Poland, Estonia and El Salvador with their ballot-specific geographic joins.

Acceptance requires one verified small and one divided/urban constituency per adapter, complete source accounting, matching table/hover vote counts, and a captured current-source or applicable historical fixture. Historical fixtures keep their own election identity.

### Stage 5. Complete missing constituency tiers and unresolved research

Mexico, Greece, PNG and Lesotho need actual member-constituency geometry before their local reporting tiers can follow the requested rule. Vietnam needs the electoral-unit layer beneath its province navigation. Revisit Thailand, Nepal, Malta, Antigua, Algeria, Morocco, Andorra and UAE for public smaller result releases. Keep a dated evidence record for both successful and unsuccessful source checks.

The combined shells for Libya, Kenya, Argentina, Guatemala and Palestine currently expose presidential offices only. Add their parliamentary election definitions before applying this capability framework. Existing national-list reporting maps retain their correct seat-allocation scope.

## Verification completed and limits

- Inspected current click/render/load paths for every one of the 55 interfaces and alternative tiers, using the earlier inventory as the enumeration baseline.
- Matched geometry/result identifiers for six existing child datasets and performed candidate/party roll-ups for Hungary, Denmark, Sweden, Latvia and Bulgaria.
- Directly requested New Zealand's configured voting-place metadata and electorate-directory endpoints. Both returned 404. Results are saved in `nz_source_probe.json`.
- Ran the existing deeper-navigation regressions and NZ voting-place parser/API tests. **18 passed**, with 55 overview tests deselected, in 69.81 seconds. One existing Starlette/httpx deprecation warning was reported. The log is `navigation_checks.log` in the evidence directory.
- Passing navigation/parser checks demonstrate current tested behavior. New source adapters, new child-map interactions and the proposed uniform click router require their own implementation verification.
- Primary-source pages, source documents and local code/data were inspected. Some published portals expose only part of their data to automated reading. No inference of nonexistent data is made from a failed request, a blocked portal, a historical example, or an unverified source field.

The approved navigation behavior is implemented as described above. New source adapters and the remaining data-coverage repairs remain staged in this report. The audit's evidence files contain measured joins, source responses and test results.
