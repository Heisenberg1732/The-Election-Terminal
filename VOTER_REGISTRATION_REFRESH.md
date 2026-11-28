# Voter registration refresh - October 29, 2026

Updated the registration map data, preserving the existing application code and UI. This is a completed snapshot refresh, not a plan and not a new recurring updater.

## Result

- Updated **1,830 county, town and ward records across 26 jurisdictions**, plus **all 40 Alaska House districts**. This covers 26 states plus D.C. in total.
- Updated both the running SQLite database and the matching ingestion CSVs. The running map APIs serve the refreshed numbers without a server restart.
- Added the 243 existing New Hampshire town snapshots from the database to the seed CSV so a future rebuild preserves them. Their September 18 date and the twelve separate 2020 zero-population placeholders were retained. This does not claim a newly verified New Hampshire release.
- Maine and New York still link the same report dates already present in the application. Nevada, New Hampshire and Ohio could not be verified against a newer complete official local party snapshot; their last known figures remain. **The entire country cannot be certified current.**

## Imported official reports

Dates below identify report snapshots or documented report periods; exceptions to exact timestamp precision are explained below. Counts are not estimates, polling figures, votes cast, or extrapolations.

| Jurisdiction | Local units | Previous report date | New date / period | Official source |
| --- | ---: | --- | --- | --- |
| Arizona | 15 | 2026-07-21 | 2026-10-05 | [Report](https://apps.azsos.gov/election/VoterReg/2026/State-Voter-Registration-November-2026.pdf) |
| California | 58 | 2026-05-18 | 2026-09-04 | [Report](https://elections.cdn.sos.ca.gov/ror/60day-gen-2026/county.xlsx) |
| Colorado | 64 | 2026-08-01 | 2026-10-01 | [Report](https://www.sos.state.co.us/pubs/elections/VoterRegNumbers/2026/SeptemberStatistics2026.xlsx) |
| Connecticut | 169 | 2025-10-17 | 2026-10-19 | [Report](https://portal.ct.gov/-/media/sots/electionservices/registration-and_enrollment_statistics/2026/registration-enrollment-statistics-11032026-general-election.pdf) |
| Delaware | 3 | 2026-08-01 | 2026-10-01 | [Report](https://elections.delaware.gov/voter/registrationtotals/pdfs/vrt_PP20261001.csv) |
| District of Columbia | 8 | 2026-06-30 | 2026-09-30 | [Report](https://www.dcboe.org/getContentAsset/a743f9d8-0f69-4f70-bb69-489990d81cce/5ebbd046-860b-4ee1-81c8-43d0e3bc446e/Data-Statistics-Report-9_2026.pdf?language=en) |
| Florida | 67 | 2026-06-30 | 2026-09-30 | [Report](https://dos.fl.gov/elections/data-statistics/voter-registration-statistics/voter-registration-reports/voter-registration-by-county-and-party/) |
| Idaho | 44 | 2026-08-07 | 2026-10-01 | [Report](https://archive.voteidaho.gov/data/voter-registrations/202610_CountyTotals.csv) |
| Iowa | 99 | 2026-07-02 | 2026-10-01 | [Report](https://sos.iowa.gov/elections/pdf/VRStatsArchive/2026/CoOct26.pdf) |
| Kansas | 105 | 2025-11-01 | 2026-10-01 | [Report](https://sos.ks.gov/elections/vr-statistics/2026/10-2026-Voter-Registration-Numbers-by-County.xlsx) |
| Kentucky | 120 | 2026-07-01 | 2026-09-30 | [Report](https://elect.ky.gov/Resources/Documents/voterstats-November%20General%202026.xls) |
| Louisiana | 64 | 2026-07-01 | 2026-10-01 | [Report](https://electionstatistics.sos.la.gov/Data/Registration_Statistics/statewide/2026_1001_sta_comb.pdf) |
| Maryland | 24 | 2026-07-01 | 2026-09-30 | [Report](https://elections.maryland.gov/pdf/vrar/2026/MSR-2026_09.pdf) |
| Massachusetts | 351 | 2025-02-01 | 2026-10-24 | [Report](https://www.sec.state.ma.us/divisions/elections/research-and-statistics/hub-content/2026-state-reg.xlsx) |
| Nebraska | 93 | 2026-07-01 | 2026-10-01 | [Report](https://sos.nebraska.gov/sites/default/files/doc/elections/vrstats/2026VR/Statewide-October-2026.pdf) |
| New Jersey | 21 | 2026-07-01 | 2026-10-01 | [Report](https://www.nj.gov/state/elections/assets/pdf/svrs-reports/2026/2026-10-voter-registration-by-county.pdf) |
| New Mexico | 33 | 2026-07-31 | 2026-09-30 | [Report](https://klvg4oyd4j.execute-api.us-west-2.amazonaws.com/prod/PublicFiles/ee3072ab0d43456cb15a51f7d82c77a2/af5e7546-8132-4199-aa40-d743699f71d3/Statewide_09-30-2026.pdf) |
| North Carolina | 100 | 2026-03-03 | 2026-10-24 | [Report](https://vt.ncsbe.gov/RegStat/Results?date=2026-10-24) |
| Oklahoma | 77 | 2026-05-31 | 2026-09-30 | [Report](https://oklahoma.gov/content/dam/ok/en/elections/voter-registration-statistics/2026-vr-statistics/2026-09-30_vrstats-county.pdf) |
| Oregon | 36 | 2026-06-01 | 2026-10-09 | [Report](https://data.oregon.gov/resource/8h6y-5uec.json?$where=date%3D%272026-10-09T00%3A00%3A00.000%27&$limit=10000) |
| Pennsylvania | 67 | 2026-08-03 | 2026-10-26 | [Report](https://www.pa.gov/content/dam/copapwp-pagov/en/dos/resources/voting-and-elections/voting-and-election-statistics/currentvotestats.xlsx) |
| Rhode Island | 39 | 2026-08-01 | 2026-10-01 | [Report](https://datahub.sos.ri.gov/RegisteredVoter.aspx) |
| South Dakota | 66 | 2026-07-31 | 2026-10-29 | [Report](https://vip.sdsos.gov/VoterRegistrationsByCounty.aspx) |
| Utah | 29 | 2026-08-03 | 2026-10-26 | [Report](https://vote.utah.gov/wp-content/uploads/2026/10/10.26.2026-Active-Voters-by-County-and-Party.pdf) |
| West Virginia | 55 | 2026-07-31 | 2026-10-13 | [Report](https://sos.wv.gov/media/804/download?inline) |
| Wyoming | 23 | 2026-07-01 | 2026-10-01 | [Report](https://sos.wyo.gov/Elections/Docs/VRStats/2026/26OctVR_Stats.pdf) |
| Alaska (House districts used by registration map) | 40 | 2025-06-03 | 2026-10-03 | [Report](https://www.elections.alaska.gov/statistics/2026/OCT/VOTERS%20BY%20PARTY%20AND%20PRECINCT.htm) |

The machine-readable companion, `ingestion/registration_refresh_2026-10-29.json`, contains county-summed total, Democratic and Republican figures for every refreshed jurisdiction, source URLs, source-file SHA-256 fingerprints, validation results and backup location. Every modified CSV row also includes its report URL and counting-basis notes.

## Counting basis and date precision

- Active-only reports remain active-only; active-plus-inactive reports keep that basis. Colorado retains its existing active + inactive + pre-registered denominator, including underage preregistrants. Do not interpret cross-state totals as a uniform eligible-voter measure.
- Connecticut uses active plus inactive, Maryland uses TOTAL ACTIVE REGISTRATION, and Rhode Island retains all statuses, including pending. The Rhode Island public aggregate query retains both publisher duplicate-removal filters and the October 1 date; its county sums match the dashboard all-status total of 795,564.
- Oregon: checked the dataset behind the official chart, not just the monthly PDF. Its maximum date is October 9. All 36 county counts and statewide party totals independently match the monthly report. District-split rows were summed by county and party once, with duplicate detection.
- Massachusetts: the latest linked workbook is for the November 2026 State Election. It does not print an exact extraction timestamp. October 24 is the verified registration deadline identifying that report period; it is not a claimed publisher-certified extraction timestamp. The publisher says enrollment statistics are published after each statewide registration deadline. See [official statistics hub](https://www.sec.state.ma.us/divisions/elections/research-and-statistics/statistics-hub.htm) and [official deadline guidance](https://www.mass.gov/info-details/protecting-your-right-to-vote).
- Arizona: the report labels its rows GE 2026. October 5 identifies the [official registration deadline](https://azsos.gov/elections/election-information/2026-election-info), not a claimed extraction time. Active and inactive sections were reconciled separately before combining; November 3 was not used as a future snapshot date.
- Kentucky: the latest linked General Election workbook is labelled October 9 by the index, while its companion PDF says September 2026. September 30 denotes the reporting month end conservatively, with this source inconsistency recorded in row notes. It is not a precisely printed extraction timestamp.
- Maryland: September 30 denotes the end of the September monthly activity reporting period. The source provides month-level precision, not a separately printed day-level snapshot.
- South Dakota: the official current county table provides no snapshot timestamp. October 29 is the observation date of that live table. Each county row reconciles, and Democratic and Republican totals match the statewide footer. The footer has 121 more Other electors than the sum of its counties (628,582 versus 628,461 total). These 121 were not allocated or invented at county level; the map uses exact county counts.
- Louisiana: confirmed October 1 is the latest report listed by the [official statistics service](https://electionstatistics.sos.la.gov/default.aspx?Stats=Registration_Statistics&Type=Statewide). Its first two pages provide the 64 parish totals; demographic subtotals were not double-counted.
- Alaska: registration maps use the 40 actual House districts. All official district subtotals reconcile to their precinct rows and all party categories. Older borough-level rows in the separate county table were not proportionally rescaled, relabelled or replaced without a current spatial crosswalk.

## Unchanged sources and outstanding freshness gaps

| Jurisdiction | Retained report | Verification outcome |
| --- | --- | --- |
| Maine | 2026-03-07 | [Official voter-data page](https://www3.maine.gov/sos/elections-voting/voter-data) still links the March 7 active/inactive reports. Existing mapped coverage is 489 of 529 geographic units; missing units were not filled with guesses. |
| New York | 2026-02-20 | [Official county enrollment index](https://elections.ny.gov/enrollment-county) still lists February 20 as its latest linked 2026 report. Existing statewide totals are 13,408,058 total, 6,445,605 Democratic and 2,994,839 Republican. |
| New Hampshire | 2026-09-18 | Official index returned 403/access denied in this check. Automatic updater last successfully checked October 26. Existing 243 official town records remain; their persistence in the CSV was repaired. |
| Nevada | 2026-08-01 | Official statistics index and news pages returned a publisher security/challenge page. A complete newer county-by-party report could not be retrieved and validated. Statewide news figures cannot replace the 17 county rows. |
| Ohio | Total dates May-August 2026; affiliation export 2026-08-08 per existing provenance | Official statewide voter-file index returned 403. No newly verified complete county affiliation snapshot was obtained. Primary-history affiliation is not permanent party enrollment; do not substitute primary turnout counts. |

No security challenges were bypassed or browser protections disabled. Direct official files, public browser downloads, the normal public Rhode Island aggregate report, official open-data queries and public New Mexico document links were used where available. No voter-level personal records were needed.

## Validation and recovery

- All refreshed reports passed exact geography matching, unique local keys, complete expected local-unit coverage, nonnegative integer checks and Democratic + Republican <= total checks. All-party components reconcile locally; printed statewide totals were checked where available. The South Dakota publisher discrepancy is disclosed above.
- Re-read all 1,870 changed database rows and compared every imported field with the reviewed manifest. Matched refreshed CSV rows to the same values. No rows were deleted; 2,749 other county records remained unchanged in the database.
- Verified the running general registration map API for Florida, Pennsylvania, Connecticut, Rhode Island and Alaska, including local feature sums, report dates and party breakdowns. Final Oregon metadata was checked separately.
- Existing voter-registration tests: 18 passed. Registration-dependent map test: 1 passed. SQLite quick_check: ok.
- A consistent online SQLite backup, both original CSV files and the previous registration rows were saved under `tmp\registration_refresh\backup_20261030T023813Z`. The backup includes committed WAL content. Restore only registration rows if reversing this refresh after other live updates have arrived; replacing the whole database would discard unrelated later work.
- Extraction and guarded publication scripts and downloaded evidence are in `tmp/registration_refresh/`. They are one-off review tools, not a scheduled production feed.
- Existing background automation remains New Hampshire-only. Other states need another source-verified refresh when publishers release newer reports; this task did not add a multi-state recurring fetcher.

## Viewing the update

Reload the program's browser window when convenient: the frontend keeps previously opened registration layers in memory. New API requests already return the updated data. No server restart or UI redesign is required.
