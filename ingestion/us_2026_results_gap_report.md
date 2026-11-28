# 2026 general election results -- source registry gap report

Generated 2026-10-27T14:46:02+00:00 from `ingestion/us_2026_results_sources.json` (schema 1). 51 jurisdictions.
Readiness reflects PROVEN facts only. DISCOVERY means no Nov 3 general feed has been verified; a reachable homepage is not a results feed. GENERAL_ENDPOINT_VERIFIED means the official site's own listing/detail shows a production general election dated 2026-11-03, still empty (no votes) -- not that contests or local detail are mapped.

| State | Units | Map units | Existing adapters (any election) | DB general contests | Discovery probe | Readiness |
|---|---|---|---|---|---|---|
| AL | county_equivalent | 67 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 4, GOVERNOR 1, HOUSE 7, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_LOWER 50, STATE_LEG_UPPER 35 | HTTP 200 | DISCOVERY |
| AK | alaska_election_district | 30 | Alaska | BALLOT_MEASURE 2, GOVERNOR 1, HOUSE 1, SENATE 1, STATE_HOUSE 40 | failed: ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1010) | DISCOVERY |
| AZ | county_equivalent | 15 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 10, GOVERNOR 1, HOUSE 9, SECRETARY_OF_STATE 1 | HTTP 403 | DISCOVERY |
| AR | county_equivalent | 75 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 4, GOVERNOR 1, HOUSE 4, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_UPPER 16 | HTTP 200 | DISCOVERY |
| CA | county_equivalent | 58 | California | ATTORNEY_GENERAL 1, BALLOT_MEASURE 14, GOVERNOR 1, HOUSE 52, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, STATE_LEG_LOWER 80, STATE_LEG_UPPER 20 | HTTP 200 | DISCOVERY |
| CO | county_equivalent | 64 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 7, GOVERNOR 1, HOUSE 8, SECRETARY_OF_STATE 1, SENATE 1 | HTTP 403 | DISCOVERY |
| CT | new_england_town_city | 169 | Connecticut | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 5, STATE_LEG_LOWER 151, STATE_LEG_UPPER 36 | HTTP 200 | DISCOVERY |
| DE | county_equivalent | 3 | Delaware | HOUSE 1, SENATE 1 | HTTP 200 | DISCOVERY |
| DC | dc_ward_precinct | 8 | - | GOVERNOR 1, HOUSE 1 | HTTP 200 | DISCOVERY |
| FL | county_equivalent | 67 | Florida | ATTORNEY_GENERAL 1, BALLOT_MEASURE 3, GOVERNOR 1, HOUSE 28, SENATE 1, STATE_LEG_UPPER 20 | HTTP 200 (redirected host) | DISCOVERY |
| GA | county_equivalent | 159 | Georgia | ATTORNEY_GENERAL 1, BALLOT_MEASURE 3, GOVERNOR 1, HOUSE 14, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_LOWER 5, STATE_LEG_UPPER 1 | HTTP 403 | GENERAL_ENDPOINT_VERIFIED |
| HI | county_equivalent | 5 | - | BALLOT_MEASURE 2, GOVERNOR 1, HOUSE 2 | HTTP 200 | DISCOVERY |
| ID | county_equivalent | 44 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 4, GOVERNOR 1, HOUSE 2, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, SENATE 1 | HTTP 200 (redirected host) | DISCOVERY |
| IL | county_equivalent | 102 | - | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 17, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_UPPER 9 | HTTP 200 | DISCOVERY |
| IN | county_equivalent | 92 | - | BALLOT_MEASURE 2, HOUSE 9, STATE_LEG_LOWER 6, STATE_LEG_UPPER 23 | HTTP 200 | DISCOVERY |
| IA | county_equivalent | 99 | - + vendor config | ATTORNEY_GENERAL 1, BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 4, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_UPPER 25 | HTTP 403 | DISCOVERY |
| KS | county_equivalent | 105 | Kansas | ATTORNEY_GENERAL 1, BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 4, SECRETARY_OF_STATE 1, SENATE 1 | HTTP 200 | DISCOVERY |
| KY | county_equivalent | 120 | - | BALLOT_MEASURE 1, HOUSE 6, SENATE 1, STATE_LEG_LOWER 100, STATE_LEG_UPPER 19 | failed: RemoteProtocolError: Server disconnected without sending a response. | DISCOVERY |
| LA | county_equivalent | 64 | - | BALLOT_MEASURE 10, HOUSE 6, SENATE 1 | HTTP 404 | DISCOVERY |
| ME | new_england_town_city | 529 | - | GOVERNOR 1, HOUSE 2, SENATE 1 | HTTP 403 | DISCOVERY |
| MD | county_equivalent | 24 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 3, GOVERNOR 1, HOUSE 8, STATE_LEG_LOWER 71, STATE_LEG_UPPER 47 | HTTP 200 | DISCOVERY |
| MA | new_england_town_city | 351 | Massachusetts | ATTORNEY_GENERAL 1, BALLOT_MEASURE 9, GOVERNOR 1, HOUSE 9, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, SENATE 1 | HTTP 200 | DISCOVERY |
| MI | county_equivalent | 83 | MichiganCounty + vendor config | BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 13, SENATE 1, STATE_LEG_LOWER 94, STATE_LEG_UPPER 38 | HTTP 200 | DISCOVERY |
| MN | county_equivalent | 87 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 8, SECRETARY_OF_STATE 1, SENATE 1 | failed: ConnectError: [WinError 10054] An existing connection was forcibly closed by the remote host | DISCOVERY |
| MS | county_equivalent | 82 | - | HOUSE 4, SENATE 1 | failed: ConnectError: [Errno 11004] getaddrinfo failed | DISCOVERY |
| MO | county_equivalent | 115 | - | BALLOT_MEASURE 5, HOUSE 8 | failed: ConnectError: [Errno 11004] getaddrinfo failed | DISCOVERY |
| MT | county_equivalent | 56 | - | HOUSE 2, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NE | county_equivalent | 93 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 3, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_UPPER 24 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NV | county_equivalent | 17 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 2, GOVERNOR 1, HOUSE 4, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NH | new_england_town_city | 259 | NewHampshire | BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 2, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NJ | county_equivalent | 21 | - | HOUSE 12, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NM | county_equivalent | 33 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 7, GOVERNOR 1, HOUSE 3, SECRETARY_OF_STATE 1, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NY | county_equivalent | 62 | - | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 26 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| NC | county_equivalent | 100 | - | BALLOT_MEASURE 3, HOUSE 14, SENATE 1, STATE_LEG_LOWER 120, STATE_LEG_UPPER 50 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| ND | county_equivalent | 53 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 2, HOUSE 1, SECRETARY_OF_STATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| OH | county_equivalent | 88 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 1, GOVERNOR 1, HOUSE 15, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_LOWER 57 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| OK | county_equivalent | 77 | Oklahoma | ATTORNEY_GENERAL 1, BALLOT_MEASURE 2, GOVERNOR 1, HOUSE 5, LIEUTENANT_GOVERNOR 1, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| OR | county_equivalent | 36 | - | GOVERNOR 1, HOUSE 6, SENATE 1, STATE_LEG_UPPER 15 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| PA | county_equivalent | 67 | - | GOVERNOR 1, HOUSE 17 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| RI | new_england_town_city | 39 | NbcRhodeIslandFallback, RhodeIsland, RhodeIslandV2 | ATTORNEY_GENERAL 1, BALLOT_MEASURE 5, GOVERNOR 1, HOUSE 2, LIEUTENANT_GOVERNOR 1, SENATE 1, STATE_LEG_LOWER 14, STATE_LEG_UPPER 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| SC | county_equivalent | 46 | NbcSouthCarolinaSenateSpecial + vendor config | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 7, SECRETARY_OF_STATE 1, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| SD | county_equivalent | 66 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 4, GOVERNOR 1, HOUSE 1, SECRETARY_OF_STATE 1, SENATE 1, STATE_LEG_LOWER 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| TN | county_equivalent | 95 | - | BALLOT_MEASURE 3, GOVERNOR 1, HOUSE 9, SENATE 1, STATE_LEG_LOWER 1, STATE_LEG_UPPER 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| TX | county_equivalent | 254 | - | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 38, LIEUTENANT_GOVERNOR 1, SENATE 1, STATE_LEG_LOWER 143, STATE_LEG_UPPER 15 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| UT | county_equivalent | 29 | - + vendor config | BALLOT_MEASURE 2, HOUSE 4, STATE_LEG_UPPER 15 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| VT | new_england_town_city | 256 | - | ATTORNEY_GENERAL 1, BALLOT_MEASURE 2, GOVERNOR 1, HOUSE 1, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| VA | county_equivalent | 133 | - + vendor config | BALLOT_MEASURE 3, HOUSE 11, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| WA | county_equivalent | 39 | - + vendor config | HOUSE 10, STATE_LEG_UPPER 24 | failed: ConnectError: [Errno 11001] getaddrinfo failed | GENERAL_ENDPOINT_VERIFIED |
| WV | county_equivalent | 55 | - | HOUSE 2, SENATE 1, STATE_LEG_LOWER 6, STATE_LEG_UPPER 17 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| WI | county_equivalent | 72 | - | ATTORNEY_GENERAL 1, GOVERNOR 1, HOUSE 8, LIEUTENANT_GOVERNOR 1, SECRETARY_OF_STATE 1, STATE_LEG_LOWER 99, STATE_LEG_UPPER 17 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |
| WY | county_equivalent | 23 | Wyoming | GOVERNOR 1, HOUSE 1, SECRETARY_OF_STATE 1, SENATE 1 | failed: ConnectError: [Errno 11001] getaddrinfo failed | DISCOVERY |

## Summary

- Jurisdictions with an existing adapter in code: 14 (declared coverage, not general-election proof).
- Jurisdictions with vendor (Clarity/Enhanced Voting) configuration: 6 (all earlier primaries/specials).
- Discovery URLs probed: 51; reachable (HTTP < 400): 15; blocked/failed: 36.
- Verified Nov 3 general endpoints (production): 7 (GA, NC, OH, RI, UT, VA, WA). Verified live with votes: 0.

## Per-state gaps

### AL -- Alabama
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### AK -- Alaska
- R7: ranked-choice general; Alaska election districts/precincts do not automatically equal boroughs/census areas -- aggregate only with official nesting, otherwise keep district totals.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Discovery URL request failed (ConnectError: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate (_ssl.c:1010)); official fallback research needed.

### AZ -- Arizona
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL answered HTTP 403 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### AR -- Arkansas
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://results.enr.clarityelections.com/AR/elections.json could not be read by an automated request (HTTPError: HTTP Error 403: Forbidden); not bypassed.
- Clarity election list https://results.enr.clarityelections.com/AR/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.

### CA -- California
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### CO -- Colorado
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-22.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-27.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-28.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-29.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-10-29.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-30.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-10-30.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-10-31.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-11-01.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-11-02.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-02.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 24 elections and 0 for 2026-11-03 on 2026-11-03.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-03.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-04.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-05.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-06.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-07.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-08.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-09.
- Clarity election list https://results.enr.clarityelections.com/CO/elections.json shows 25 elections and 1 for 2026-11-03 on 2026-11-10.
- Discovery URL answered HTTP 403 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### CT -- Connecticut
- Town-level map unit (COUSUB); distinguish same-name towns/cities.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.

### DE -- Delaware
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### DC -- District of Columbia
- R6: the results portal is JavaScript-rendered; inspect with a browser for the real data requests. The app uses 11001 for Ward 1, a string that also identifies D.C. as a county-equivalent -- never map a citywide total to Ward 1 by coincidence. Delegate is nonvoting; no U.S. Senate or governor race exists. Vote-center location is not voter ward.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- The database stores D.C.'s Mayor race (Lewis George, Gross, Hamilton, Khan) under the GOVERNOR office type; D.C. has no governor. Results must map to that Mayor race only, and the Delegate (stored as HOUSE) must not count toward the voting House majority.

### FL -- Florida
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### GA -- Georgia
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11004] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The general endpoint '11032026GeneralAndSpecialElection' is verified as a configured production feed (273 contests, 70,298,650 votes, reporting units 159/159 at 2026-11-10T08:14:38+00:00). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.
- Discovery URL answered HTTP 403 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### HI -- Hawaii
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### ID -- Idaho
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### IL -- Illinois
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### IN -- Indiana
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### IA -- Iowa
- Configured Clarity event (ingestion/clarity_elections.csv) is the June 2 2026 PRIMARY, not a verified Nov 3 general feed; contest IDs must be rediscovered.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 0 for 2026-11-03 on 2026-10-22.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 5 elections and 0 for 2026-11-03 on 2026-10-27.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 5 elections and 0 for 2026-11-03 on 2026-10-28.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 5 elections and 0 for 2026-11-03 on 2026-10-29.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 5 elections and 0 for 2026-11-03 on 2026-10-30.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-10-30.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-10-31.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-11-01.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-11-02.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-11-03.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 4 elections and 1 for 2026-11-03 on 2026-11-04.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-04.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-04.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-05.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-06.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-07.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-08.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-09.
- Clarity election list https://electionresults.iowa.gov/IA/elections.json shows 1 elections and 1 for 2026-11-03 on 2026-11-10.
- Discovery URL answered HTTP 403 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### KS -- Kansas
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### KY -- Kentucky
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://results.enr.clarityelections.com/KY/elections.json could not be read by an automated request (HTTPError: HTTP Error 403: Forbidden); not bypassed.
- Clarity election list https://results.enr.clarityelections.com/KY/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.
- Discovery URL request failed (RemoteProtocolError: Server disconnected without sending a response.); official fallback research needed.

### LA -- Louisiana
- Louisiana stage/ballot rules (closed party primaries for Congress, runoff stages) must be verified per contest; no guessed legal timetable.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL answered HTTP 404 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### ME -- Maine
- R7: ranked-choice rules differ by contest; verify the current ballot and official tabulation instructions per contest (rounds, exhausted ballots, final round).
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Discovery URL answered HTTP 403 to an automated request; use the official site in a browser to find the results location (recorded, not worked around).

### MD -- Maryland
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### MA -- Massachusetts
- Town-level map unit; existing provider covers specific town sites -- audit completeness against all towns.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.

### MI -- Michigan
- R5: the official directory points to county and city/township clerks; the existing MichiganCountyResultsProvider needs a county-by-county audit, not a statewide tick.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.

### MN -- Minnesota
- R3: electionresults.sos.mn.gov election 200 is the AUGUST primary; the November reporting page (ersElectionId=201) states TEST RESULTS and carries nonzero numbers -- test evidence only, never production configuration. Discover and verify the real general live environment separately.
- 2026-10-22: an automated request to electionresults.sos.mn.gov is answered with a Radware CAPTCHA page. Not bypassed (plan Section 3); the official download route has to be confirmed another way or the state's published bulk files fetched under an arrangement that the site permits.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [WinError 10054] An existing connection was forcibly closed by the remote host); official fallback research needed.

### MS -- Mississippi
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11004] getaddrinfo failed); official fallback research needed.

### MO -- Missouri
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11004] getaddrinfo failed); official fallback research needed.

### MT -- Montana
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NE -- Nebraska
- Nebraska's Legislature is a single nonpartisan chamber (stored as STATE_LEG_UPPER); include only that chamber.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NV -- Nevada
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NH -- New Hampshire
- Town-level map unit.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NJ -- New Jersey
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NM -- New Mexico
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NY -- New York
- Fusion/ballot-line candidates: combine lines only for the same candidate under verified rules; never add an already-combined total to its lines.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### NC -- North Carolina
- R4: NC SBE publishes county breakdowns/downloads, election-night updates about every 5-10 minutes; absentee/outstanding-ballot data is metadata, not vote totals.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- The NCSBE precinct file for 2026-11-03 is verified as the official EMPTY general structure (0 votes so far; file dated before election night, to be replaced under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Contest-to-app mapping, candidate ids, precinct->county aggregation and the update cadence (about every 5-10 minutes per R4) are NOT implemented.
- NCSBE precinct file could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (0 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (51719604 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (52767917 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (56765642 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (66754304 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (75526317 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (77192667 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (80310558 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (88406379 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (89400104 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (92910115 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94015636 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94028164 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94198802 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94198813 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94199084 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94203314 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94208751 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94208998 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94208805 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- NCSBE precinct file could not be read (BadZipFile: File is not a zip file).
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209461 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- The NCSBE precinct file for 2026-11-03 is verified as an official general structure (94209066 votes so far; refreshed under the same name). Election Day / Early Voting / Absentee by Mail / Provisional columns give voting-method subtotals per precinct. County totals must be aggregated from precincts (sum precincts of one county only; never add the file's totals to another feed). Runtime contest/candidate mappings and source-to-screen delivery require separate verification; see the implementation coverage ledger.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### ND -- North Dakota
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### OH -- Ohio
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- The Ohio results XML (IsTest=false) is verified as a production feed (162 contests, 88 counties, 116627372 votes); XML-to-app mappings require separate verification.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### OK -- Oklahoma
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### OR -- Oregon
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### PA -- Pennsylvania
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### RI -- Rhode Island
- Town-level map unit; two RI providers plus an NBC fallback exist -- verify which is authoritative for the general.
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11004] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The general endpoint '2026StatewideGeneralElection' is verified as a configured production feed (453 contests, 7,252,750 votes, reporting units 40/40 at 2026-11-10T08:14:39+00:00). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### SC -- South Carolina
- Configured Clarity event and the NBC Senate-special provider are primary/runoff/special support, not proof of November general coverage.
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-22.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-27.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-28.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-29.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-30.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-31.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-01.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-02.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-03.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-04.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-05.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-06.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-07.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-08.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-09.
- Clarity election list https://www.enr-scvotes.org/SC/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-10.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### SD -- South Dakota
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### TN -- Tennessee
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### TX -- Texas
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### UT -- Utah
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Enhanced Voting jurisdiction listing could not be read (RemoteDisconnected: Remote end closed connection without response).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The general endpoint 'General11032026' is verified as a configured production feed (135 contests, 15,727,348 votes, reporting units 1/1 at 2026-11-10T08:14:40+00:00). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### VT -- Vermont
- Town-level map unit; distinguish same-name towns and cities (do not strip City/Town suffixes).
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### VA -- Virginia
- Configured Enhanced Voting events are the August 2026 PRIMARIES, not a verified Nov 3 general feed.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The general endpoint '2026-November-General' is verified as a configured production feed (32 contests, 17,920,263 votes, reporting units 133/133 at 2026-11-10T08:14:41+00:00). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### WA -- Washington
- Configured Enhanced Voting event is the 2026-08-04 PRIMARY, not a verified Nov 3 general feed.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- Enhanced Voting jurisdiction listing could not be read (URLError: <urlopen error [Errno 11001] getaddrinfo failed>).
- The general endpoint '20261103' is verified as a configured production feed (173 contests, 36,895,545 votes, reporting units 37/39 at 2026-11-10T08:14:43+00:00). Endpoint availability alone does not certify runtime contest, candidate or locality mappings; inspect the general crosswalk and /api/ops/us-general.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### WV -- West Virginia
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-22.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json could not be read by an automated request (URLError: <urlopen error [Errno 11001] getaddrinfo failed>); not bypassed.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-27.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-28.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-29.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-30.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-10-31.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-01.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-02.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-03.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-04.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-05.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-06.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-07.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-08.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-09.
- Clarity election list https://results.enr.clarityelections.com/WV/elections.json shows 0 elections and 0 for 2026-11-03 on 2026-11-10.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### WI -- Wisconsin
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.

### WY -- Wyoming
- Existing support is a statewide election-night PDF: a starting point, not local coverage (county canvass certifies weeks later).
- No Nov 3 general-election endpoint, election id or contest/choice ids have been verified: every capability below is 'unknown' until proven.
- Audit city/township/precinct detail where official sources publish it; a 'C' row is not a claim that townships are absent. Prioritise MI/WI/PA municipal crosswalk research.
- Discovery URL request failed (ConnectError: [Errno 11001] getaddrinfo failed); official fallback research needed.
