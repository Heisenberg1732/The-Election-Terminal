"""FastAPI app entrypoint.

Run with: uvicorn app.main:app --reload
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from app.services import data_generations, response_cache, security, static_freshness
from app.services.broadcast_relay import relay as broadcast_relay
from app.geo.display_geometry import prepared_file
from starlette.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool

from app.api import routes_nz_places, routes_calendar, routes_live, routes_map, routes_poll_grading, routes_remote, routes_state_legislative, routes_ticker
from app.api import routes_metternich, routes_swing_maps
from app.api import routes_nz
from app.api import routes_municipal
from app.api import routes_certification, routes_governments
from app.services.michigan_municipal_updater import run_forever as run_michigan_municipal_forever
from app.services.nz_results_updater import run_forever as run_nz_results_forever
from app.services.ak_rcv_updater import run_forever as run_ak_rcv_forever

from app.db import SessionLocal, engine, init_db
from app.services.ballot_stats_updater import run_forever as run_ballot_stats_forever
from app.services.boot_check import maybe_trigger_boot_check
from app.services.general_candidate_derivation import run_full_sweep
from app.services.job_registry import jobs
from app.services.live_updater import run_forever
from app.services.polling_scheduler import scheduler as polling_scheduler
from app.services.poll_score_refresh import run_forever as run_poll_score_refresh_forever
from app.services import race_calling_service
from app.services.race_calling_service import run_full_status_reconciliation_sweep
from app.services.results_provider import get_results_provider
from app.services.israel_updater import run_forever as run_israel_forever
from app.services.brazil_results_updater import run_forever as run_brazil_results_forever
from app.services.morocco_updater import run_forever as run_morocco_forever
from app.services.russia_duma_updater import run_forever as run_russia_duma_forever
from app.services.us_house_balance_updater import run_forever as run_us_house_balance_forever
from app.services.andorra_parties_updater import run_forever as run_andorra_parties_forever
from app.services.declared_candidates_updater import run_forever as run_declared_candidates_forever
from app.services.switzerland_parties_updater import run_forever as run_switzerland_parties_forever
from app.services.bulgaria_president_results_updater import run_forever as run_bulgaria_president_results_forever
from app.services.bc_live_updater import run_forever as run_bc_live_forever
from app.services.certification_updater import run_forever as run_certification_forever
from app.services.model_call_service import run_forever as run_model_calls_forever
from app.services.government_formation_updater import run_forever as run_government_formation_forever
from app.services.early_vote_updater import run_forever as run_early_vote_forever
from app.services.serbia_updater import run_forever as run_serbia_forever
from app.services.us_source_watch import run_forever as run_us_source_watch_forever
from app.services.israel_cec_downloads import run_forever as run_israel_cec_downloads_forever
from app.services.serbia_presidential_updater import run_forever as run_serbia_presidential_forever
from app.services.gambia_presidential_updater import run_forever as run_gambia_presidential_forever
from app.services.vic_updater import run_forever as run_vic_forever
from app.services.spain_results_updater import run_forever as run_spain_results_forever
from app.services.angola_results_updater import run_forever as run_angola_results_forever
from app.services.nigeria_results_updater import run_forever as run_nigeria_results_forever
from app.services.saarland_results_updater import run_forever as run_saarland_results_forever
from app.services.election_news import run_forever as run_election_news_forever
from app.services.upcoming_election_watch import run_forever as run_upcoming_election_watch
from app.services.datasheet_updater import run_forever as run_datasheet_forever
from app.services.alberta_referendum_updater import run_forever as run_alberta_referendum_forever
from app.services.us_senate_balance_updater import run_forever as run_us_senate_balance_forever
from app.services.sweden_updater import run_forever as run_sweden_forever
from app.services.uk_holborn_stpancras_updater import run_forever as run_uk_holborn_stpancras_forever
from app.services.voter_registration_updater import run_forever as run_voter_registration_forever

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


STARTUP_QUIET_SECONDS = 40.0            # after a restart, this long for the first visitors before the slower collectors begin
STARTUP_SPACING_SECONDS = 4.0           # and then one at a time: thirty of them starting together stalled every request for seconds


MEMORY_SETTLE_AFTER_SECONDS = (75.0, 240.0, 1200.0)   # after the collectors have started, and again once visitors have filled the map caches


async def _settle_memory() -> None:
    waited = 0.0
    for at in MEMORY_SETTLE_AFTER_SECONDS:
        await asyncio.sleep(at - waited)
        waited = at
        logger.info("%d long-lived objects set aside from memory cleanup", jobs.set_long_lived_objects_aside())


def _spawn_in_turn(turn: int, name: str, factory) -> None:
    """A collector whose last answer is already on disk: it starts `turn` places into the queue after a restart instead of all at once with the others."""
    async def later():
        await asyncio.sleep(STARTUP_QUIET_SECONDS + turn * STARTUP_SPACING_SECONDS)
        await factory()

    jobs.spawn_loop(name, later)


def _call_uncontested_legislative_seats() -> None:
    """The status sweep skips state legislative races; their uncontested seats are decided here (race_calling_service.call_uncontested_legislative_races), and again every legislative cycle."""
    with SessionLocal() as db:
        race_calling_service.call_uncontested_legislative_races(db)
        race_calling_service.call_clear_legislative_races(db, force=True)


async def _startup_catchup_sweep() -> None:
    """Runs the two once-per-boot catch-up sweeps in dependency order:
    Race.status reconciliation first (see run_full_status_reconciliation_
    sweep's own docstring -- a race stuck at UPCOMING despite real,
    already-stored final results, e.g. every one of Oregon's 2026 primaries,
    which no configured live provider covers), then general-candidate
    derivation (whose own math-clinch fallback skips a race still sitting
    at UPCOMING, so it needs the first sweep's fixes in place first)."""
    await jobs.to_thread("status_reconciliation_sweep", run_full_status_reconciliation_sweep, SessionLocal)
    await jobs.to_thread("uncontested_legislative_sweep", _call_uncontested_legislative_seats)
    await jobs.to_thread("general_candidate_derivation_sweep", run_full_sweep, SessionLocal)


def _warm_us_summary() -> None:
    with SessionLocal() as db:
        routes_map._cached_pending_runoffs(db)


def _warm_calendar() -> None:
    with SessionLocal() as db:
        routes_calendar._catalogue(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    jobs.reset()
    await broadcast_relay.start()
    if broadcast_relay.enabled:
        jobs.spawn_loop('broadcast_relay', broadcast_relay.run_forever)
    init_db()
    response_cache.cache.enable(engine.url.database if engine.dialect.name == "sqlite" else None)
    if maybe_trigger_boot_check():
        print("Boot check triggered in the background — see scripts/logs/boot_check_*.log")
    # routes_map.state_geometries() (shapefile read + simplify) measured at
    # ~3.2s — real time, but not worth blocking startup on: it was the
    # single biggest chunk of the ~8s the server used to take before
    # accepting its first connection, which is the number that actually
    # governs how long the boot shortcut's browser tab takes to open.
    # Kicked off here as a background task instead of awaited — the server
    # starts accepting connections immediately, and the cache (shared
    # process-wide, see state_geometries' own docstring) is usually already
    # warm by the time a user's first real click needs it a few seconds
    # later anyway. Reference kept so it isn't garbage-collected mid-flight;
    # nothing needs to await or cancel it.
    jobs.start_lag_probe()
    jobs.spawn_once("settle_memory", _settle_memory)
    jobs.spawn_once("geometry_warmup", lambda: jobs.to_thread("geometry_warmup", routes_map.state_geometries))
    # Catches up (a) any race whose Race.status never got updated because
    # no configured live provider covers it, despite already having real,
    # stored final results, and (b) any race that's already CALLED/decided
    # but never got its GENERAL roster built -- see run_full_status_
    # reconciliation_sweep's and general_candidate_derivation.py's own
    # docstrings for the real gaps these close (a race that settled in an
    # earlier server run, or before these features existed, never gets
    # revisited by the live poller again on its own). Backgrounded the same
    # way as the geometry warmup just above -- fast (a few seconds even for
    # every office in the DB) but no reason to block startup on it either.
    jobs.spawn_once("startup_catchup_sweep", _startup_catchup_sweep)
    # Warms the runoff count behind the world map's United States colour so the first visitor isn't held on gray.
    jobs.spawn_once("us_summary_warmup", lambda: jobs.to_thread("us_summary_warmup", _warm_us_summary))
    # The world map is coloured by the calendar's closing times, so it is built before the first visitor asks.
    jobs.spawn_once("calendar_warmup", lambda: jobs.to_thread("calendar_warmup", _warm_calendar))
    provider =get_results_provider()
    provider.start_background_tasks()
    jobs.spawn_loop("live_results", lambda: run_forever(SessionLocal, provider, routes_live.manager.broadcast))
    jobs.spawn_loop("model_calls", lambda: run_model_calls_forever(SessionLocal, routes_live.manager.broadcast))     # our own U.S. race calls
    # Recurring voter-registration refresh (see voter_registration_updater's
    # own docstring) -- same self-rescheduling background-task pattern as
    # the live-results poller just above, running independently of it on
    # its own much coarser, per-state real cadence.
    _spawn_in_turn(24, "voter_registration", lambda: run_voter_registration_forever(SessionLocal))
    # ONE source-aware polling collector (app/services/polling_scheduler.py) for the U.S. Wikipedia sweep and every country's polling: it checks each source's Wikipedia page revisions, rebuilds only
    # what moved (plus a daily reconciliation), keeps persistent per-source checkpoints, runs everything in tracked worker threads, and nudges open pages over the websocket when new polls publish.
    # It replaces the separate U.S. daily loop and the Brazil / Israel / France / Italy / Poland / Estonia / Finland-Mexico / Slovakia / El Salvador / Bulgaria / Spain / Serbia / Victoria / New Zealand
    # polling loops (their updater modules stay as the reference for each builder's cadence history).
    polling_scheduler.on_change = lambda revisions: routes_live.manager.broadcast({"type": "polling_revision", **revisions})
    _spawn_in_turn(20, "polling_scheduler", polling_scheduler.run_forever)
    _spawn_in_turn(11, "michigan_municipal", lambda: run_michigan_municipal_forever(routes_live.manager.broadcast))
    _spawn_in_turn(3, "nz_results", lambda: run_nz_results_forever(routes_live.manager.broadcast))
    # Alaska's ranked-choice tabulation: polls the Division of Elections for its RCV Detailed Report and loads it when posted (see ak_rcv_updater).
    _spawn_in_turn(12, "ak_rcv", lambda: run_ak_rcv_forever(routes_live.manager.broadcast))
    # January 1, 2027 historical grading; persistent catch-up/retries and a shared
    # lock also allow the Windows task to run safely while the server is closed.
    _spawn_in_turn(31, "poll_score_refresh", lambda: run_poll_score_refresh_forever(SessionLocal))
    # Recurring Sweden live-results refresh (see sweden_updater's own
    # docstring) -- same self-rescheduling background-task pattern, but
    # DB-free: Sweden's real 2026 election data lives entirely in static
    # app/static/data/sweden_*.json/geojson files (see
    # ingestion/build_sweden_results.py), not the DB this file's other
    # background loops all read/write.
    _spawn_in_turn(15, "sweden", lambda: run_sweden_forever())
    # Recurring Holborn and St Pancras by-election refresh (see
    # uk_holborn_stpancras_updater's own docstring) -- same self-
    # rescheduling, DB-free background-task pattern as Sweden's above,
    # for the same reason: this one real UK constituency's data lives
    # entirely in a static app/static/data/uk_holborn_stpancras.json file
    # (see ingestion/build_uk_holborn_stpancras_result.py), matching every
    # other UK by-election this app tracks (UK_BYELECTIONS in map_app.js),
    # not the DB this file's other background loops read/write.
    _spawn_in_turn(18, "uk_holborn_stpancras", lambda: run_uk_holborn_stpancras_forever())
    # Recurring Russian State Duma election refresh (see
    # russia_duma_updater's own docstring) -- same self-rescheduling,
    # DB-free background-task pattern as Sweden's/Holborn and St
    # Pancras' above: this election's data lives entirely in static
    # app/static/data/russia_duma_results.json/russia_regions.geojson
    # files (see ingestion/build_russia_duma_results.py), not the DB.
    _spawn_in_turn(16, "russia_duma", lambda: run_russia_duma_forever())
    # Recurring Moroccan general election refresh (see morocco_updater's
    # own docstring) -- same self-rescheduling, DB-free background-task
    # pattern as Russia's/Sweden's/Holborn and St Pancras' above: this
    # election's data lives entirely in static app/static/data/morocco_
    # election_results.json/morocco_regions.geojson files (see
    # ingestion/build_morocco_election_results.py), not the DB.
    _spawn_in_turn(17, "morocco", lambda: run_morocco_forever())
    # Recurring Israeli Knesset election refresh (see israel_updater's
    # own docstring) -- same self-rescheduling, DB-free background-task
    # pattern as Morocco's/Russia's/Sweden's/Holborn and St Pancras'
    # above: this election's data lives entirely in static app/static/
    # data/israel_election_results.json/israel_regions.geojson files
    # (see ingestion/build_israel_election_results.py), not the DB.
    _spawn_in_turn(1, "israel", lambda: run_israel_forever())
    # Recurring Brazilian presidential election vote-count refresh (see
    # brazil_results_updater's own docstring) -- same self-rescheduling,
    # DB-free background-task pattern as Israel's/Morocco's/Russia's/
    # Sweden's above: this election's data lives entirely in a static
    # app/static/data/brazil_election_results.json file (see ingestion/
    # build_brazil_results.py), not the DB. Distinct from brazil_polls_
    # task below, which only ever covers PRE-election polling, never the
    # real vote count itself.
    _spawn_in_turn(0, "brazil_results", lambda: run_brazil_results_forever())
    # Recurring, deliberately slow (12h) refresh of the real, current
    # pre-2026 US Senate balance-of-power context (see us_senate_balance_
    # updater's own docstring) -- backs the "seats up for grabs" bar on
    # the US Senate national map only, not the DB this file's other
    # background loops read/write.
    _spawn_in_turn(22, "us_senate_balance", lambda: run_us_senate_balance_forever())
    # Same real slow-refresh convention as the Senate one above, for the
    # US House national map's own "seats up for grabs" bar.
    _spawn_in_turn(23, "us_house_balance", lambda: run_us_house_balance_forever())
    # Andorra's 2027 General Council election: the parties and leaders (andorra_parties_updater.py).
    _spawn_in_turn(26, "andorra_parties", lambda: run_andorra_parties_forever())
    # Every upcoming election's declared candidates, as Wikipedia lists them: world presidential lists, U.S. races and the 2028 presidential fields (declared_candidates_updater.py).
    _spawn_in_turn(27, "declared_candidates", lambda: run_declared_candidates_forever())
    # Switzerland's 2027 federal election: the parties and leaders (switzerland_parties_updater.py).
    _spawn_in_turn(29, "switzerland_parties", lambda: run_switzerland_parties_forever())
    # Its official results (bulgaria_president_results_updater.py): the CIK count, then the runoff.
    _spawn_in_turn(8, "bulgaria_president_results", lambda: run_bulgaria_president_results_forever())
    # Live results for BC's October 24 general election and Alberta's October 19
    # referendum (see each updater's docstring for the cadence).
    _spawn_in_turn(9, "bc_live", lambda: run_bc_live_forever())
    # Early Voting Map (Data Maps & Tools): 2026 early-vote counts from civicAPI (early_vote_updater.py).
    _spawn_in_turn(14, "early_vote", lambda: run_early_vote_forever())
    _spawn_in_turn(10, "alberta_referendum", lambda: run_alberta_referendum_forever())
    # Serbia's October 25 parliamentary election: RIK results and polling.
    _spawn_in_turn(6, "serbia", lambda: run_serbia_forever())
    # Re-checks the 50 states' November general-election results sources until the first polls open (us_source_watch.py).
    _spawn_in_turn(21, "us_source_watch", lambda: run_us_source_watch_forever())
    # Israel's official CEC CSV exports saved from the browser's Downloads folder (israel_cec_downloads.py).
    _spawn_in_turn(2, "israel_cec_downloads", lambda: run_israel_cec_downloads_forever())
    _spawn_in_turn(7, "serbia_presidential", lambda: run_serbia_presidential_forever())
    # The Gambia's December 5 presidential election: constituency declarations read from The Standard's results file.
    _spawn_in_turn(33, "gambia_presidential", lambda: run_gambia_presidential_forever())
    # Angola's 2027 general election: idle until it is decreed, then the CNE's count (angola_results_updater.py).
    _spawn_in_turn(34, "angola_results", lambda: run_angola_results_forever(routes_live.manager.broadcast))
    # Nigeria, 16 January 2027: the official declarations entered in ingestion/nigeria_declarations.json (nigeria_results_updater.py).
    _spawn_in_turn(36, "nigeria_results", lambda: run_nigeria_results_forever(routes_live.manager.broadcast))
    # Saarland, 18 April 2027: asks the returning officer's file from poll close (saarland_results_updater.py).
    _spawn_in_turn(35, "germany_saarland", lambda: run_saarland_results_forever(routes_live.manager.broadcast))
    # Victoria's November 28, 2026 state election: VEC results once published.
    _spawn_in_turn(4, "vic", lambda: run_vic_forever(routes_live.manager.broadcast))
    _spawn_in_turn(5, "spain_results", lambda: run_spain_results_forever(routes_live.manager.broadcast))
    _spawn_in_turn(19, "election_news", lambda: run_election_news_forever())
    _spawn_in_turn(25, "upcoming_election_sources", run_upcoming_election_watch)
    # The Datasheet PDF linked from the FAQ page.
    _spawn_in_turn(30, "datasheet", lambda: run_datasheet_forever())
    # Certified results: each election is looked up daily from the date its official results are expected until they are found (certification.py).
    _spawn_in_turn(32, "certification", lambda: run_certification_forever(SessionLocal))
    # New governments: after a parliamentary election, looked up daily until one has formed (government_formation.py).
    _spawn_in_turn(33, "government_formation", lambda: run_government_formation_forever())
    # Recurring refresh of California's/Washington's own live "extended
    # ballot count" stats (see ballot_stats_updater's own docstring) -- same
    # self-rescheduling background-task pattern as every other loop above,
    # moved off the results-request critical path these two synchronous,
    # 15s-timeout fetches used to sit on directly.
    _spawn_in_turn(13, "ballot_stats", lambda: run_ballot_stats_forever())
    try:
        yield
    finally:
        # Cancelling only REQUESTS cancellation, and a task awaiting a worker thread does not stop that thread, so the registry (job_registry.py) cancels every
        # job, waits for the tasks, and then waits a bounded time for the tracked worker threads, reporting any that outlive the deadline (CODEBASE_AUDIT.md A16)
        # -- so a quick restart cannot silently overlap an old writer with a new one.
        await jobs.shutdown()
        response_cache.cache.disable()
        await broadcast_relay.stop()
        await _close_provider(provider)


async def _close_provider(provider) -> None:
    """Close HTTP clients the provider created itself (injected/shared clients are never touched)."""
    try:
        await provider.aclose()
    except Exception:
        logger.exception("Closing the results provider's HTTP clients failed")


# The interactive API reference (/docs, /redoc, /openapi.json) lists every endpoint and parameter: useful at a desk, a map of the server for a stranger.
# It is not served from a public deployment (SECURITY_AUDIT.md).
_API_DOCS = {} if not security.public_mode() else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="2026 Midterms Interactive Election Map", lifespan=lifespan, **_API_DOCS)
security.register_static_types()      # fixed media types for scripts, styles and data on every operating system (nosniff relies on them)
# Added first, so it is the innermost layer (inside compression): JSON answers leave without HTML tags in their strings (SECURITY_AUDIT.md).
app.add_middleware(security.JsonMarkupMiddleware)
# GeoJSON/JSON API responses (the county/state boundary payloads especially
# -- often ~1MB of repetitive coordinate text) compress extremely well; this
# was previously sent uncompressed over the wire regardless of the
# browser's own Accept-Encoding: gzip, unnecessarily slowing every real
# (non-localhost) page load.
# compresslevel 4: the default (9) spent ~8 s compressing a 15 MB House district list for ~5% smaller output.
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=4)
# Just outside compression: the maps' own data answers are kept, already compressed, until the database changes (app/services/response_cache.py).
app.add_middleware(response_cache.ResponseCacheMiddleware)


DATA_PREFIX = "/static/data/"
JSON_DATA_SUFFIXES = ('.json', '.geojson')


def _gzip_accepted(request: Request) -> bool:
    encodings = {}
    for item in request.headers.get('accept-encoding', '').lower().split(','):
        coding, *params = item.strip().split(';')
        try:
            quality = next((float(p.strip()[2:]) for p in params if p.strip().startswith('q=')), 1.0)
        except ValueError:
            quality = 0.0
        encodings[coding] = quality
    return encodings.get('gzip', encodings.get('*', 0)) > 0


def _serve_data_generation(request: Request):
    """/static/data/<file> is answered from the ACTIVE data generation when a builder published the file as part of one (app/services/data_generations.py, A23), so every
    file a request receives belongs to a single complete generation; files nobody published that way fall through to the plain static file. The generations
    directory itself is never served."""
    path = request.url.path
    if not path.startswith(DATA_PREFIX) or request.method not in ("GET", "HEAD"):
        return None
    relpath = path[len(DATA_PREFIX):]
    # Hidden files, parent-directory steps, Windows separators and drive letters never name a published data file (a backslash is a path separator on
    # Windows, so "x\..\..\file" would otherwise walk out of the data directory there).
    if relpath.startswith(".") or "/." in relpath or "\\" in relpath or ":" in relpath or "\x00" in relpath or "//" in relpath:
        return Response(status_code=404)
    if relpath.endswith(JSON_DATA_SUFFIXES):
        # A data file that still holds HTML markup (its builder wrote it without the shared publisher) is sent cleaned, never as it is (SECURITY_AUDIT.md).
        # Prepared navigation boundaries never belong to an election generation, so they are looked up as plain files (no generation scan for them).
        owned = None if relpath.startswith('navigation/') else data_generations.default_store().resolve(relpath)
        cleaned = security.cleaned_data_file(owned[0] if owned else BASE_DIR / 'static' / 'data' / relpath)
        if cleaned is not None:
            return Response(cleaned, media_type='application/geo+json' if relpath.endswith('.geojson') else 'application/json', headers={'Cache-Control': 'no-cache'})
    if relpath.startswith('navigation/'):
        # Prepared, content-addressed boundaries never belong to a mutable
        # election generation. Serve their precompressed representation
        # without scanning all countries or compressing it on the UI loop.
        parts = relpath.split('/')
        if len(parts) == 2 and parts[1].endswith(('.geojson', '.json')) and _gzip_accepted(request):
            candidate = BASE_DIR / 'static' / 'data' / relpath
            compressed = candidate.with_suffix(candidate.suffix + '.gz')
            if compressed.is_file():
                return FileResponse(compressed, media_type='application/geo+json' if parts[1].endswith('.geojson') else 'application/json', headers={
                    'Content-Encoding': 'gzip', 'Vary': 'Accept-Encoding', 'Cache-Control': 'public, max-age=31536000, immutable'})
        return None
    resolved = data_generations.default_store().resolve(relpath)
    if relpath.endswith('.geojson'):
        original = resolved[0] if resolved else BASE_DIR / 'static' / 'data' / relpath
        if original.is_file():
            try:
                prepared = prepared_file(original)
            except OSError:
                logger.warning('Display geometry cache unavailable for %s; serving source boundaries', relpath)
                prepared = None
            if prepared:
                file_path, digest = prepared
                etag = f'W/"{digest}"'
                headers = {'ETag': etag, 'Cache-Control': 'no-cache', 'Vary': 'Accept-Encoding'}
                if resolved:
                    headers['X-Data-Generation'] = resolved[1]
                if request.headers.get('if-none-match') == etag:
                    return Response(status_code=304, headers=headers)
                compressed = file_path.with_suffix('.geojson.gz')
                if _gzip_accepted(request) and compressed.is_file():
                    file_path = compressed
                    headers['Content-Encoding'] = 'gzip'
                return FileResponse(file_path, media_type='application/geo+json', headers=headers)
    if resolved is None:
        return None
    file_path, generation, digest = resolved
    etag = f'"{digest}"'
    headers = {"ETag": etag, "X-Data-Generation": generation, "Cache-Control": static_freshness.cache_control_for(path) or "no-cache"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return FileResponse(file_path, headers=headers)


@app.middleware("http")
async def _cache_static_assets(request: Request, call_next):
    """Static candidate photos/JS/CSS already send a real ETag/Last-Modified
    (StaticFiles' own default), which saves the response BODY on a repeat
    visit but still costs a full round-trip to validate it. Adding a
    moderate Cache-Control lets the browser skip that round-trip entirely
    for an hour -- short enough that a candidate photo overwritten by
    ingestion/sync_nbc_headshots.py at the same URL (see that script's own
    docstring) is never stale for long, but long enough to matter for
    perceived load speed on every page after the first."""
    generation_response = await run_in_threadpool(_serve_data_generation, request) if request.url.path.startswith(DATA_PREFIX) else None
    if generation_response is not None:
        return generation_response
    response = await call_next(request)
    path, version = request.url.path, request.query_params.get("v")
    current = routes_map._static_version(path[len("/static/"):]) if version and path.startswith("/static/") and response.status_code in (200, 304) else None
    cache_control = static_freshness.cache_control_for(path, version, current)
    if cache_control:
        response.headers["Cache-Control"] = cache_control      # results built in the background: revalidated; everything else: one hour (A10)
    return response


# Added last, so it is the outermost layer: security headers on every response, per-visitor limits and WebSocket caps on a public site.
app.add_middleware(security.SecurityMiddleware)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
async def favicon() -> FileResponse:
    """Browsers, search engines and chat apps ask for this address without being told to."""
    return FileResponse(BASE_DIR / "static" / "images" / "app" / "favicon.ico", media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})

# The pages a search engine should list; everything else is a view inside one of them.
SEARCH_PAGES = ("/", "/polls")


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
async def robots() -> PlainTextResponse:
    lines = ("User-agent: *", "Allow: /", "", "Sitemap: https://theelectionterminal.com/sitemap.xml", "")
    return PlainTextResponse("\n".join(lines), headers={"Cache-Control": "public, max-age=86400"})


@app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
async def sitemap() -> Response:
    """Tells search engines which pages there are and when the pages' own markup last changed, so a changed title, icon or description is read again."""
    changed = date.fromtimestamp(max((BASE_DIR / "templates" / name).stat().st_mtime for name in ("base.html", "map.html"))).isoformat()
    urls = "".join(f"<url><loc>https://theelectionterminal.com{path}</loc><lastmod>{changed}</lastmod></url>" for path in SEARCH_PAGES)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
                    media_type="application/xml", headers={"Cache-Control": "public, max-age=86400"})


app.include_router(routes_poll_grading.router)    # BEFORE routes_map: '/polls/grading' must not be captured by '/polls/{race_id}'
app.include_router(routes_municipal.router)       # County | Municipality subdivision map (NJ, PA, IL, NY, MI, OH, AR)
app.include_router(routes_map.router)
app.include_router(routes_certification.router)
app.include_router(routes_governments.router)
app.include_router(routes_nz_places.router)
app.include_router(routes_calendar.router)
app.include_router(routes_live.router)
app.include_router(routes_remote.router)
app.include_router(routes_ticker.router)
app.include_router(routes_state_legislative.router)
app.include_router(routes_metternich.router)
app.include_router(routes_swing_maps.router)
app.include_router(routes_nz.router)
