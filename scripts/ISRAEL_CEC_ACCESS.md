# Israel local results: access and fallback

## Automatic civicAPI connection

The normal Israel updater also polls the free, keyless civicAPI Knesset feed:
`https://civicapi.org/api/v2/race/164134`. No Console helper, extension or manual
CSV download is needed for this route. Keep Election Terminal running; after
installing this update, restart the server once and reload the map page.
The existing updater checks about every two minutes while counting is live;
the open map checks for published changes every 30 seconds. Fetch time is extra.

The feed supplies national party votes and 53 reporting regions, not individual
municipalities. Its linked TopoJSON is matched to the existing six district
polygons. A whole region is included only when at least 90% overlaps one district
and no other district overlaps more than 10%. Ambiguous and outside regions stay
unassigned; votes are never split by polygon area. Hover labels say "reporting
regions", and coverage describes this conservative geographic match. Existing
district boundaries, party colours, photos, map controls and layout are preserved.

National counts retain votes not assigned to any mapped region. The map and the
national total are views of ONE source snapshot, not a sum of civicAPI and CEC
returns. Each snapshot checks election identity, non-test/disputed status,
timestamps, duplicate parties/regions, nonnegative integer votes and per-party
regional/national reconciliation. Updates older than 20 minutes are rejected.
The existing freshness guard prevents an older snapshot replacing newer results;
outages keep last-good counts with stale coverage. Third-party seat projections
and winner flags are not imported as official results or program race calls.

The API does not supply invalid ballots or the electorate in reporting
municipalities; those fields stay unknown. Its reported progress is labelled as
a civicAPI estimate and is not used as a vote-completion assumption for calls.
The sidebar credits civicAPI and retains the program's existing result styling.

The national progress bar uses the selected feed's explicit reporting percentage
when available, rounded to one decimal place (93.16 becomes 93.2, not 93.1).
Only when that field is unavailable does it derive progress from the existing
remaining-vote estimate. Wikipedia may show a different reporting snapshot/time;
its value is not substituted into a civicAPI count simply to make them match.

The official-download and manually registered CSV routes below remain fallbacks.
They are not needed while the civicAPI connection is working.

The Israel updater now checks these routes independently: government CKAN
records or direct exports, links on the official results website (or an explicitly
configured public download), registered local CSV/XLSX exports, and verified CSV
responses captured in the browser. One validated snapshot is selected; sources
are never added together. Locality codes feed the existing six-district map.
No new UI, paid service, or browser security bypass is required.

## What was actually reachable on October 27, 2026

- The government `votes-knesset` catalogue returned HTTP 200. Its latest listed
  results were for Knesset 25; it contained **no Knesset 26 resource**.
- Historical Knesset 25 datastore records were accessible. This validates a
  historical transport/schema, not a current-election live feed.
  The new adapter read all 1,216 locality rows and 4,764,742 valid votes in
  2.38 seconds in one network-inclusive check on this laptop. Nothing was
  published; this is a historical check, not a live-data latency benchmark.
- `votes26.bechirot.gov.il` returned HTTP 404 in HTTP requests and a clean browser.
- The current CDN locality page timed out in both checks.
- The `media26` expc/expb URLs previously recorded in the program returned 404.
  They are not used as guessed default result endpoints.
- A historical direct export on `e.data.gov.il` returned 403 even though the
  corresponding datastore worked. File and API availability are independent.

No current local returns were verified or published during implementation. The
fallback code cannot create local votes that a source has not supplied.

## Read-only check

From the project folder in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m ingestion.israel_cec_check
```

This prints attempts, errors/no-current-data states and any selected snapshot.
It does not publish election results, invoke the builder, or start the app.
The normal server updater retries on its existing two-minute election window;
individual failed official requests have bounded backoff and respect Retry-After.
Restart the server once to load changed Python modules if it is not auto-reloading.

## If your browser can download an official export

Use the current CEC page's locality or polling-station download. Save the actual
CSV/XLSX, then explicitly register its election and the actual source/page URL:

```powershell
.\.venv\Scripts\python.exe -m ingestion.israel_cec_import "$env:USERPROFILE\Downloads\expc.csv" --election 26 --source-url "PASTE_THE_ACTUAL_OFFICIAL_SOURCE_URL"
```

Replace the URL placeholder; use the exact path to your download. Optional
`--as-of "2026-10-28T01:00:00+02:00"` must be the source's published time, with
timezone, not the time you downloaded it. Omit it when unknown. Registration
validates counts/duplicates and stores the bytes and hash in
`data/israel_cec_manual/`; the running updater consumes them on its next refresh.
This is a manually refreshed official snapshot, not an automatic live connection.

The existing Downloads watcher can also pick up expc/expb CSV files automatically
when Windows `Zone.Identifier` records a current-election official download URL.
If the browser does not preserve that metadata, use registration above, or place
an explicit `expc.csv.json` sidecar next to the exact downloaded file:

```json
{"election": 26, "sourceUrl": "https://media26.bechirot.gov.il/ACTUAL_DOWNLOAD_PATH.csv", "asOf": null}
```

This is a format example, not a verified download address. A bare filename alone
will not be automatically promoted as a 2026 result. Download retrieval times
and source publication times are kept separate.

## Inspect the working browser's public download request

On the official page, open Developer Tools -> Network, click the export button,
and identify its real public CSV/XLSX URL. Do not copy cookies, authorization
headers or tokens into configuration. If the public file is independently
accessible, create `data/israel_cec_sources.json`:

```json
{"election": 26, "exportUrls": ["PASTE_THE_ACTUAL_PUBLIC_OFFICIAL_DOWNLOAD_URL"]}
```

The URL must use HTTPS on an official bechirot.gov.il/data.gov.il host. An address
identifying another Knesset is rejected. This configuration explicitly identifies
the source election; do not enter a historical file URL. Alternatively set the
process environment variable `ISRAEL_CEC_EXPORT_URLS` to the actual public URL
(one per line for multiple exports). Without configuration, links are discovered
from the official navigation pages. No undocumented JSON structure is assumed.

If the URL still requires the browser's session, keep using official downloads;
an ordinary HTTP collector is not guaranteed to share browser access.

## Browser capture / HAR fallback

The existing console helper `scripts/israel_cec_relay_snippet.js` forwards public
responses the official page receives to the local app. Leave the page open for
its normal data refresh. Reinstall the helper after navigating/reloading the page.
The relay is loopback-only and rejects browser requests with a foreign Origin.
Only validated current-election CSV responses can feed results automatically;
other payloads are stored for inspection, not guessed into vote totals.

If the browser blocks the connection to localhost, export Network -> Save HAR
with content and import it locally:

```powershell
.\.venv\Scripts\python.exe -m ingestion.israel_cec_relay har "C:\path\to\capture.har"
.\.venv\Scripts\python.exe -m ingestion.israel_cec_check
```

Keep HAR files local because they can contain session details; the importer
stores only allowed response bodies and selected public metadata, not request
headers/cookies. HARs may omit download bodies; in that case register the actual
downloaded file. An unavailable website cannot be repaired by enabling capture.

## Integrity and display behaviour

- A source must match the election; challenge HTML, malformed/truncated files,
  duplicated stations, negative counts, and non-reconciling list totals fail.
- CSV and XLSX share validation. Station IDs remain distinct; votes are checked
  before stations are grouped into localities. Metadata is excluded from votes.
- Current official party symbols win; the existing Wikipedia symbol table fills
  missing mappings. Unknown symbols are retained in reconciliation diagnostics.
- Source instants are compared with timezone offsets. Older or undated snapshots
  cannot silently replace a snapshot with a newer known source time. An unknown
  time may require explicit verification/registration before switching sources.
- Source outages retain last-good national and party-based district returns,
  mark them stale, and suppress new calling calculations from stale counts.
- Mapping coverage is not percent counted. Special/unmapped votes stay outside
  the district fills. No national vote total is distributed across the map.
- The updater still needs a real local result source for geographic shading;
  national-only Wikipedia totals cannot supply it.

Tests use synthetic fixtures and isolated output folders. The source check is
the separate, read-only way to establish actual network readiness.

## Automatic updates through the browser that can access the export

The optional helper is `scripts/israel_cec_live_bridge.js`. It actively checks
the actual official locality CSV once per minute, sends only changed snapshots
to the local app, and waits for an HTTP acknowledgement. It does not simulate
votes, copy cookies out of the browser, or disable security controls.

1. Restart the Election Terminal server once to load the new receiver/updater.
2. On the same laptop, open the working official Knesset 26 results page in
   your browser. Do not use a page marked "סביבת בדיקות" (test environment).
3. Open the helper file in your editor, review it, and copy its contents.
4. Open Developer Tools -> Console on the official page and run the helper.
   Keep that official tab open. Navigating or reloading it removes the helper.
5. In that console, `ElectionTerminalIsraelLive.status` should say `connected`,
   and `ElectionTerminalIsraelLive.lastAcceptedAt` should show a time after the
   first accepted snapshot. `error`/`blocked` means the live link is not working.

Stop it with `ElectionTerminalIsraelLive.stop()`. It polls no faster than once
per minute, skips identical files, and backs off failures. Test-environment pages,
known pre-poll-close exports, access-denied responses and HTML challenges are not
forwarded as votes. The source is the real media26 export URL captured from the
owner's download, or the official page's actual locality download link.

This needs TWO working connections: the official page must allow the browser to
read the CSV, and the browser must allow delivery to the local receiver. Normal
CORS/private-network preflight is supported only for official origins on a
loopback connection. A browser permission prompt, the official page's CSP, or
the export's CORS policy can still prevent delivery. The helper does not bypass
them; if blocked, use the verified download importer instead. Do not disable
browser security. Actual live browser-to-app delivery must be checked in the
owner's working browser session; it cannot be inferred from passing fixture tests.

Every changed validated browser snapshot, or newly accepted browser download,
wakes the existing Israel updater immediately. It does not wait out the normal
two-minute interval. The map's existing 30-second freshness check updates fills,
the open hover, selected district details and multiselect totals without resetting
zoom/fullscreen or rebuilding the country map. Network fetch/validation time is
additional; these intervals are not an end-to-end latency guarantee.

District hover uses the standard compact top-three candidate/party tooltip rows:
party/leader photo, votes, percentage, margin and reporting-municipality count.
Click for the full party list. All figures are aggregated from the municipalities
that actually reported in that district. No count-completion percentage is
invented, and last-good returns remain identified as partial/stale when needed.
