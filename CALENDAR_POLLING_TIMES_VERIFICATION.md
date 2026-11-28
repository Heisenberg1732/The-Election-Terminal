# 2026 calendar polling-time verification

Checked October 30, 2026. This review covers upcoming 2026 elections represented in the application, including the already implemented Victoria map. It does not claim to enumerate every local election worldwide. Times below mean scheduled election-day poll closing or in-person ballot-return deadlines; vote-count publication, certification, mailed-ballot receipt and overseas voting deadlines are different.

## Changes implemented

- Removed the global undated-election list from the selected-day sidebar. Undated planning records remain in the API and manifests; no 2027 elections were deleted.
- Added reviewed, source-linked closing times for Bulgaria, New Zealand and Spain, and restored Victoria to the calendar. All conversions use IANA time zones and election-day daylight-saving rules.
- Corrected the misleading U.S. `51 states` label to `50 states and D.C.`. Reviewed all 65 existing regional rows across those 51 jurisdictions.
- A separate reporting-policy note containing the word `assumed` no longer makes an independently checked closing hour appear assumed.
- Kansas and North Dakota display explicitly labelled legal closing windows where local schedules remain unresolved. New Hampshire displays verified municipal examples and no longer incorrectly confines 8 p.m. closing to 13 cities.
- Moved the unverified December 25 Serbian presidential-election placeholder out of dated calendar events into undated metadata. The Serbia map and its result file remain unchanged.

## Upcoming world elections held in the program

| Election | Date | Published domestic voting hours | Scheduled close in America/New_York | Verification |
| --- | --- | --- | --- | --- |
| Bulgarian presidential runoff | November 1 | 07:00-20:00 Bulgaria time | 1:00 p.m. EST November 1 | Date and normal closing hour verified; queues can conditionally extend voting until 21:00. Overseas stations follow local arrangements. |
| New Zealand general election | November 7 | 09:00-19:00 New Zealand daylight time | 1:00 a.m. EST November 7 | Commission publishes 19:00 national close; overseas deadline is expressed in NZ time. Remote/special voting arrangements are separate. |
| Victoria state election, Australia | November 28 | 08:00-18:00 Victoria time | 2:00 a.m. EST November 28 | Victorian Electoral Commission schedule verified. |
| Spain general election | November 29 | 09:00-20:00 local time | 2:00 p.m. EST mainland; 3:00 p.m. EST Canary Islands | Election date and normal hours verified; Canary conversion follows Atlantic/Canary, not Europe/Madrid. Overseas/CERA deadlines are separate. |
| South Sudan presidential election | December 22 | Not verified in a published NEC polling schedule | Not confirmed | Official presidential announcement confirms December 22; a closing hour was not located. No hour was invented. |
| Serbia presidential election | Exact date not verified | No date-specific polling schedule verified | Not confirmed | The existing December 25 map date is a placeholder, not a verified official call. Statutory election deadlines do not establish that exact date. |

World sources:

- Bulgaria: [source 1](https://www.cik.bg/bg/decisions/425/2026-10-29), [source 2](https://www.cik.bg/upload/272336/2.%2BIZBOREN_KODEKS.pdf)
- New Zealand: [source 1](https://elections.nz/media-and-news/2026/voting-starts-on-monday), [source 2](https://elections.nz/media-and-news/2026/key-dates-for-2026-general-election), [source 3](https://www.mfat.govt.nz/en/media-and-resources/2026-new-zealand-general-election)
- Spain: [source 1](https://www.ine.es/dyngs/CEL/en/index.htm?cid=1699), [source 2](https://www.lamoncloa.gob.es/serviciosdeprensa/notasprensa/interior/Paginas/guia-dudas-elecciones-generales-29n.aspx?mode=Dark), [source 3](https://www.interior.gob.es/opencms/va/detalle/articulo/El-Gobierno-aprueba-el-manual-de-funcionamiento-de-las-mesas-electorales-en-la-jornada-del-29-N/)
- South Sudan: [source 1](https://op.gov.ss/president-kiir-directs-interior-ministry-to-strengthen-election-preparedness-as-security-team-declares-readiness), [source 2](https://nec.gov.ss/)
- Serbia: [source 1](https://www.rik.parlament.gov.rs/tekst/sr/78/o-izborima-za-predsednika-republike.php), [source 2](https://www.predsednik.rs/predsednik/na-celu-srbije)
- Victoria, Australia: [source 1](https://www.vec.vic.gov.au/voting/types-of-elections/state-elections), [source 2](https://www.vec.vic.gov.au/voting/2026-state-election/voting-options)

## U.S. November 3 standard schedule and exceptions

The NCSL state-law compilation was used for the 50-state/D.C. cross-check, supplemented by direct election-authority material for the exceptions documented below. A confirmed standard hour is not a claim that every precinct was separately contacted, nor a prediction about queue/court extensions. Election-night release restrictions and the database reporting-policy flags were not changed.

| Jurisdiction / region | Local scheduled close or legal window | Device example: Eastern time | Basis |
| --- | --- | --- | --- |
| Alaska (Aleutian Islands (west of Umnak)) | 20:00 America/Adak | Nov 4 1:00 AM EST | Standard closing hour checked |
| Alaska (Alaska Time (most of state)) | 20:00 America/Anchorage | Nov 4 12:00 AM EST | Standard closing hour checked |
| Alabama | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Arkansas | 19:30 America/Chicago | Nov 3 8:30 PM EST | Standard closing hour checked |
| Arizona | 19:00 America/Phoenix | Nov 3 9:00 PM EST | Standard closing hour checked |
| California | 20:00 America/Los_Angeles | Nov 3 11:00 PM EST | Standard closing hour checked |
| Colorado | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |
| Connecticut | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| District of Columbia | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Delaware | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Florida (Panhandle (Central)) | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Florida (Most of Florida (Eastern)) | 19:00 America/New_York | Nov 3 7:00 PM EST | Standard closing hour checked |
| Georgia | 19:00 America/New_York | Nov 3 7:00 PM EST | Standard closing hour checked |
| Hawaii | 19:00 Pacific/Honolulu | Nov 4 12:00 AM EST | Standard closing hour checked |
| Iowa | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| Idaho (Most of Idaho (Mountain)) | 20:00 America/Denver | Nov 3 10:00 PM EST | Standard closing hour checked |
| Idaho (Northern Idaho (Pacific)) | 20:00 America/Los_Angeles | Nov 3 11:00 PM EST | Standard closing hour checked |
| Illinois | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Indiana (Central IN (northwest/southwest counties)) | 18:00 America/Chicago | Nov 3 7:00 PM EST | Standard closing hour checked |
| Indiana (Eastern IN (most of state)) | 18:00 America/New_York | Nov 3 6:00 PM EST | Standard closing hour checked |
| Kansas (Most of Kansas (Central)) | 19:00 - 20:00 America/Chicago | Nov 3 8:00 PM EST - Nov 3 9:00 PM EST | Legal window; local confirmation incomplete |
| Kansas (Western Kansas (Mountain)) | 18:00 - 19:00 America/Denver | Nov 3 8:00 PM EST - Nov 3 9:00 PM EST | Legal window; local confirmation incomplete |
| Kentucky (Western KY) | 18:00 America/Chicago | Nov 3 7:00 PM EST | Standard closing hour checked |
| Kentucky (Eastern KY) | 18:00 America/New_York | Nov 3 6:00 PM EST | Standard closing hour checked |
| Louisiana | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| Massachusetts | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Maryland | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Maine | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Michigan (Western MI (Upper Peninsula)) | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| Michigan (Eastern MI) | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Minnesota | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| Missouri | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Mississippi | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Montana | 20:00 America/Denver | Nov 3 10:00 PM EST | Standard closing hour checked |
| North Carolina | 19:30 America/New_York | Nov 3 7:30 PM EST | Standard closing hour checked |
| North Dakota (Central ND (most of state)) | 19:00 - 21:00 America/Chicago | Nov 3 8:00 PM EST - Nov 3 10:00 PM EST | Legal window; local confirmation incomplete |
| North Dakota (Mountain ND (southwestern counties)) | 19:00 - 21:00 America/Denver | Nov 3 9:00 PM EST - Nov 3 11:00 PM EST | Legal window; local confirmation incomplete |
| Nebraska (Eastern/Central NE (most of state)) | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| Nebraska (Western NE (Panhandle)) | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |
| New Hampshire (e.g. Bow, Deerfield, Hanover and Berlin) | 19:00 America/New_York | Nov 3 7:00 PM EST | Verified examples; not exhaustive |
| New Hampshire (e.g. Hampton and Windham; towns and cities) | 20:00 America/New_York | Nov 3 8:00 PM EST | Verified examples; not exhaustive |
| New Jersey | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| New Mexico | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |
| Nevada | 19:00 America/Los_Angeles | Nov 3 10:00 PM EST | Standard closing hour checked |
| New York | 21:00 America/New_York | Nov 3 9:00 PM EST | Standard closing hour checked |
| Ohio | 19:30 America/New_York | Nov 3 7:30 PM EST | Standard closing hour checked |
| Oklahoma | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Oregon (Mountain-time areas of Malheur County) | 20:00 America/Denver | Nov 3 10:00 PM EST | Standard closing hour checked |
| Oregon (Most of Oregon (Pacific)) | 20:00 America/Los_Angeles | Nov 3 11:00 PM EST | Standard closing hour checked |
| Pennsylvania | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Rhode Island | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| South Carolina | 19:00 America/New_York | Nov 3 7:00 PM EST | Standard closing hour checked |
| South Dakota (Most of South Dakota (Central)) | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| South Dakota (Western South Dakota (Mountain)) | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |
| Tennessee (Middle/Western Tennessee) | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Tennessee (Eastern Tennessee) | 20:00 America/New_York | Nov 3 8:00 PM EST | Standard closing hour checked |
| Texas (Central TX (most of state)) | 19:00 America/Chicago | Nov 3 8:00 PM EST | Standard closing hour checked |
| Texas (El Paso & Hudspeth Counties) | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |
| Utah | 20:00 America/Denver | Nov 3 10:00 PM EST | Standard closing hour checked |
| Virginia | 19:00 America/New_York | Nov 3 7:00 PM EST | Standard closing hour checked |
| Vermont | 19:00 America/New_York | Nov 3 7:00 PM EST | Standard closing hour checked |
| Washington | 20:00 America/Los_Angeles | Nov 3 11:00 PM EST | Standard closing hour checked |
| Wisconsin | 20:00 America/Chicago | Nov 3 9:00 PM EST | Standard closing hour checked |
| West Virginia | 19:30 America/New_York | Nov 3 7:30 PM EST | Standard closing hour checked |
| Wyoming | 19:00 America/Denver | Nov 3 9:00 PM EST | Standard closing hour checked |

### Outstanding local confirmation

- **Kansas:** statute 25-106 permits Central-time counties to close from 19:00 to 20:00 and Mountain-time counties from 18:00 to 19:00. Hamilton, Greeley and Sherman publish 19:00 Mountain closing. Wallace County hours were not verified from an accessible 2026 general-election notice. The calendar therefore shows legal windows rather than treating every county as confirmed at 19:00.
- **North Dakota:** the 2026 election law allows 19:00-21:00 local closing by precinct resolution. The official county polling-place page is available and contains 167 polling locations across a paginated table; only its first page was inspected in this review. A full precinct-by-precinct confirmation was not completed. The calendar clearly displays the legal window in both state time zones.
- **New Hampshire:** official 2026 pages verify 19:00 in Bow, Deerfield, Hanover and Berlin, and 20:00 in Hampton and Windham. This proves that the prior cities-only label was wrong. A complete statewide municipal-hours export could not be accessed (the state-list endpoint returned HTTP 403); the calendar labels these as local examples instead of claiming exhaustive coverage. State law sets a normal minimum closing hour of 19:00, with separate small-town exceptions.

U.S. source registry: [NCSL polling-place hours](https://www.ncsl.org/elections-and-campaigns/polling-places), [Kansas statute 25-106](https://www.kslegislature.gov/b2025_26/laws/025_000_0000_chapter/025_001_0000_article/025_001_0006_section/025_001_0006_k/), [North Dakota 2026 election laws](https://www.sos.nd.gov/sites/www/files/documents/elections/election-laws-2026-cycle.pdf), [North Dakota official polling locations](https://vip.sos.nd.gov/Precincts.aspx?eid=348), [New Hampshire statute 659:4](https://www.gencourt.state.nh.us/rsa/html/LXIII/659/659-4.htm). Each reviewed row includes its specific source links and explanatory note in [the verification data](app/static/data/election_calendar_verified_2026.json).

## Implementation and validation

- `app/services/election_calendar_service.py`: applies reviewed, dated metadata to the existing catalogue; a U.S. confirmation must match both the reviewed source-local clock and time zone. A later differing database hour is marked unconfirmed.
- `app/static/data/election_calendar_verified_2026.json`: review date, scope, source URLs, confidence distinctions and regional closing windows. This is calendar display metadata, not a replacement election-results feed.
- `app/static/js/calendar.js`: preserves the existing layout; renders ranges and local-example qualifiers with existing markup and removes the unrelated undated list.
- No election result files, ingestion CSVs, database rows, live-updater policies, map styling or 2027 manifests were changed for this task.
- **44 focused tests passed** across `test_election_calendar_service.py`, `test_election_calendar_general_2026.py` and `test_calendar_service.py`. Ruff passed on the changed Python files; Node syntax check passed on the calendar script.
- New calendar route tested separately with FastAPI TestClient: November and December both returned HTTP 200.
- Headless Chrome checked the actual updated calendar script with new API snapshots in America/New_York and UTC: 65 U.S. regional rows, no undated list, no JavaScript errors, correct Victoria conversion. Also checked Bulgaria across the November 1 U.S. DST transition, both Spanish closing instants and the South Sudan unknown-time message.
- Browser verification used an isolated fixture page with the project CSS and updated backend snapshots. It did not replace the running server or interact with the user browser/broadcast.

## Activation

The server already running on port 8000 does not use automatic Python reload. Restart the program normally, then refresh the browser to load the updated backend and calendar script. The running server was deliberately not stopped during verification.
