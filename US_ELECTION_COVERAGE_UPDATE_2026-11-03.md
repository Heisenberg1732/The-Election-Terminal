# U.S. election coverage deployment — November 3, 2026

Existing UI styling is preserved. The changes below are deployed to the server on port 8000.

## Indiana and Kentucky

Indiana's November general-election calendar had progressive reporting disabled, delaying statewide collection until 7 p.m. Eastern. The CSV and production database now enable collection beginning at 6 p.m. Eastern. Kentucky already had the correct progressive setting.

Both state APIs returned HTTP 200 and the expected 6 p.m. statewide time. Later Central-region closings remain 7 p.m. Eastern. Indiana House District 1 was specifically verified at 7 p.m.; Districts 2 and 9 at 6 p.m. The live-results worker is running; its adaptive interval is 30 seconds, with cycle duration and upstream publication adding latency.

At 5:53 p.m. Eastern, all 20 distinct IN/KY backup endpoints responded successfully: 21 registered bindings for 20 contests. There were no counted batches yet. This verifies availability and parsing before closing, not actual election-night delivery.

Indiana's nine House seats, Secretary of State and both statewide questions have backup bindings. Kentucky's Senate seat, six House seats and statewide pardon question have backup bindings. Other Indiana statewide offices retain primary bindings; they do not all have secondary delivery.

Official Indiana reporting guidance: https://www.in.gov/counties/howard/elections/2026-general/

## Secondary coverage deployed

- Added bounded, cached adapters for public NBC results JSON, NPR state JSON and Fox published results-page data. No paid API key is required.
- All 471 loaded federal contests have primary and secondary bindings: 435 state House seats, D.C.'s delegate and 35 Senate contests, across all 50 states plus D.C.
- 695 contests have secondary bindings: 599 NBC, 57 NPR and 119 Fox bindings. Multiple bindings can cover the same contest.
- Filled Massachusetts and Wisconsin lieutenant-governor gaps using their real joint tickets and correct running-mate identities. The adapter copies actual ticket votes.
- Added 389 real source choices while retaining existing candidate identities and portraits. The one existing-party correction changes Alaska candidate Daniel J. Sullivan Jr. from REP to NP; he remains distinct from incumbent Dan Sullivan.
- Reconciled 31 reviewed duplicate measure records. Historical rows remain; old result URLs redirect to the source-bound contest.
- Statewide snapshot selection now keeps each current tally within one source cohort, including source recovery after a fallback. Newer source-progress observations can replace older percentage estimates.
- Test/preview feeds, wrong dates/states and incomplete choices are rejected. News editorial calls are not imported as official certification. All-zero feeds do not create counted batches.
- Local shading uses actual published local rows and native geography mappings. Statewide totals are not allocated into fabricated local counts.

NBC, NPR and Fox may share an underlying reporting organization such as AP. They provide alternate delivery routes; agreement is not independent statistical corroboration.

## Validation and limits

- Parser replay exercised all 775 bindings using archived pre-count payloads and positive in-memory fixtures, with no failures. Fixture votes were never written to production.
- 300 regression tests passed before deployment. A further focused deployment run passed 116 tests covering calendars, live updating, secondary parsing and general-result guards.
- Import replay was idempotent. All 23,648 existing candidate IDs, names and portraits were preserved; only the reviewed Alaska affiliation changed.
- Some minor statewide offices and several measures still have primary delivery only. Existing unbound legacy measure descriptions require reconciliation against qualified November questions; they are not guessed into unrelated numbered measures.
- Registered source coverage is not a guarantee of immediate counted delivery, complete local returns or independently certified ballot completeness.
- Existing legislative bindings remain intact. No legislative expansion was performed in this emergency task.
- Existing unrelated Morocco/Bulgaria refresh errors were observed and remain outside this U.S. change.

## Evidence and recovery

The audit folder is `output/audits/statewide_priority_2026-11-03/`.

- `production_coverage.csv`: complete race-by-race bindings and aliases.
- `indiana_kentucky_readiness.json`: runtime calendar and source coverage.
- `indiana_kentucky_http.json`: responses from the running server.
- `indiana_kentucky_live_sources.json`: fresh public-source checks.
- `final_parser_replay.json` and `deployment_tests.txt`: verification results.
- `candidate_integrity.json`: identity/portrait preservation check.
- `deployment_backup.txt`: database/config backup location.

After counting begins, avoid restoring the entire pre-election database: that would discard new vote snapshots. Use targeted repairs and individual code/config reversions instead.

## Priority-state matrix

| State | Federal contests with backups | Measures with a source | LG coverage |
|---|---:|---:|---|
| Texas | 39/39 | 0 | primary + backup |
| Iowa | 5/5 | 1 | No loaded 2026 LG contest |
| Ohio | 16/16 | 1 | No loaded 2026 LG contest |
| Alaska | 2/2 | 2 | No loaded 2026 LG contest |
| Maine | 3/3 | 0 | No loaded 2026 LG contest |
| New Hampshire | 3/3 | 2 | No loaded 2026 LG contest |
| North Carolina | 15/15 | 3 | No loaded 2026 LG contest |
| Minnesota | 9/9 | 1 | No loaded 2026 LG contest |
| Oregon | 7/7 | 0 | No loaded 2026 LG contest |
| Georgia | 15/15 | 3 | primary + backup |
| Indiana | 9/9 | 2 | No loaded 2026 LG contest |
| Kentucky | 7/7 | 1 | No loaded 2026 LG contest |

## Unresolved legacy measure records

33 records remain unbound. These may be duplicates, superseded proposals or non-November questions; this is a reconciliation list, not a count of actual missing ballot contests.

| State FIPS | Race ID | Existing label |
|---|---:|---|
| 01 | 1632 | Lieutenant Governor Vacancy Amendment (Amendment (number not yet assigned)) |
| 01 | 1634 | School District Consolidation Process Amendment (Amendment (number not yet assigned) (B)) |
| 04 | 1640 | Limit Local Tax Rate on Groceries (Proposition (number not yet assigned) (A)) |
| 04 | 1643 | Prohibit Schools From Using Public Resources to Support Labor Organizations (Proposition (number not yet assigned) (D)) |
| 04 | 1644 | Prohibit Use of Photo Traffic Enforcement Systems (Proposition (number not yet assigned) (E)) |
| 04 | 1645 | Require Schools to Restrict Private Spaces Based on Sex (Proposition (number not yet assigned) (F)) |
| 04 | 1647 | Prohibit State From Confiscating Military Family Scholarship Account Funds (Proposition (number not yet assigned) (H)) |
| 05 | 1649 | Authorize Legislature to Create Economic Development Programs (Issue (number not yet assigned)) |
| 08 | 1667 | Increase Penalties for Fentanyl Sale and Possession (Initiative 85) |
| 08 | 1668 | Require Law Enforcement Notification to Federal Homeland Security (Initiative 95) |
| 08 | 1669 | Require Life in Prison for Human Trafficking of a Minor (Initiative 108) |
| 08 | 1670 | Sex Requirement for School and College Sports (Initiative 109) |
| 08 | 1671 | Prohibit Certain Gender-Transition Surgeries for Minors (Initiative 110) |
| 08 | 1672 | Require Vehicle and Fuel Tax Revenue for Road Transportation (Initiative 175) |
| 08 | 1673 | TABOR Revenue Cap Increase for K-12 Education (SB 135) |
| 15 | 1681 | RISE Bonds for Counties and Municipalities (Constitutional Amendment (SB 3219)) |
| 20 | 1690 | Citizenship Voting Requirement (Constitutional Amendment (HCR 5004)) |
| 22 | 1701 | Gubernatorial Two-Term Lifetime Limit (Constitutional Amendment (HB225)) |
| 22 | 1702 | One-Time Transfer of Disabled Veteran Homestead Tax Exemption for Surviving Spouses (Constitutional Amendment (SB180)) |
| 22 | 1703 | Property Tax Rate Limits Based on Existing Voter-Approved Maximums (Constitutional Amendment (HB521)) |
| 22 | 1704 | Prohibit Post-Conviction Bail for Individuals Convicted of Assault Against Minors (Constitutional Amendment (HB51)) |
| 22 | 1705 | Tax Exemption for Rehabilitated Property (Constitutional Amendment (HB214)) |
| 22 | 1706 | Prohibit Property Expropriation by Foreign Adversaries (Constitutional Amendment (HB192)) |
| 22 | 1707 | Property Tax Exemption for Seniors (Constitutional Amendment (HB514)) |
| 22 | 1708 | Remove Payment Order Requirement for State Retirement System Unfunded Liability (Constitutional Amendment (HB27)) |
| 22 | 1709 | Use Public Funds for Drinking Water Utility Service Lines (Constitutional Amendment (SB228)) |
| 22 | 1710 | Raise Income Limit to $150,000 for Special Property Tax Assessment (Constitutional Amendment (HB300)) |
| 31 | 1727 | Legislative Term Limits Extension (LR19CA) |
| 35 | 1731 | Eliminate Governor's Pocket Veto (HJR 2) |
| 35 | 1732 | Board of Regents Nominating Committees (HJR 1) |
| 35 | 1733 | Legislative Salary Amendment (HJR 5) |
| 35 | 1734 | School Board Election Timing Amendment (SJR 1) |
| 38 | 1740 | Free School Meals Initiative (Measure 3) |
