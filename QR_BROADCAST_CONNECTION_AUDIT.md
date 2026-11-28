# QR broadcast connection audit and repair

Reviewed November 12, 2026. Existing broadcast layout, room protocol, map rendering, and fullscreen behavior are retained.

## Confirmed findings

1. When the program was opened on localhost, its QR endpoint advertised only the address chosen by the internet route. On this laptop that was `10.174.68.103:8000` on eduroam. It ignored the active Tailscale interface, `100.95.240.12`, although the tablet was online on the same tailnet. A route on campus Wi-Fi is not proof that another device can open the server on that route.
2. The endpoint's `reachable` flag meant only “not localhost.” It did not test cross-device reachability. This made a discovered address look verified even when the tablet could not open it.
3. Pairing errors were silently swallowed, and the repeated connection checks had no timeout. A failed request gave the user no useful recovery path, and slow checks could overlap. A late response could also reopen a dismissed pairing dialog.
4. IPv6 host addresses were not bracketed when building the URL. The QR's explicit quiet zone was only four pixels at an eight-pixel module size, rather than four full modules.

The live server was listening on all IPv4 interfaces (`0.0.0.0:8000`). Existing Windows firewall rules allowed the running Python application. The laptop could open its own server on both interface addresses. A Tailscale ping reached the actual tablet, first through a relay and then directly. Those observations establish the available routes, not a successful browser request from the physical tablet. The user confirmed both devices use the same Wi-Fi and have Tailscale connected.

## Changes

- `app/services/remote_network.py`: discover the actual running Tailscale interface through its installed CLI, without changing network settings. Cache discovery for 30 seconds, limit the subprocess to two seconds, hide its window, and fall back cleanly when Tailscale is unavailable. Only address availability is exposed; peer identities and account details are not returned.
- `app/api/routes_remote.py`: offer Tailscale and Wi-Fi addresses. For localhost launches, prefer Tailscale when an online peer exists. Preserve a deliberately used public/network address, format IPv6 correctly, deduplicate options, and report discovery separately from verified connection status. Existing `url`, `host`, `reachable`, and `controllers` fields remain compatible.
- `app/static/js/remote_sync.js`: show pairing progress immediately; let the user switch the QR between available routes without changing rooms; use a proper quiet zone; bound requests to six seconds; offer Retry after a failed lookup; avoid overlapping polls; and abort pending requests when the dialog closes. A generation check prevents stale responses affecting a later dialog. A connected controller is still detected from actual server room membership.
- `app/static/css/style.css`: style the small connection selector using the existing dialog's font, colors and controls.

No firewall disabling, router port forwarding, public tunnel, paid service, API key, or security exception is required by this change.

## Use

1. Keep Tailscale connected on the laptop and tablet.
2. Refresh the laptop's Election Terminal page to load the updated script.
3. Turn broadcasting off and back on to generate a fresh QR code.
4. Leave **Tailscale (recommended)** selected and scan the new code on the tablet.
5. The dialog confirms the device has connected and closes. The tablet controls the laptop as before.

On a home network without Tailscale, use **Same Wi-Fi**. A QR code cannot itself remove a network's client-isolation rule; use the available Tailscale route when campus or guest Wi-Fi will not allow direct access. Always generate a fresh code after a network/server change rather than reusing a saved screenshot.

## Verification evidence

- Final result: **91 automated tests passed**, plus **four pairing browser tests**. One existing Starlette/httpx deprecation warning was non-fatal.
- The tested fix is deployed on port 8000. The deployed endpoint selects the real Tailscale address and offers Wi-Fi as a fallback. HTTP through the Tailscale address returned 200; two real WebSocket clients on the localhost and Tailscale origins joined the same room, relayed navigation, answered the heartbeat and cleaned up after disconnect.
- The real-browser pairing test opened the actual encoded Tailscale link, connected a tablet-style browser, mirrored Michigan navigation to the laptop, and preserved fullscreen without reloading the laptop document. The other three tests passed address switching, retry after failure, and cancellation on dismissal.
- Address discovery, unavailable/invalid VPN state, bounded timeout and caching tests: `tests/test_remote_network.py`.
- Pairing-address precedence, legacy compatibility, fallback selection, IPv6 and controller-count tests: `tests/test_routes_remote.py`.
- Existing relay security and pointer/scroll protocol tests: `tests/test_stage3_remote_security.py`, `tests/test_remote_interaction.py`.
- Browser coverage: `tests/browser/test_qr_pairing.py` exercises the encoded link, route switching with the same room, a working retry, and cancellation of a pending lookup. The optional `ELECTION_QR_REAL_NETWORK=1` mode uses the discovered Tailscale address against a server bound to all interfaces.
- Isolated test server: port 8897, actual application UI with collectors and boot-agent startup disabled. Test logs, screenshots and connection evidence are in `output/audits/qr_pairing_2026-11-12/`. Source backups are in `output/backups/qr_pairing_2026-11-12/`.

The physical tablet's camera/browser cannot be operated by these tests. Its final scan remains a separate hardware confirmation; a browser emulator opening the same encoded link is reported as such.

## November 13: QR popup role-selection repair

The original device-role check could classify a touchscreen laptop as a controller when its primary pointer reported coarse/no-hover. Starting broadcasting then attempted to discover another display instead of opening the pairing QR. An initial secondary-pointer check did not resolve this on the user's device and has been superseded: starting a new broadcast explicitly creates a display and opens its QR, regardless of pointer capabilities. Scanning the link explicitly selects the controller role. Existing paired controllers retain their role across reloads and pause/resume.

Verified against the running server: **seven Chrome browser tests passed in 27.62 seconds**. Coverage includes desktop and hybrid start/resume, a touch-only device with no secondary hover pointer, cross-host scanned-link pairing, actual mirrored Michigan navigation without losing fullscreen, QR address switching, retry and cancellation. The touch-only regression explicitly verifies that starting a broadcast does not call room discovery. JavaScript syntax and test lint checks pass. Evidence: `output/qr_broadcast_explicit_roles.log`. Physical tablet scanning was not tested. Refresh the laptop page to load the updated script.
