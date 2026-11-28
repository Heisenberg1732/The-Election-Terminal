# Security audit and fixes

Date: 2026-11-22
Status: **Audit done and fixes applied (not committed). The server must be restarted to pick them up.**
Scope: the whole program — the web server (`app/`), the data builders (`ingestion/`), the pages and scripts (`app/templates`, `app/static`), the
packages it depends on, the Docker/Fly deployment files, and the repository itself.

## 1. The short version

The program was built as a desktop tool: one owner, one computer, a tablet on the same Wi-Fi. A public website is a different thing, and most of
what was found comes from that difference — tools that were fine when only the owner could reach them were also reachable by anyone.

What a stranger could have done before these fixes, most serious first:

1. **Take over a display.** The list of open broadcast rooms was public, and room codes were six characters from a weak random source. Anyone could
   read the list, join a room as its controller and steer what the screen showed.
2. **Spend the owner's money.** The assistant's open questions were answered with the owner's paid AI account for anyone who asked (up to the
   daily cap, every day).
3. **Read files off the server.** A crafted `district=` value on the municipal map, and a backslash path under `/static/data` on Windows, both
   reached files outside the folders they were meant to stay in.
4. **Put their own markup on the site.** Names, notes and links copied from other people's pages (Wikipedia tables, pollsters, a prediction market,
   results feeds) are written into the pages as HTML. Two published data files already carried stray HTML from Wikipedia. A hostile edit to a
   source page could have run script in every visitor's browser.
5. **See the server's inner workings.** The health endpoints (`/api/ops/*`: jobs, sources, errors) and the interactive API reference (`/docs`)
   were open to everyone.
6. **Knock the site over or run up costs.** Nothing limited how fast one visitor could ask, how many connections they could hold, or how large
   a request could be; every visitor request to the fundraising and prediction-market endpoints called the outside service again.
7. **Stall a background job with a hostile file.** Two packages that parse files fetched from the web (`soupsieve`, `pypdf`) had published
   denial-of-service advisories.

All seven are fixed. Section 3 lists every finding with what was changed; section 5 is the checklist for going live.

### What no code change can do — read this before release

* **The pages' own code cannot be hidden.** Everything a browser needs to draw the site — the JavaScript, the styles, the map shapes, the
  data files, the images — is downloaded by every visitor, and anyone can save it. That is true of every website. What is protected: the
  server-side code (the Python program, the scrapers, the database) is never sent to anyone, the GitHub repository is **private**, the
  secrets in `.env` were never committed, and the holes that let files be read off the server are closed. Other sites can no longer embed the
  site in a frame or load its scripts and images directly. If copying of the front-end matters, the tools are legal (a copyright line and
  licence terms) and cosmetic (minifying the scripts, which slows a copier down a little and makes your own debugging harder) — neither was
  added here.
* **Nobody can promise zero attacks.** These fixes close what an audit of this code found and add several layers so that one mistake is not
  enough. They do not make the site immune: new flaws are found in every package over time, and a large flood of traffic from thousands of
  machines is stopped by the hosting network or a service in front of it (section 5), not by the program.

## 2. What was examined

* Every route of the server (about 114 read-only `GET` routes, 5 write routes, 2 WebSockets) for who may call it, what it reads from the
  request, and what it costs.
* How text from outside sources reaches the browser: 604 places in `map_app.js` write markup directly, most without escaping.
* File serving (`/static`, the data-generation route, municipal/precinct boundary files) for paths that leave their folder.
* SQL (no query is built from request text), commands (no shell; fixed argument lists; the speech text goes in on standard input),
  unsafe loaders (`pickle` is used only between the server and its own decoder process; no `eval`, no `yaml.load`), redirects, cross-site
  access (no CORS is enabled), error pages (no stack traces are sent).
* Secrets: `.env` and `.env.neon.bak` are ignored by git and by the Docker build; the git history holds no secret; nothing under `app/static`
  is a source or secret file; the assistant's saved API key is encrypted for this Windows account and now excluded from images.
* Packages: every pin in `constraints.txt` against the public advisory database (`scripts/osv_scan.py`), and the local environment against the lock.
* Deployment: `Dockerfile`, `fly.toml`, `entrypoint.sh`, `.dockerignore`, `start_server.bat`.
* The repository: private on GitHub; remote history checked for secrets.

## 3. Findings and fixes

Severity is for a public website. "Desktop" means the ordinary launch on the owner's computer with `start_server.bat`.

| # | Severity | Finding | Fix | Where |
|---|---|---|---|---|
| 1 | High | Open broadcast rooms were listed to anyone; six-character codes from `Math.random`; no limit on guesses. | The room list answers the owner's own network only. A display opened by anyone else pairs with a 24-character code from the browser's cryptographic generator (pairing is by QR code, so nobody types it); the server refuses a short code from outside the owner's network. | `routes_remote.py`, `remote_sync.js` |
| 2 | High | The assistant answered open questions with the owner's paid AI account for any visitor. | Questions are answered for the owner's own computer and network. Visitors get a fixed "not available on this site" reply unless the owner sets `METTERNICH_PUBLIC_CHAT=1`. Same rule for generated speech (`METTERNICH_PUBLIC_SPEECH=1`); prepared phrases still play. | `routes_metternich.py` |
| 3 | High | Path traversal: `?district=x/../../file` on the municipal map; `/static/data/x\..\..\file` on Windows. | The district must be four digits (checked in the route and again where the file name is built). Data paths with a backslash, a drive letter, a hidden segment, `//` or a NUL are refused. | `routes_municipal.py`, `routes_precinct.py`, `municipal_service.py`, `main.py` |
| 4 | High | Stored cross-site scripting: scraped text is written into the pages as HTML. | Four layers. (a) Published data files are written without HTML tags (`ingestion/atomic_write.py`), and a file written some other way is checked when it is served and sent cleaned. (b) Every JSON answer and live update leaves the server without HTML tags (`JsonMarkupMiddleware`). (c) A quote that would close an HTML attribute and start a new one is neutralized in both. (d) A Content-Security-Policy with a per-page nonce: only the site's own scripts run — injected `<script>`, inline `on…=` handlers, `javascript:` links, `eval` and scripts from other sites do not. The polling pages also escape pollster names and accept only ordinary web links. | `security.py`, `atomic_write.py`, `main.py`, templates, `race_polling.js` |
| 5 | Medium | Health endpoints (`/api/ops/*`) and the API reference (`/docs`, `/openapi.json`) were public. | Health endpoints answer the owner's own network, or a request carrying `OPS_TOKEN` in an `X-Ops-Token` header; to anyone else they return 404. The API reference is not served in public mode. | `routes_live.py`, `main.py` |
| 6 | Medium | No rate limits, connection caps or body-size cap. | Per visitor address (per /64 for IPv6): 40 requests a second sustained (bursts to 1,200; files under `/static/` are not counted), 1 a second on the endpoints that cost money or heavy work, 24 WebSockets, 256 KB request bodies. Applied to everyone who is not on the owner's own network. The log reports when the limits refuse anything. | `security.py` (`SecurityMiddleware`) |
| 7 | Medium | Each visitor request to the fundraising and prediction-market endpoints called FEC / Polymarket again (their limits and, for FEC, the owner's key). | On a public site those answers are kept for 20 s to 30 min and shared; visitors who arrive while a request is out wait for it instead of sending another. | `routes_map.py`, `security.py` (`TtlCache`) |
| 8 | Medium | The Israel results relay (`POST /api/israel/relay`) and the assistant's account endpoints trusted any request that looked local. | Closed in public mode; in a desktop launch they need a direct request from this computer (see finding 10). | `routes_live.py`, `routes_metternich.py` |
| 9 | Medium | No security headers. | `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options`/`frame-ancestors` (no framing by other sites), `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Resource-Policy`; on the public site also `Strict-Transport-Security` and `Cross-Origin-Opener-Policy`. Fixed media types for scripts and styles (Windows could report `.js` as text, which `nosniff` would then refuse). | `security.py` |
| 10 | Medium | "Local" was decided by address alone. Through a tunnel or reverse proxy every visitor arrives from the server's own address; a hostile web page can also point its own domain at `127.0.0.1` (DNS rebinding) and talk to a desktop launch from the owner's browser. | A request counts as the owner's only when it comes from a loopback/home-network/Tailscale address **and** carries no forwarding header **and** asks for a private name (`localhost`, a private address, a bare machine name; a Tailscale `….ts.net` name counts only when the connection is Tailscale at both ends). In public mode nobody counts as the owner. Explicit address ranges replace Python's wider "private" test. | `security.py` |
| 11 | Medium | A visitor could use the broadcast relay to move large frames between their own connections (bandwidth is billed). | Visitors get a bandwidth budget on the relay (16 MB burst, 512 KB a second) and 8 relay connections; `REMOTE_PUBLIC=0` switches broadcasting off for visitors altogether (the button is then hidden for them). The owner's devices are unaffected. | `routes_remote.py` |
| 12 | Medium | On an HTTPS site the pairing link in the QR code was built as `http://`, so the room code crossed the network unencrypted once. | The link is `https://` whenever the visitor's own page is. | `routes_remote.py` |
| 13 | Medium | The unattended start-up agent (`claude -p --dangerously-skip-permissions`) could start on a server. | Never started in public mode (`BOOT_CHECK_ENABLED=0` also switches it off anywhere). | `boot_check.py` |
| 14 | Medium | `soupsieve` 2.9.1 (4 advisories) and `pypdf` 6.14.2 (46 advisories): a hostile results page or PDF could stall the job reading it. `pypdf` and `sniffio` were not in the version lock, so each image build took whatever was newest. | Lock: `soupsieve==4.1.3`, `pypdf==6.21.4`, `sniffio==1.3.1`; floors added to `requirements.txt`. `scripts/osv_scan.py constraints.txt`: 84 packages, 0 advisories. Local environment brought up to the lock (certifi, cryptography, pillow, urllib3) and `rembg` moved to 2.0.87 (an advisory in 2.0.81; first release that accepts Pillow 13). | `constraints.txt`, `requirements*.txt` |
| 15 | Low | `/ws/live` accepted client messages of any size; the relay process had none of the main server's protections; token checks compared text (a non-ASCII value raised an error). | 2 KB cap on `/ws/live` client messages; the relay process carries the same middleware and recognises the main server by their shared token; tokens are compared as bytes. | `routes_live.py`, `remote_relay.py`, `security.py` |
| 16 | Low | The Docker image would have included 4.4 GB of database backups and, if present, the saved assistant API account. | Excluded in `.dockerignore`. | `.dockerignore` |
| 17 | Low | The web server advertised its software; a WebSocket frame of up to 16 MB was buffered before the app's own 8 MB check. | `--no-server-header --ws-max-size 8388608` on the deployed server. | `entrypoint.sh` |
| 18 | Low | Scraped HTML already in two published files (`<i>(withdrawn)</i>` in Israel's party names; `<!--` at the end of two Italian poll links). | Removed from the files; the builders can no longer write it. | `app/static/data` |

### How the four XSS layers fit together (finding 4)

`map_app.js` has about 600 places that build markup from data. Rewriting each one this week would have been the riskiest possible change, so the
protection sits at the doors instead:

1. **Data files** — `atomic_write_json` and `publish_generation` are the route builders' output takes to `app/static/data` (121 builders use
   them). Tags and comments are removed there (the text inside them is kept), and a quote that would open an attribute of its own becomes its
   typographic twin. About 35 older builders write their file directly; so each data file is also checked once per version when it is served
   (`security.cleaned_data_file`), and sent cleaned, with a warning in the log, if it holds markup.
2. **API answers** — `JsonMarkupMiddleware` applies the same rule to every JSON response the server builds (the database is filled from
   outside feeds). It costs two scans of the bytes; the body is parsed only when something needs cleaning.
3. **The browser** — the Content-Security-Policy. Even if hostile markup reached a page, the browser would not run it.
4. **The polling pages** — escape pollster names and links explicitly, because that text comes most directly from a page anyone can edit.

Neither rule changes any real data today: 0 of 1,304 published data files and 0 of 153,333 text values in the database are affected.

## 4. How it was verified

* `tests/test_security.py` — 128 tests: the clean-up rules, who counts as the owner (18 cases including tunnels, DNS rebinding, a provider's
  shared address range), the limits, the headers, path traversal against the real app, the owner-only tools in desktop and public mode, the
  relay budget and switch, and static guards on the templates and scripts (no inline handler, `javascript:` link or `eval`).
* The full non-browser suite: **3,268 passed, 23 failed** — the same 23 as before this work and before the package upgrades, none in code this
  work touched (listed in section 7).
* A real browser (a headless Chrome of its own, never the owner's) against the real app in both modes — 58 checks as the owner's device, 61
  as a public visitor reaching the site by a domain name: every page loads with the policy enforced and **zero violations**; the Broadcasting,
  Fullscreen and assistant controls work; pairing works with a 24-character code; and markup injected into a live page does **not** run (inline
  handler, inline script, `javascript:` link, `eval`, a script from another site, a request to another site — each blocked and reported).
* Broadcasting through the separate relay process (the desktop launch's normal arrangement), policy enforced: the display pairs, a controller
  joins by the link, the display follows it to a state page, no violations (16 checks).
* `tests/browser/test_security_policy.py` — 7 tests that keep the policy **on** in a real browser. The other browser tests switch it off in
  their own browser (`tests/browser/conftest.py`): Playwright's string conditions need `eval`, which the policy forbids. The pages themselves
  need nothing it forbids. The broadcast, pairing and fullscreen browser tests pass on the final code (`test_broadcast_consistency` 11,
  `test_stage6_broadcast_navigation` 5, `test_pen_hover` 4, `test_qr_pairing` 4, `test_qr_broadcast_start` 3, `test_broadcast_hover` 3,
  `test_remote_pointer_scroll` 3), as do `test_declutter`, `test_local_results_card`, `test_poll_navigation` and `test_stage11_no_cdn`. Three files
  (`test_stage6_broadcast_navigation`, `test_pen_hover`, one test in `test_metternich`) had steps written before pairing moved to the QR link and
  the Broadcasting control into the settings menu; those steps were brought up to date. The rest of `tests/browser` was not run.
* A normal visit of twelve pages made 917 requests, 134 of them counted against the limits — far below them.

## 5. Checklist for going live

**Where this stands on 2026-11-23.** Done: 1, 2 (scan clean today), 4 (the token is in `.env`), 6, 9 (the file is in the Recycle Bin). Waiting
on you: 3 — the Fly tool is not signed in on this computer, and the app's public address does not exist at the moment, so nothing is live and
nothing could be sent. The order when you go live: `fly auth login` → create the app and its `election_data` volume if they no longer exist →
`python scripts/push_fly_secrets.py` → `fly deploy`. Item 5 waits for your domain name.

1. **Restart the server** (`start_server.bat`): the Python changes load at start. *Done: restarted 2026-11-23 13:22 and checked.*
2. **Deploy from the lock**: the Dockerfile already installs with `-c constraints.txt`. Run `python scripts/osv_scan.py constraints.txt` before
   each deploy; it should print `0 with unresolved advisories`. *2026-11-23: 84 packages, 0 advisories.*
3. **Secrets go in the host's secret store, never in `fly.toml`**: after `fly auth login`, run `python scripts/push_fly_secrets.py`. It sends
   `FEC_API_KEY`, `STATSNZ_API_KEY`, `OPS_TOKEN` (and `AP_ELECTIONS_API_KEY` if you add one) from `.env` to the Fly app without showing them, and
   nothing else — a desktop-only setting in `.env` can never reach the server through it. `--dry-run` lists the names without sending;
   `--with-assistant` adds `ANTHROPIC_API_KEY`. The secrets take effect at the next `fly deploy`.
4. **`OPS_TOKEN`** opens the health endpoints to you: `curl -H "X-Ops-Token: …" https://your-site/api/ops/jobs`. Without it they are closed to
   everyone on the public site, you included. *Done: a 43-character random token is in `.env` (read it there; it is not written anywhere else).*
5. **Set `ALLOWED_HOSTS`** to your domain names once known (`ALLOWED_HOSTS=example.org,www.example.org`, plus the `….fly.dev` name if you still
   use it); requests for any other name are refused. If you later add health checks to `fly.toml`, give them a `Host` header that is on the list
   (the checks section accepts a `headers` table), or they will be refused too and the machine will look unhealthy.
6. **Public mode** is on automatically on Fly and stated in `fly.toml` (`ELECTION_TERMINAL_PUBLIC = "1"`). On any other host, set it yourself.
7. **Behind another proxy or CDN** (Cloudflare, nginx on another machine): set `CLIENT_IP_HEADER` to the header that carries the visitor's
   address (`CF-Connecting-IP` for Cloudflare) so limits apply per visitor, and let only that proxy reach the server. A proxy on the same
   machine or private network is handled automatically.
8. **Large floods**: the limits here are per visitor address. A flood from thousands of addresses is absorbed by the hosting network or a
   service in front of it (Cloudflare's free plan is the usual choice). Fly's own documentation does not describe such protection.
9. **Delete `.env.neon.bak`** if that database is no longer used, and change its password if the database still exists: it is an old
   credential sitting in the project folder (never committed). *2026-11-23: moved to the Recycle Bin — the program has not used that database
   since August (`.env` has no `DATABASE_URL`; the data lives in `data/election.db`). Restore it from the bin if you still want the connection
   string; empty the bin to finish. If the database still exists at the provider, changing its password there is the part only you can do.*
10. **Sharing the desktop launch over the internet**: set `ELECTION_TERMINAL_PUBLIC=1` first. A tunnel that adds no forwarding headers (raw TCP
    forwarding) makes every visitor look like this computer; public mode is the only protection in that case.
11. **Running the desktop launch on Wi-Fi you do not control** (campus, café, hotel): everyone on that Wi-Fi is on "your network" as far as
    addresses go. Set `TRUST_LOCAL_NETWORK=0` in `.env` there: only this computer and your Tailscale devices then count as yours (pair the
    tablet over Tailscale, as the pairing dialog already suggests). *2026-11-23: this applies now. The computer is on a Wi-Fi that Windows
    marks Public, in a very large shared address range, and Windows Firewall has a rule letting other devices on Public networks reach
    `python.exe`. Not set: it changes how a tablet on the same Wi-Fi pairs, so it is the owner's call.*

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `ELECTION_TERMINAL_PUBLIC` | on at Fly, else off | A public website: nobody is the owner, limits and HTTPS-only headers on. |
| `OPS_TOKEN` | unset | Opens `/api/ops/*` to a request carrying it in `X-Ops-Token`. |
| `ALLOWED_HOSTS` | unset (any) | Comma-separated host names the site answers for (`*.example.org` allowed). |
| `CLIENT_IP_HEADER` | unset | Header carrying the visitor's address behind a proxy on another machine. |
| `TRUSTED_HOSTS` | unset | Extra names you use for this computer on your own network (desktop launch). |
| `TRUST_LOCAL_NETWORK` | on | `0`: devices on the same Wi-Fi/LAN are visitors; only this computer and Tailscale devices are the owner's. |
| `CSP_MODE` | `enforce` | `report` logs violations in the browser without blocking; `off` removes the policy. |
| `RATE_LIMIT_PER_SECOND` / `RATE_LIMIT_BURST` | 40 / 1200 | General allowance per visitor address. |
| `RATE_LIMIT_COSTLY_PER_SECOND` / `RATE_LIMIT_COSTLY_BURST` | 1 / 30 | Fundraising, prediction market, assistant, pairing, datasheet PDF. |
| `MAX_SOCKETS_PER_VISITOR` / `MAX_SOCKETS` | 24 / 4000 | WebSockets per visitor / in total. |
| `MAX_REQUEST_BODY_BYTES` | 262144 | Largest request body. |
| `METTERNICH_PUBLIC_CHAT` / `METTERNICH_PUBLIC_SPEECH` | off | Let visitors use the paid AI account / generated speech. |
| `REMOTE_PUBLIC` | on | `0` switches broadcasting off for visitors. |
| `REMOTE_PUBLIC_BYTES_PER_SECOND` / `REMOTE_PUBLIC_BYTES_BURST` | 524288 / 16777216 | A visitor's bandwidth budget on the relay. |
| `REMOTE_MAX_SOCKETS_PER_VISITOR` | 8 | Relay connections per visitor. |
| `REMOTE_RELAY_ENABLED` | off in public mode | The separate relay process (a second port). |
| `BOOT_CHECK_ENABLED` | on (never in public mode) | The start-up data-check agent. |

If a page ever misbehaves after a change and the browser console shows a "Content Security Policy" message, set `CSP_MODE=report` to keep the
site working while the cause is found, and fix the page rather than leaving it there.

## 6. What remains, by choice

* **The container runs as root.** Inside Fly's virtual machine this is contained, and changing it touches how the data volume is seeded on
  first boot; Docker is not installed on this computer, so the change could not be test-built. Not changed. To do it later: create a user in
  the Dockerfile, `chown` `/app/data` in `entrypoint.sh` after seeding, and start uvicorn through `setpriv --reuid=app --regid=app --init-groups`.
* **Boundary downloads fall back to unverified TLS** for two state sites with broken certificates (`app/geo/load_boundaries.py`). This runs only
  when the owner loads boundaries by hand, not on the website. Not changed.
* **Links supplied by sources are followed as given** when they are ordinary web links: a vandalised source table could point a "source" link
  at another site. They open in a new tab without access to this one.
* **Google Fonts and some candidate photos load from other sites**, which therefore see visitors' addresses. Privacy, not an attack; the font
  could be served from the site itself.
* **The numbers themselves** are only as trustworthy as their sources: a vandalised Wikipedia poll table can show a wrong figure until it is
  corrected. The polling review queue is the existing guard.
* **Optional speech packages** (`edge_tts`, `kokoro_onnx`, `onnxruntime`, `piper`) are imported by the app but not in `requirements.txt`, so
  the deployed site has no voice. That is a feature decision, noted because a test flags it.

## 7. Tests failing for unrelated reasons

These 23 fail with or without the security work (database contents after the 3 November general, features in progress, lint in other files):
`test_state_legislative` (5), `test_live_result_motion` (6), `test_israel_civicapi` (2), `test_israel_live_updates` (1), `test_general_stage_guard` (2),
`test_ncsbe_client` (1), `test_election_calendar_general_2026` (1, Alaska), `test_display_geometry` (1), `test_stage7_freshness` (1, Morocco boundaries),
`test_portrait_background_repairs` (1), `test_lint_gate` (1, 313 findings in other files), `test_stage11_dependencies` (1, the speech packages above).

Two browser tests seen failing for reasons of their own: `test_stage5_navigation_races::test_a07_older_race_response_does_not_replace_a_newer_one`
(the page now shares one request between two identical calls, so the test's second request never happens) and
`test_election_data_loading::test_subdivision_transition_ignores_a_late_municipality_response` (an animation is not recorded; the map itself ends in
the right state).

## 8. Noticed, not changed

* **`entrypoint.sh` line endings.** The file is correct on disk (Unix line endings). Git on this computer converts line endings on checkout
  (`core.autocrlf=true`); a fresh checkout would give the script Windows line endings and the container would fail to start. A `.gitattributes`
  line `*.sh text eol=lf` prevents that.
* **No site icon.** Browsers ask for `/favicon.ico` and get a 404. Harmless.
* **The pairing dialog's wording** ("connect both devices to the same Wi-Fi… choose Tailscale") is written for the desktop launch and also
  appears on the public site, where neither applies.
