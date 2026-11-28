# Tablet hover and broadcast responsiveness

Updated November 12, 2026. Existing election UI and underlying vote data are preserved.

## Follow-up: making the one-second target consistent

The follow-up fixes are implemented. The latest controlled stress run delivered all **180 hover updates within one second of the source change**, including the display's next paint opportunity: median 57 ms, combined p95 179 ms, maximum 314 ms. This is a measured local-browser result, not a guarantee for an untested physical tablet or unavailable network. The historical failures below explain why the first set of changes was insufficient.

### Confirmed causes and fixes

| Cause | Evidence and effect | Implemented change |
| --- | --- | --- |
| Election collectors and broadcast connections shared the main Python event loop. | Stage tracing found source publish around 16–26 ms but delivery stalls up to 606 ms without a matching display long task. The main server's loop-lag monitor previously recorded a 29.562-second maximum. Earlier real hover delivery reached 1,900 ms. | `app/services/broadcast_relay.py` supervises a small independent `app/remote_relay.py` process. Refreshed HTTP clients send both view and input channels directly to it; collector work no longer has to yield before an input can be forwarded. |
| Replacing the whole SVG repeatedly forced expensive parsing and rendering. | An intermediate stress run reached 1,122 ms to the paint opportunity although the tooltip DOM had updated after 27 ms. | Sanitize map snapshots once into an inert fragment. When SVG topology matches, update changed attributes/text in place and keep unchanged paths connected. First snapshots and structural changes retain full replacement. |
| D3 wrote unchanged attributes, creating unnecessary snapshots. | A browser regression exercises 100 repeated identical attribute writes. | Observe old attribute values and ignore unchanged writes before cloning or scheduling a full map snapshot. Meaningful changes still synchronize. |
| Optional country summaries delayed the entire world map. | The regression holds the British Columbia and U.S. summary promises unresolved while verifying world geometry still renders. | Draw geometry and lakes independently, then recolor when summaries arrive. Use the existing no-data color until data is ready, guard against repainting another view/year, and deduplicate concurrent U.S. summary requests. |
| The common subdivision helper could request empty vote properties, while `loadCounties` already had a separate prepared-boundary shortcut. | Prepared Michigan, Maine and Alaska navigation boundaries contain the same names, IDs and `has_results: false` properties as that no-race response. | Consolidate the shortcut in the common helper and validate those properties. Preserve the existing fast state entry. Real race results, municipalities and district requests still fetch actual values; invalid or missing prepared assets fall back to the API. This is consolidation and coverage of an existing optimization, not a newly measured state-entry speedup. |
| Mirroring the topbar destroyed local control listeners. | Verification found that the laptop's original Settings/Calendar nodes had been replaced and became inert. | Preserve the display's own `.remote-group` nodes and listeners while mirroring the surrounding title/navigation. Verify Settings, Calendar and Pause followed by local navigation. |

No vote totals, party colors, race calls, drawing formats or election calculations were changed for this work.

### Transport, compatibility and lifecycle

- The application and QR page remain on port **8000**. The default isolated broadcast transport is **8001** on the same hostname. The template supplies the actual ready port; the client does not guess an IP address.
- Existing `/ws/remote/{room}/{role}` URLs on 8000 bridge to the same worker. Public room discovery and QR join information also consult that worker, so both connection styles share room membership and peer counts. Preserve the public Host and authenticated original scheme when generating pairing links.
- If the direct port cannot connect, clients retain the compatible main-server path. A ten-second periodic probe returns them to direct transport after recovery. Old socket callbacks and reconnect timers cannot take over the new session.
- A crashed worker is restarted with bounded retry backoff. On Windows the supervisor tracks the native Python worker, rather than only the venv launcher. Parent-death monitoring and a two-second graceful-shutdown limit prevent abandoned workers. Earlier development versions left verified workers alive after their ports closed; those owned test workers were removed, and the final fixture now checks process exit as well as port closure.
- Keep existing payload bounds, room/role validation, rate limits and browser sanitization. The direct endpoint permits only the same hostname and configured application/relay origin ports. Worker health and stop endpoints require a private random token; startup verifies the worker's instance nonce and cannot mistake another process occupying the port for this relay.
- HTTPS pages retain the compatible same-origin connection, avoiding insecure mixed content. Direct isolated WSS requires a TLS reverse proxy; it is not silently enabled. Existing firewall rules were sufficient on this laptop; no browser security or firewall protections were disabled.

Configuration: `REMOTE_RELAY_PORT` (default 8001), `REMOTE_RELAY_ORIGIN_PORT` (default 8000), and `REMOTE_RELAY_ENABLED=0` to retain the old single-server transport. Invalid/occupied ports fall back without taking down the application. `websockets>=15.0` is declared as a runtime dependency; the existing environment already has a compatible version. Do not expose the worker's internal token in configuration screenshots or logs.

### Follow-up measurements and acceptance

Raw evidence: `output/audits/broadcast_consistency_2026-11-12/`.

| Check | Result | Scope |
| --- | --- | --- |
| Repeated hover paint stress | 3 runs × 60 updates; maximums **314 / 220 / 220 ms**, p95 **178 / 208 / 161 ms**; 0 updates at or above 1,000 ms. | Two Chrome contexts, different viewport sizes, 24 full snapshots of about 1.125 MB, six deliberate two-second parent-loop stalls. Timing runs from source DOM change through receiver mutation and two animation frames. This estimates a paint opportunity, not a physical display scanout. |
| Isolated input while parent loop is deliberately blocked | 60 messages, maximum **1.83 ms**, during a 2,000 ms parent stall. | Actual local WebSockets; transport measurement only, not browser or Wi-Fi latency. `blocked-parent-input.json`. |
| First live isolated-relay check | Michigan geometry: controller **337 ms**, mirrored display **515 ms**; 20 hover deliveries **19–32 ms**. | Normal collectors running, controller uses the laptop's Tailscale address; actual Wayne County vote rows, fullscreen preserved, no JavaScript errors. `first-isolated-live.json`. Geometry/hover DOM timing, not a paint measurement. |
| Final live checks, normal collectors enabled | 60 hover deliveries across 3 fresh browser runs: **19–84 ms**, median **25 ms**, p95 **37 ms**. Mirrored Michigan geometry: **3,035 / 513 / 862 ms**; controller geometry: **2,857 / 314 / 361 ms**. | All runs used direct port 8001, actual recorded Wayne County vote rows, preserved fullscreen and no JavaScript errors. `live-final-1.json` through `live-final-3.json`. The first map load **fails** the one-second content-load target, despite fast input delivery. Do not average this failure away. |
| Backend regression suite | **159 passed**. | Remote input validation, roles/origins, room cleanup, relay lifecycle, crash recovery, bad ports, network discovery, slow clients, jobs and year behavior. `unit-final.log`. |
| Dedicated consistency browser suite | **11 passed**. | Three stress repeats, blocked optional metadata, request deduplication, no-op writes, no-race navigation, fallback/recovery, SVG patching, local controls, strict native-worker cleanup. `browser-consistency.log`. |
| Existing browser compatibility | **15 passed initially; the two outdated county-fetch cases passed after fixture updates**, along with map streaming, rapid House switching and the prepared-boundary check (**5 passed** in the focused final run). | Country/county hover, pen-only hover, hidden layers, scroll/reconnect, QR routes/retry/cancel, fullscreen, Canada colors and late-world rendering. Raw initial result: `compatibility-before-fixture-update.log`; corrected checks: `county-compatibility-final.log`. No application failure is concealed by reporting only the rerun. |
| Static checks | Passed. | Node syntax checks on `map_app.js`, `remote_sync.js`, `remote_sanitize.js`; Ruff on new Python files and undefined-name checks on modified existing Python files. |

The stress case explicitly fails if any sample exceeds 1,000 ms; no slow sample is discarded. Historical failures remain documented below. An earlier backend test hang was traced to separate Starlette TestClient event loops sharing an in-memory room manager; the security fixture now uses one client portal. Older county-fetch browser tests expected an extra empty-results request and two simultaneous requests for the same county/race. Their fixtures were updated to verify the current deduplication contract, no stale-state paint, and a fresh network request for the next batch. These are test harness corrections, not favorable application benchmarks. The initial compatibility attempt was interrupted after buffered progress was mistaken for a stall; its partial output is retained and is not counted as a passing suite.

### Remaining bottlenecks and next stages

1. **First election-data/API and boundary latency — high impact, confirmed.** The separate relay can immediately forward what the controller has, but cannot display votes or geometry before the original requests return. The final first live run still took 2,857 ms before the controller inserted county geometry; the relay then reflected it after another 178 ms. That run's `/api/state/26/races` request took 3,117 ms and the selected-race county-value request took 1,222 ms. These are distinct requests, not proof that the race-list request itself blocked county geometry. Source long-task tracing did not show a matching multi-second browser task. The final main-server loop monitor still recorded a 5.672-second maximum, while its worker health was normal and no jobs were failed or stale (`final-health.json`). Keep all collectors enabled, capture navigation asset timings as well as each state/race API interval, and move confirmed CPU-heavy feed decoding/filesystem work out of the main event loop. Profile SQLite query plans only where a request trace implicates a query. Preserve live freshness and existing result selection. Acceptance: report cold versus warm click-to-results p50/p95/max and the responsible API interval, with no stale race or county painted after navigation. The entire program's first-load target is **not yet consistently met**.
2. **Full structural snapshots and low-powered tablet rendering — medium/high impact, partly measured.** Same-topology patching removes repeated path reconstruction; a genuinely different map still needs its first sanitized snapshot and layout. The intermediate 1,122 ms paint outlier established that receiver rendering matters. Next, profile physical-tablet long tasks and first-map paint. Only add revisioned geometry/delta transport if those traces justify it; require exact geometry, matching IDs, sanitization and correct full-resync fallback.
3. **Direct transport availability — medium impact, expected limitation.** A blocked 8001 port or HTTPS compatibility path retains functionality but can reintroduce main-loop latency. Verify actual laptop/tablet reachability, Tailscale direct-versus-relayed path, packet loss and RTT. Disconnection and reconnection are explicitly outside the steady-state one-second budget; recovery probes run every ten seconds.
4. **Redundant display-side application work — medium impact, hypothesis.** The display still boots the normal page and can run its own refresh/prefetch logic while following mirrored DOM. Profile before changing it. Pausing those jobs must also guarantee fresh local data after Pause and preserve non-broadcast behavior.
5. **Physical-device acceptance — still required.** The automated controller is a mobile/touch Chrome context on this laptop, not the user's tablet. On the real tablet, measure at least 100 pen hovers, scrolls and map interactions during active feed updates; report all outliers, not just an average. Check fullscreen, drawing/eraser/laser, reconnect, rapid race switching and stale-map prevention. Use source-to-laptop paint under 1,000 ms as the normal-operation target; record cold-data waits and network outages separately.

### Review locations and rollback

Primary implementation locations: `app/services/broadcast_relay.py:23`, `app/remote_relay.py:35`, `app/main.py:90`, `app/api/routes_remote.py:141`, `app/services/remote_guard.py` (`origin_allowed`), `app/templates/base.html:441`, `app/static/js/remote_sync.js:20` (transport), `:929` (no-op mutations), `:1101` (SVG patch), `:1185` (local controls), `app/static/js/remote_sanitize.js:30`, `app/static/js/map_app.js:3045`, `:29361`, `:32058`.

Pre-follow-up copies of modified existing application files are in `output/backups/broadcast_consistency_2026-11-12/`; the original hover-stage backups are separate below. New files are `app/services/broadcast_relay.py`, `app/remote_relay.py`, `tests/test_broadcast_relay_process.py`, and `tests/browser/test_broadcast_consistency.py`. For rollback, review task-specific diffs against those backups and remove only this feature's wiring. Do not reset the repository or overwrite unrelated election work. A quick transport-only fallback is `REMOTE_RELAY_ENABLED=0` followed by a normal restart and page refresh.

The final main server and its one relay worker are running; temporary test workers exited and their rooms were cleaned up. Refresh **both** existing browser pages to load the new transport configuration and versioned scripts. Old pages retain compatibility but do not gain the direct path until refreshed.

Reproducible focused checks (from the program folder; use `.venv/Scripts/python.exe`):

```text
python -u -B -m pytest tests/test_remote_hover.py tests/test_routes_remote.py tests/test_stage3_remote_security.py tests/test_remote_interaction.py tests/test_stage8_slow_clients.py tests/test_remote_network.py tests/test_broadcast_relay_process.py tests/test_stage10_jobs.py tests/test_world_year.py -q
python -u -B -m pytest tests/browser/test_broadcast_consistency.py -q
```

Run the consistency module without `ELECTION_TEST_SERVER_URL` so its deliberately blocked-loop/restarted-worker tests use only their owned server. Existing compatibility tests and the read-only `output/audits/broadcast_consistency_2026-11-12/measure.py` script may target the normal server; the latter currently uses this laptop's Tailscale address and accepts an optional output label. Do not run multiple browser benchmarks simultaneously. A background-feed job's `running` status alone does not prove that its external source recently delivered fresh election data; scraper readiness is outside this latency audit.

## Earlier hover-stage audit (historical evidence)

## Confirmed problems

1. Country and county hover cards are body-level `.map-tooltip` elements. They were outside all six mirrored DOM regions, so their content never reached the display. The baseline paired-browser check still showed no tooltip after 1,200 ms.
2. Pointer, laser and scroll updates shared a WebSocket with large SVG snapshots. The server awaits a recipient's send, with the normal five-second deadline, before reading the sender's next message. A blocked map send can therefore hold subsequent input behind it.
3. Logical map transitions such as returning to the world map could change the visible view without updating the display's address. Interactions scoped to the new view then did not match.
4. The local pen canvas and cursor are deliberately omitted from a snapshot and reattached on the receiver. Raw child indices through the map could consequently point to the wrong SVG element.
5. A fast scroll update can arrive before its matching panel snapshot on reconnect. Discarding currently missing targets lost the nested panel's saved position.
6. Snapshots included geometry in hidden map layers. Tracing measured full map strings exceeding 1.1 million characters, even when the visible destination needed substantially less geometry.
7. Panning and zooming update the small HTML widget layer's transform. This was treated as a structural map change and could enqueue another entire SVG before the destination geometry was ready.

## Changes

- `app/static/js/remote_sync.js`: mirror the existing hover card's current content, including candidates, vote counts, percentages and flags. Use a bounded element-relative anchor for different viewport sizes; sanitize the received card and clamp its position to the display. No duplicate election-result calculation is introduced.
- Support S Pen pointer-only hover by supplying the existing D3 mousemove handler when the browser has not generated its own compatibility event. Hover does not create ink or select a race. Clear on leave, blur, pause and disconnect; refresh stationary hover and restore it after reconnect.
- Keep map/control messages and reliable ink synchronization on the existing connection. Put pointer, hover, laser and scroll states on a separate lightweight connection, with the existing channel as a compatibility fallback. Match the two connections by browser peer ID to avoid duplicate delivery or doubled room/controller counts.
- `app/api/routes_remote.py`: validate the input channel, preserve same-origin and role restrictions, and use a 400 ms send deadline for transient input. Failed recipients are closed so that clients actually reconnect rather than remaining in a false connected state.
- `app/api/live_send.py`: allow a caller-specific deadline while preserving the normal five-second default for existing callers.
- `app/services/remote_guard.py`: bound hover content, source ID, sequence, local page, recipe and target coordinates. Displays cannot supply hover HTML or navigate through the input channel.
- Synchronize logical view identity before a matching DOM snapshot. Normalize map target paths to exclude the two local drawing elements.
- Retain validated scroll descriptors until the matching DOM becomes available, then restore the position.
- Omit children of explicitly hidden SVG groups from transmitted snapshots, keeping empty layer shells and original node IDs. Restore their geometry through the existing structural snapshot when a layer is shown. Preserve SVG definitions and referenced geometry.
- Mirror the widget overlay's transform as a bounded numeric matrix through the existing attribute channel. Other style changes retain the structural fallback. A widget move no longer requires replacing the SVG.
- Use the same small attribute channel for known map controls' class/display changes and numeric SVG viewport changes. Changing a button's visibility or resizing the viewport does not require retransmitting the old national geometry. Arbitrary inline CSS remains disallowed; showing a hidden SVG geometry layer still uses a structural snapshot.
- Revealing a layer that was empty in both the previous snapshot and the current controller also uses a tiny visibility update. Revealing populated geometry, including an SVG `display` attribute change, still restores its full content through a structural snapshot.

## Measurements and verification

Artifacts are in `output/audits/broadcast_hover_2026-11-12/`.

- `baseline.json`: hover absent after 1,200 ms; simple panel updates already took 17–18 ms in that controlled baseline. This is not evidence that every pre-existing interaction was slow.
- `hover-latency.json`: twenty end-to-end hover samples with different Chrome viewport sizes; receiver timestamps are recorded by MutationObserver rather than inferred from Playwright polling intervals.
- `live-initial.json` and `live-before-hidden-geometry-fix.json`: initial live deployment traces. The first map entry took 3,897 ms in one run; another measured 283 ms on the controller and 1,348 ms on the display. These runs exposed the remaining large-snapshot cost; they are not passing latency results.
- `live-verification.json`: latest live test through the laptop's Tailscale address, actual Michigan navigation and recorded Wayne County candidate vote rows, fullscreen status, browser errors, input timings, frame sizes and request durations.
- `unit-tests.log`: relay, payload restrictions, room cleanup, same-origin checks, compatibility, slow recipients, pairing and network discovery regressions.
- `hover-final-tests.log`: all three latest hover tests passed: actual country/county vote cards, pen-only hover, reconnect, sanitization, small layout/widget updates and hidden-layer restoration through CSS and SVG attributes.
- `final-browser-tests.log`: an intermediate combined run passed the five scroll/streamed-map/hidden-layer cases but exposed two test setup problems. The country-hover test now loads the independent world data before exercising hover; the hover benchmark allows legitimate background map refreshes, and tests SVG identity around an isolated widget mutation instead. The corrected cases are in `hover-final-tests.log`. Earlier QR tests also passed; the raw intermediate logs are retained rather than erased.
- `live-wayne-hover.png`: display screenshot with the actual county vote breakdown.

The slow-recipient regression deliberately blocks a map recipient and verifies that a healthy input recipient receives the hover update in under 100 ms while the map send is still pending. This verifies transport separation without claiming a real network benchmark.

The final backend suite passed 123 checks, including validation of the additional small layout attributes. JavaScript syntax and Ruff's undefined-name checks also passed. Browser-only security fixtures use inert CSS markers so testing rejection of styles cannot hide the controller's own page or distort the subsequent viewport test.

## Earlier latency limitation (superseded by the follow-up above)

Before the follow-up, the one-second target was **not consistently achieved under the full live workload**. A live run measured 738 ms from a Michigan click to mirrored county geometry, but other runs were slower. A later run measured 2,010 ms on the controller and 2,586 ms on the display; its twenty hover updates ranged from 33 to 580 ms. Another post-fix run recorded a 1,900 ms hover outlier. These are real observations, not passing results to omit from the audit. Loading election rows also sometimes took multiple seconds before any broadcast could occur.

`server-profile.json` is a 25-second py-spy sample of the running normal server (4,062 samples; no sampling errors). `server-profile-summary.json` shows substantial main-thread activity in the ordinary background results providers and async HTTP handling, including compressed feed decoding and filesystem checks. This is evidence of shared-loop contention; it does not prove which operation caused an individual hover spike. No results collectors were disabled or slowed to obtain a favorable benchmark.

This finding led to the follow-up's staged timing, supervised relay isolation and SVG rendering work described above. Physical-tablet acceptance remains outstanding.

All browser timing tests use two browser contexts on this laptop. A controller using the laptop's Tailscale HTTP address exercises that address and the real relay, but does not measure a physical tablet's Wi-Fi, stylus hardware, browser scheduling or VPN path. Cold data requests, CPU pressure and an unavailable network can still exceed one second. No universal hardware/network latency guarantee is implied.

## Using the update

Refresh both laptop and tablet pages so both load the updated script. Reconnect broadcasting if needed. Hover an election country or a county with the S Pen without touching down; its existing information card should appear on the laptop. Moving away hides it. Existing pen, eraser, laser, scroll, navigation and fullscreen controls remain in place.

Pre-change backups for the four modified application files are in `output/backups/broadcast_hover_2026-11-12/`. Restore only those task-specific files if a rollback is needed; do not reset unrelated project changes.
