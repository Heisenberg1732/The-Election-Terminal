"""National map, state drill-down, and their supporting JSON/GeoJSON endpoints."""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse, Response
from app.geo.display_geometry import GeometryJSONResponse as JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload, selectinload, defer, object_session
from starlette.requests import Request

from app.db import get_db
from shapely.geometry import Point
from shapely.ops import unary_union

from app.geo.load_boundaries import (
    MID_DECADE_REDISTRICTED_STATES,
    TOWN_LEVEL_STATE_FIPS,
    counties_clipped_to_district,
    load_districts,
    load_districts_2024,
    load_states,
    seed_2024_districts_for_state,
    seed_ak_house_districts,
    seed_counties_for_state,
    seed_districts_for_state,
    seed_town_subdivisions_for_state,
)
from app.geo.load_places import DISTRICT_TOP_N, STATEWIDE_TOP_N, load_places, places_in_district, select_top_places
from app.geo.timezone_boundary import district_timezone_boundary_geojson, timezone_boundary_geojson
from app.models.election import (
    STATE_LEGISLATIVE_OFFICE_TYPES,
    AlaskaHouseDistrict,
    AlaskaHouseDistrictVoterRegistration,
    Candidate,
    CallBasis,
    County,
    CountyAgeDistribution,
    CountyEthnicity,
    CountyEducation,
    CountySocioeconomic,
    CountyVoterRegistration,
    District,
    District2024,
    ElectionType,
    GenericBallotPoll,
    HistoricalCountyResult,
    MarginScenarioCountyDetail,
    Office,
    OfficeType,
    Place,
    Poll,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)

from app.services import early_first_estimate
from app.services.local_places import LOCAL_PLACE_FIPS, MAYOR_FIPS, area_populations
from app.services import ballot_summaries
from app.services import dark_theme
from app.services import security
from app.services import (
    alaska_client, ap_style_call_service, blanket_primary_states, calendar_service, california_client, early_vote_service,
    call_characterization, city_cluster_service, election_night_summary, fec_service, margin_scenario_service, nbc_call_service, polling_service,
    kalshi_service, race_calling_service, runoff_states, state_results_coverage, turnout_service, vote_shares,
    washington_client,
)
from app.services.nsw_state_election import polling_events as nsw_polling_events
from app.services.chamber_call_counts import chamber_call_counts
from app.services.broadcast_relay import relay as broadcast_relay

ALASKA_FIPS = "02"
logger = logging.getLogger(__name__)

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _static_version(rel_path: str) -> str:
    """Static asset's mtime as a cache-busting query value — recomputed per
    request (not cached at import time) so an edited CSS/JS file is picked
    up by browsers on the very next reload instead of serving a stale copy
    from cache until it happens to expire."""
    try:
        return str(int((_STATIC_DIR / rel_path).stat().st_mtime))
    except OSError:
        return "0"


templates.env.globals["static_version"] = _static_version
from app.services.features import metternich_enabled
from app.services.german_state_elections import polling_events as german_state_polling_events
templates.env.globals["metternich_enabled"] = metternich_enabled
templates.env.globals['remote_relay_port'] = broadcast_relay.page_port
# The page's own inline <script> blocks carry this response's Content-Security-Policy nonce (security.SecurityMiddleware); injected markup cannot.
templates.env.globals['csp_nonce'] = security.csp_nonce
# The Google Tag Manager container id on the public website only (None on the owner's computer and in tests): base.html loads nothing without it.
templates.env.globals['analytics_container'] = security.analytics_container
# True when this visitor is not on the owner's own computer or network: their broadcast rooms then use long unguessable codes (routes_remote.py).
templates.env.globals['remote_strong_codes'] = lambda request: not security.is_trusted_network(request.scope)


def _remote_available(request) -> bool:
    """False when broadcasting is switched off for this visitor (REMOTE_PUBLIC=0 and not on the owner's own network): the page then hides its button."""
    from app.api import routes_remote

    return routes_remote.broadcast_available(request.scope)


templates.env.globals['remote_available'] = _remote_available


def _legislative_manifest() -> dict:
    """The source-backed election manifest of the upcoming legislative elections (ingestion/build_legislative_manifest.py), read per request so a rebuilt
    manifest shows on the next page load; an unreadable/missing file means no such elections are offered."""
    try:
        return json.loads((_STATIC_DIR / "data" / "legislative_manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"events": []}


templates.env.globals["legislative_manifest"] = _legislative_manifest

def _portrait_display():
    from app.services.portrait_display import display
    return display()

_portrait_script_held: tuple = (None, b"", "")          # (the table it was written from, the script, its version)


def _portrait_script() -> tuple[bytes, str]:
    """The portrait table as a script of its own, and a version that changes with its contents. Printed into every page it was two thirds of the page, fetched again each
    time; as a file the browser keeps it."""
    global _portrait_script_held
    table = _portrait_display()
    held, body, version = _portrait_script_held
    if held is not table:
        body = ("window.PORTRAIT_DISPLAY = " + json.dumps(table, sort_keys=True, separators=(",", ":")) + ";\n").encode("ascii")
        version = hashlib.sha1(body).hexdigest()[:16]
        _portrait_script_held = (table, body, version)
    return body, version


templates.env.globals['portrait_script_url'] = lambda: "/portrait-display.js?v=" + _portrait_script()[1]


@router.get("/portrait-display.js", include_in_schema=False)
def portrait_display_script(v: str = ""):
    body, version = _portrait_script()
    keep = "public, max-age=31536000, immutable" if v == version else "no-cache"      # only the address that names these contents may be kept for good
    return Response(content=body, media_type="text/javascript; charset=utf-8", headers={"Cache-Control": keep})



def _presidential_manifest() -> dict:
    """The source-backed manifest of the upcoming presidential elections (ingestion/build_presidential_manifest.py), read per request; unreadable means none."""
    try:
        return json.loads((_STATIC_DIR / "data" / "presidential_manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"events": []}


templates.env.globals["presidential_manifest"] = _presidential_manifest


def _combined_manifest() -> dict:
    """The source-backed manifest of the combined presidential + legislative countries (ingestion/build_combined_manifest.py), read per request; unreadable means none."""
    try:
        return json.loads((_STATIC_DIR / "data" / "combined_manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"events": []}


templates.env.globals["combined_manifest"] = _combined_manifest


def _polled_legislature(iso3_or_key: str) -> dict | None:
    """The manifest event (with polling) whose key matches, or whose ISO3 code does for a national election (a province's is reached by its key only)."""
    wanted = (iso3_or_key or "").lower()
    for ev in [*_legislative_manifest().get("events", []), *german_state_polling_events(), *nsw_polling_events()]:   # the 2027 German states and New South Wales have their own files
        if ev.get("polls") and (wanted == ev["key"] or (wanted == ev["iso3"].lower() and not ev.get("parent"))):
            return ev
    return None


def _polled_president(iso3_or_key: str) -> dict | None:
    """The combined-manifest event (with presidential polling) whose key or ISO3 code matches, else None."""
    wanted = (iso3_or_key or "").lower()
    for ev in _combined_manifest().get("events", []):
        if ev.get("polls") and wanted in (ev["key"], ev["iso3"].lower()):
            return ev
    return None


def _versioned_photo_url(photo_url: str | None) -> str | None:
    """A Candidate.photo_url with the same cache-busting mtime query value
    _static_version gives every CSS/JS/data asset -- candidate photos are
    plain, unversioned URLs (`/static/images/candidates/{id}.png`), so a
    photo overwritten in place (e.g. reprocessed with its background
    removed) would otherwise keep serving whatever a browser already
    cached for that exact URL indefinitely, with no way to force a refresh
    shy of the file happening to fall out of the browser's own heuristic
    cache window. None/empty stays as-is -- nothing to version."""
    if not photo_url:
        return photo_url
    rel_path = photo_url.removeprefix("/static/")
    return f"{photo_url}?v={_static_version(rel_path)}"


def _state_summaries(
    db: Session, states: list[State], now: datetime, office_type: "OfficeType | None" = None
) -> dict[str, dict]:
    """Per-state rollup for the national map: a single yes/no answer for
    whether this office's race is happening in this state, and — if so —
    whether it's already past (polls closed — live count or called) or
    still upcoming. Not a breakdown of how many individual Race rows
    (primary vs. general, one per party, a runoff, ...) make that up — the
    map shows one verdict per state, not a count of races.

    office_type optionally scopes this to just Senate or just Governor races
    — the national map shows one office at a time rather than blending both.

    Batched across every state in two queries total, rather than one query
    pair (plus a lazy-loaded Office lookup per race) per state — the
    original per-state version measured at ~2.1 seconds for the national
    map's ~50 states; this computes the identical verdicts from the same
    data, just fetched in bulk and grouped in Python.
    """
    state_fips_list = [s.fips for s in states]

    q = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office))
        .filter(Office.state_fips.in_(state_fips_list))
    )
    if office_type is not None:
        q = q.filter(Office.type == office_type)
    from app.services.statewide_secondary import registry as secondary_registry
    aliases=secondary_registry().get('aliases',{})
    if aliases:
        q=q.filter(~Race.id.in_([int(value) for value in aliases]))
    from app.services.ballot_measure_calls import registry as ballot_registry
    excluded = ballot_registry().get('excluded', {})
    if excluded:
        q = q.filter(~Race.id.in_([int(value) for value in excluded]))
    races_by_state: dict[str, list[Race]] = {}
    for r in q.all():
        races_by_state.setdefault(r.office.state_fips, []).append(r)
    # A city's rounds are judged by who is in them (an empty runoff is not held): read every city ballot at once; the session keeps them on the races.
    city_races = [r.id for fips, group in races_by_state.items() if fips in LOCAL_PLACE_FIPS for r in group]
    if city_races:
        db.query(Race).options(selectinload(Race.candidates)).filter(Race.id.in_(city_races)).all()

    poll_closes_by_state: dict[str, list[PollClose]] = {}
    for pc in db.query(PollClose).filter(PollClose.state_fips.in_(state_fips_list)).all():
        poll_closes_by_state.setdefault(pc.state_fips, []).append(pc)

    summaries: dict[str, dict] = {}
    for state in states:
        races = races_by_state.get(state.fips, [])
        if not races:
            summaries[state.fips] = {
                "fips": state.fips,
                "abbr": state.abbr,
                "name": state.name,
                "status": "NO_DATA",
                "next_poll_close_et": None,
                "is_key_race": False,
                "has_pending_primary": False,
                "has_pending_runoff": False,
                "has_completed_race_alongside_pending_runoff": False,
                "special_house_all_completed": False,
                "special_house_partially_completed": False,
                "poll_close_split": {"is_split": False, "regions": []},
            }
            continue

        # Editorial "marquee race" flag (see ingestion/key_races.csv) — true
        # if any office contributing to this summary is flagged, so with an
        # office_type filter applied this reflects specifically that office.
        is_key_race = any(_key_race(db, r.office) for r in races)
        poll_closes = poll_closes_by_state.get(state.fips, [])
        overall, next_close, next_close_election_date = calendar_service.overall_status_toward_seat(
            races, poll_closes, now
        )
        # A genuine first-round PRIMARY (never a runoff -- see
        # calendar_service.effective_status's own real-time UPCOMING/LIVE/
        # CALLED computation, the same one `overall` above is built from)
        # whose real election day HASN'T HAPPENED YET (effective_status ==
        # UPCOMING specifically, not merely "not yet CALLED"). Kept
        # separate from `overall` (which already blends the primary and
        # general into one verdict) since a state whose primary is
        # genuinely still pending reads identically to one whose primary
        # is long since decided and only the general is upcoming --
        # the national map has no way to tell those two real, different
        # situations apart otherwise.
        #
        # Real, confirmed regression this guards (2026-08-22, South
        # Carolina's real Aug 11, 2026 Senate special primary): checking
        # "!= CALLED" instead of "== UPCOMING" wrongly showed "Primary
        # still to come" for a primary that had ALREADY happened weeks
        # earlier -- its own Race.status just never flips to CALLED once
        # its real job turns out to be sending the top two to a runoff
        # instead of producing an outright winner (see runoff_states.py),
        # not because the election itself hasn't occurred yet. Once polls
        # have genuinely closed, effective_status can only read LIVE or
        # CALLED, never UPCOMING, so this check alone already correctly
        # excludes that case with no separate runoff-supersession logic
        # needed here (contrast overall_status's own _excluding_superseded_
        # primaries, which has a real reason to treat LIVE as still live).
        runoff_races = [r for r in races if r.election_type == ElectionType.PRIMARY and r.is_runoff]
        has_pending_primary = any(
            r.election_type == ElectionType.PRIMARY and not r.is_runoff
            and calendar_service.effective_status(r, poll_closes, now) == RaceStatus.UPCOMING
            for r in races
        )
        # A real runoff race (e.g. South Carolina's Aug 25, 2026 US Senate
        # special) that hasn't itself been called yet -- kept as its own
        # flag rather than folded into has_pending_primary above, since a
        # runoff is a real, distinct contest (only the top two, a real
        # scheduled date of its own) not just a continuation of the first
        # round -- the frontend still shows both under the same orange
        # treatment, but with their own distinct tooltip wording.
        has_pending_runoff = any(
            calendar_service.effective_status(r, poll_closes, now) != RaceStatus.CALLED
            for r in runoff_races
        )
        # A real runoff still ahead, alongside at least one OTHER race for
        # this same office/state that's already fully decided -- e.g.
        # South Carolina's regular 2026 Senate contest (both parties'
        # primaries long since CALLED, only the November general left) sits
        # under the same Senate office as its real Aug 25, 2026 special-
        # election runoff (Graham's seat, still pending) -- confirmed live:
        # both Oklahoma and South Carolina currently have exactly this
        # split. Solid orange would misrepresent that as "nothing here has
        # happened yet"; the frontend instead stripes orange/gray for this
        # case specifically, so "some of this is done, some still has a
        # real runoff ahead" reads as two real, different things rather
        # than one uniform "still pending" state.
        has_completed_race_alongside_pending_runoff = has_pending_runoff and any(
            calendar_service.effective_status(r, poll_closes, now) == RaceStatus.CALLED for r in races
        )
        # A state can have more than one real House special election running
        # on its own, separately-set timeline -- a different district's own
        # vacancy, or a district whose own primary/runoff pair lands weeks
        # apart from another district's (e.g. Georgia's real 2026 specials:
        # GA-14's primary/runoff finished March 10/April 7, while GA-13's
        # own primary/runoff runs July 28/August 25 -- two genuinely
        # separate timelines under the same state). Computed from every
        # HOUSE_SPECIAL race regardless of the current office_type filter
        # (so this stays meaningful even from the default/no-filter national
        # view, not just the "House (Special)" tab), by re-checking each
        # race's own office type rather than trusting the query filter.
        special_house_races = [r for r in races if r.office.type == OfficeType.HOUSE_SPECIAL]
        special_house_dates = {r.election_date for r in special_house_races}
        has_multi_date_special_house = len(special_house_dates) >= 2
        special_house_statuses = [
            calendar_service.effective_status(r, poll_closes, now) == RaceStatus.CALLED
            for r in special_house_races
        ]
        # Solid green once EVERY special House race in the state is decided
        # -- a single-date state (Texas, Florida) just as much as a real
        # multi-date one (New Jersey's NJ-11; California's CA-1/CA-14; a
        # fully-resolved Georgia once GA-13's own runoff is in) -- user-
        # directed standing rule (2026-08-22): one consistent green for
        # "done" regardless of how many real dates got it there, rather
        # than a single-date state quietly reading as a different shade
        # from a multi-date one for a distinction most people would never
        # consciously register. `bool(special_house_races)` guards a state
        # with no HOUSE_SPECIAL races at all -- `all([])` is vacuously True
        # in Python and would otherwise wrongly mark every such state
        # "completed". Striped green/orange, in contrast, only makes real
        # sense for a genuine multi-date mix (Georgia, today: GA-14 done,
        # GA-13's own runoff still 3 days out) -- a single-date state that
        # isn't done yet is already fully described by its ordinary
        # LIVE/UPCOMING color, nothing further to disclose.
        special_house_all_completed = bool(special_house_races) and all(special_house_statuses)
        special_house_partially_completed = (
            has_multi_date_special_house and any(special_house_statuses) and not special_house_all_completed
        )
        summaries[state.fips] = {
            "fips": state.fips,
            "abbr": state.abbr,
            "name": state.name,
            "status": overall,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "is_key_race": is_key_race,
            "has_pending_primary": has_pending_primary,
            "has_pending_runoff": has_pending_runoff,
            "has_completed_race_alongside_pending_runoff": has_completed_race_alongside_pending_runoff,
            "special_house_all_completed": special_house_all_completed,
            "special_house_partially_completed": special_house_partially_completed,
            "poll_close_split": calendar_service.split_disclosure(next_close_election_date, poll_closes),
        }
    if office_type in (OfficeType.SENATE, OfficeType.SENATE_SPECIAL, OfficeType.GOVERNOR):
        _attach_election_results(db, summaries, races_by_state, poll_closes_by_state, now)
    if office_type == OfficeType.GOVERNOR and db.info.get("election_year", 2026) > 2026:
        _attach_measure_only_states(db, summaries)
    return summaries


def _attach_measure_only_states(db: Session, summaries: dict[str, dict]) -> None:
    """A later cycle's U.S. map opens on the governorships: a state with no governor race but a ballot measure that year (Oklahoma, 2027) gets `ballot_measure_date`, so it can still be opened."""
    empty = [fips for fips, s in summaries.items() if s["status"] == "NO_DATA"]
    if not empty:
        return
    races = (db.query(Race).join(Office).options(joinedload(Race.office))
             .filter(Office.state_fips.in_(empty), Office.type == OfficeType.BALLOT_MEASURE).order_by(Race.election_date).all())
    for race in races:
        summaries[race.office.state_fips].setdefault("ballot_measure_date", race.election_date.isoformat())


def _attach_election_results(db: Session, summaries: dict[str, dict], races_by_state: dict[str, list[Race]], poll_closes_by_state: dict[str, list[PollClose]], now: datetime) -> None:
    """Adds the additive `election_result` block (election_night_summary) to each state's summary, in batch. Every existing property is untouched."""
    general = {fips: election_night_summary.displayed_general(races) for fips, races in races_by_state.items()}
    flat = [r for races in general.values() for r in races]
    by_race = election_night_summary.summaries_for(db, flat, lambda r: poll_closes_by_state.get(r.office.state_fips, []), now)
    for fips, races in general.items():
        if fips not in summaries or not races:
            continue
        combined = election_night_summary.combine([by_race[r.id] for r in races])
        if combined is not None:
            combined["election_year"] = races[0].election_date.year
            combined["election_type"] = "GENERAL"
            summaries[fips]["election_result"] = combined


# Where search engines send people from (the Google app on Android names itself instead of a web address).
_SEARCH_ENGINE_HOST = re.compile(r"^(?:[a-z0-9-]+\.)*(?:google|bing|duckduckgo|yahoo|ecosia)\.[a-z]{2,3}(?:\.[a-z]{2})?$|^com\.google\.android\.")
_TRACKING_PARAM = re.compile(r"^(?:utm_\w+|gclid|gbraid|wbraid|dclid|msclkid|fbclid|srsltid)$")


def _from_search_engine(request: Request) -> bool:
    try:
        host = urlsplit(request.headers.get("referer", "")).hostname or ""
    except ValueError:
        return False
    return bool(_SEARCH_ENGINE_HOST.match(host))


def _search_visitor_home(request: Request) -> str | None:
    """Where to send someone who clicked a search result that points inside the app ("/?year=2027"), or None.

    Those views are kept out of search results (base.html), but a search engine that listed one earlier goes on linking to it until it reads the site again,
    and its visitors would start on another year's map. Only they are moved: shared links, bookmarks and the app's own menus carry no search referrer."""
    if not any(not _TRACKING_PARAM.match(name) for name in request.query_params):
        return None
    if not _from_search_engine(request):
        return None
    kept = [(name, value) for name, value in request.query_params.multi_items() if _TRACKING_PARAM.match(name)]
    return "/" + ("?" + urlencode(kept) if kept else "")


@router.api_route("/", methods=["GET", "HEAD"])
def index(request: Request):
    home = _search_visitor_home(request)
    if home:
        return RedirectResponse(home, status_code=302, headers={"Cache-Control": "no-store", "Vary": "Referer"})
    return templates.TemplateResponse(
        request, "map.html", {"initial_state_fips": None, "state_name": None}
    )


_STATE_GEOMETRY_CACHE: dict[str, dict] | None = None


def state_geometries() -> dict[str, dict]:
    """Each state's geometry as a plain GeoJSON-geometry dict, keyed by
    FIPS — built once per process (state boundaries don't change during a
    server's lifetime) and reused on every request, rather than re-walking
    load_states()'s GeoDataFrame and rebuilding every state's
    __geo_interface__ dict from scratch each time. Measured this as the
    single largest per-request cost on /api/states.geojson (roughly
    300-500ms of a ~800-950ms warm request) before caching it — a state's
    geometry is identical across office types and across every request, so
    there's nothing to invalidate. Also called from app.main's startup
    hook to pay load_states()'s one-time ~2s shapefile-read cost during
    boot instead of on whichever user's click happens to be first.
    """
    global _STATE_GEOMETRY_CACHE
    if _STATE_GEOMETRY_CACHE is None:
        gdf = load_states()  # cached on disk after first call; not re-downloaded
        _STATE_GEOMETRY_CACHE = {row["STATEFP"]: _d3_winding(row["geometry"]) for _, row in gdf.iterrows()}
    return _STATE_GEOMETRY_CACHE


def _d3_winding(geometry) -> dict:
    """A shapely (Multi)Polygon as GeoJSON with the ring winding d3 draws correctly: every exterior ring clockwise, every hole counter-clockwise. A polygon wound the other way (a state with a
    few islands, e.g. Rhode Island, New Jersey, Maryland, Maine, can mix both after simplification and stitching) is read by d3 as "everything except this shape", which fills the whole map."""
    from shapely.geometry import MultiPolygon, Polygon, mapping
    from shapely.geometry.polygon import orient

    if isinstance(geometry, Polygon):
        return mapping(orient(geometry, sign=-1.0))
    if isinstance(geometry, MultiPolygon):
        return mapping(MultiPolygon([orient(part, sign=-1.0) for part in geometry.geoms]))
    return geometry.__geo_interface__


@router.get("/api/states/statuses.json")
def states_statuses(office_type: OfficeType = Query(...), db: Session = Depends(get_db)):
    """Just the per-state status/result summaries for one office, with no geometry: what an open national map re-reads when a result or call arrives (the same summaries /api/states.geojson
    carries in each feature's properties, keyed by state FIPS)."""
    states = db.query(State).all()
    summaries = _state_summaries(db, states, datetime.now(timezone.utc), office_type)
    return JSONResponse({"statuses": summaries}, headers={"Cache-Control": "no-cache"})


@router.get("/api/states.geojson")
def states_geojson(office_type: OfficeType | None = Query(default=None), db: Session = Depends(get_db)):
    states = db.query(State).all()
    if not states:
        raise HTTPException(
            status_code=503,
            detail="No state boundary data loaded yet. Run: python -m app.geo.load_boundaries",
        )

    now = datetime.now(timezone.utc)
    geometries = state_geometries()

    summaries = _state_summaries(db, states, now, office_type)

    # Computed unconditionally (not gated by office_type) — the Voter
    # Registration Map's national view is the only consumer today, but this is
    # cheap and orthogonal to the race-based summary above, so every state
    # just carries the flag regardless of which office is selected. One
    # grouped query instead of two separate ones (has_party_voter_data is a
    # strictly narrower condition than has_voter_registration_data, so both
    # come out of the same per-state aggregate in a single round trip).
    party_data_by_state = (
        db.query(
            County.state_fips,
            func.max(case((CountyVoterRegistration.dem_registered_voters.isnot(None), 1), else_=0)),
        )
        .join(CountyVoterRegistration, CountyVoterRegistration.county_fips == County.fips)
        .group_by(County.state_fips)
        .all()
    )
    states_with_voter_data = {row[0] for row in party_data_by_state}
    states_with_party_data = {row[0] for row in party_data_by_state if row[1]}
    for state in states:
        summaries[state.fips]["has_voter_registration_data"] = state.fips in states_with_voter_data
        summaries[state.fips]["has_party_voter_data"] = state.fips in states_with_party_data

    # Same idea for Demographic Maps -- see CountyEthnicity/
    # CountySocioeconomic. In practice this is true for nearly every state
    # (real ACS 5-Year Estimates cover almost every US county), unlike
    # voter registration's genuine per-state sourcing gaps, but the flag is
    # computed the same honest way regardless: from what's actually loaded,
    # never assumed.
    states_with_demographic_data = {
        row[0] for row in (
            db.query(County.state_fips)
            .join(CountyEthnicity, CountyEthnicity.county_fips == County.fips)
            .distinct()
            .all()
        )
    }
    for state in states:
        summaries[state.fips]["has_demographic_data"] = state.fips in states_with_demographic_data
        summaries[state.fips].update(early_vote_service.national_properties(state.abbr))

    features = []
    for state in states:
        geom = geometries.get(state.fips)
        if geom is None:
            continue
        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": summaries[state.fips],
        })

    return JSONResponse({"type": "FeatureCollection", "features": features})


@router.get("/state/{fips}")
def state_drilldown(request: Request, fips: str, db: Session = Depends(get_db)):
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    return templates.TemplateResponse(
        request,
        "map.html",
        {"initial_state_fips": fips, "state_name": state.name, "state_abbr": state.abbr},
    )


@router.get("/state/{fips}/district/{district_fips}")
def district_drilldown(request: Request, fips: str, district_fips: str, db: Session = Depends(get_db)):
    """Same page as /state/{fips} — a hard refresh/direct link on a House
    district URL. window.INITIAL_STATE_FIPS_FROM_PATH() reads the full path
    client-side (including the district segment) to resume there.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    return templates.TemplateResponse(
        request,
        "map.html",
        {"initial_state_fips": fips, "state_name": state.name, "state_abbr": state.abbr},
    )


_OFFICE_LABELS = {
    OfficeType.SENATE: "Senate",
    OfficeType.HOUSE: "House",
    OfficeType.HOUSE_SPECIAL: "House (Special)",
    OfficeType.SENATE_SPECIAL: "Senate",      # a later cycle's Senate vacancy (Minnesota 2027) reads as the Senate election it is (owner, 2026-12-22)
    OfficeType.GOVERNOR: "Governor",
    OfficeType.ATTORNEY_GENERAL: "Attorney General",
    OfficeType.SECRETARY_OF_STATE: "Secretary of State",
    OfficeType.LIEUTENANT_GOVERNOR: "Lieutenant Governor",
    OfficeType.STATE_HOUSE: "State House",
    OfficeType.STATE_LEG_LOWER: "State House / Assembly",
    OfficeType.STATE_LEG_UPPER: "State Senate / Legislature",
}


def _office_label(office: Office) -> str:
    # DC has no Governor -- its real chief-executive race is the Mayor of
    # the District of Columbia, modeled on the same GOVERNOR office slot
    # (same statewide-only, no-lieutenant-governor shape) purely so it
    # surfaces under the existing "Governor" office-toggle button rather
    # than needing its own new office type/UI wired in from scratch. Only
    # the display label changes; nothing else about GOVERNOR handling is
    # DC-specific.
    if office.state_fips in MAYOR_FIPS and office.type == OfficeType.GOVERNOR:      # D.C., and the cities held like a state (app/services/local_places.py)
        return "Mayor"
    label = _OFFICE_LABELS.get(office.type, office.type.value.replace("_", " ").title())
    if office.district:
        label = f"{label} District {office.district}"
    return label


# The marquee "key race" flag, a Senate seat's class and special-election note, and the party that held a seat are facts about the races of 2026, kept on the
# Office row (one row per state and office, shared by every cycle). A later cycle must not inherit them; its Senate classes come from its own data file.
OFFICE_FACTS_YEAR = 2026
LATER_SENATE_FILES = {2028: "us_senate_2028.json"}     # ingestion/build_us_2028.py
_later_senate_cache: dict[int, tuple[int, dict]] = {}


def _cycle_year(db: Session) -> int:
    return db.info.get("election_year", OFFICE_FACTS_YEAR)


def _key_race(db: Session, office: Office | None) -> bool:
    return bool(office is not None and office.is_key_race and _cycle_year(db) <= OFFICE_FACTS_YEAR)


def _later_senate(year: int) -> dict:
    """{state abbr: {class, special, source_url}} of a later cycle's Senate races ({} for a year without a file)."""
    name = LATER_SENATE_FILES.get(year)
    if not name:
        return {}
    path = Path(__file__).resolve().parent.parent / "static" / "data" / name
    try:
        stamp = path.stat().st_mtime_ns
        if _later_senate_cache.get(year, (None, None))[0] != stamp:
            _later_senate_cache[year] = (stamp, json.loads(path.read_text(encoding="utf-8"))["states"])
        return _later_senate_cache[year][1]
    except (OSError, ValueError, KeyError):
        logger.exception("Senate classes for %s are unavailable", year)
        return {}


def _senate_cycle(db: Session, office: Office) -> tuple[str | None, bool]:
    """(class, is a special election) of this office's race in the cycle being shown."""
    if _cycle_year(db) <= OFFICE_FACTS_YEAR:
        return office.senate_class, bool(office.is_special_election)
    seat = _later_senate(_cycle_year(db)).get(office.state.abbr) if office.type == OfficeType.SENATE else None
    return (seat["class"], bool(seat["special"])) if seat else (None, False)


def senate_election_title(office: Office, year: int = 2026) -> str | None:
    """"2026 Virginia Class II Senate Election" / "2026 Ohio Class III Special
    Senate Election" -- None for a non-Senate office or one with no class loaded."""
    if office.type != OfficeType.SENATE or not office.senate_class:
        return None
    special = "Special " if office.is_special_election else ""
    return f"{year} {office.state.name} Class {office.senate_class} {special}Senate Election"


@router.get("/api/senate-info")
def senate_info(db: Session = Depends(get_db)):
    """Per-state Senate class / special-election flag / sourced background note
    (ingestion/senate_classes.csv), keyed by state FIPS. A later cycle answers with its own seats (its data file; no 2026 background note)."""
    year = _cycle_year(db)
    if year > OFFICE_FACTS_YEAR:
        seats = _later_senate(year)
        return {
            s.fips: {"class": seats[s.abbr]["class"], "special": seats[s.abbr]["special"],
                     "title": f"{year} {s.name} Class {seats[s.abbr]['class']} Senate Election",      # never "Special": 2028's Tennessee seat is just a Senate election (owner, 2026-12-22)
                     "background": None, "source_url": seats[s.abbr].get("source_url")}
            for s in db.query(State).all() if s.abbr in seats
        }
    offices = (
        db.query(Office)
        .options(joinedload(Office.state))
        .filter(Office.type == OfficeType.SENATE, Office.senate_class.isnot(None))
        .all()
    )
    return {
        o.state_fips: {
            "class": o.senate_class,
            "special": o.is_special_election,
            "title": senate_election_title(o),
            "background": o.election_background,
            "source_url": o.election_background_url,
        }
        for o in offices
    }


@router.get("/api/state/{fips}/seat-years")
def seat_years(fips: str, db: Session = Depends(get_db)):
    """The years a state's seats can be switched between by the sidebar's Year buttons (answered the same whichever cycle the map shows).

    senate: [{year, special, label}] only for a seat whose 2026 election was a special election and which is up again in 2028 (Ohio and Florida: the same Class III seat), else null --
    the 2026 and 2028 Senate races of every other state are different seats. house.specials: the districts (state FIPS + 2-digit district, as the district map names them) that held a
    special election in 2026 besides their regular one; every House district is up in both 2026 and 2028."""
    if not re.fullmatch(r"[0-9]{2}", fips):
        raise HTTPException(status_code=404, detail="Unknown state")
    from sqlalchemy import text

    state = db.query(State).filter(State.fips == fips).first()
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state")
    senate = None
    later = _later_senate(2028).get(state.abbr)
    row = db.execute(text(
        "select o.senate_class from offices o where o.state_fips = :fips and o.type = 'SENATE' and o.is_special_election = 1 and o.senate_class is not null "
        "and exists (select 1 from races r where r.office_id = o.id and r.election_date >= '2026-01-01' and r.election_date < '2027-01-01') "
        "and exists (select 1 from races r where r.office_id = o.id and r.election_date >= '2028-01-01' and r.election_date < '2029-01-01')"), {"fips": fips}).first()
    if row and later and later.get("class") == row[0] and not later.get("special"):
        senate = [{"year": 2026, "special": True, "label": "2026 Special"}, {"year": 2028, "special": False, "label": "2028"}]
    specials = sorted({f"{fips}{str(d).zfill(2)}" for (d,) in db.execute(text(
        "select o.district from offices o where o.state_fips = :fips and o.type = 'HOUSE_SPECIAL' and o.district is not null "
        "and exists (select 1 from races r where r.office_id = o.id and r.election_date >= '2026-01-01' and r.election_date < '2027-01-01')"), {"fips": fips})})
    return {"senate": senate, "house": {"specials": specials}}


_ELECTION_TYPE_ORDER = ["Primary", "General"]
_OFFICE_GROUP_ORDER = [
    "Senate", "House", "House (Special)", "Governor", "Mayor",
    "Attorney General", "Secretary of State", "Lieutenant Governor", "State House", "State House / Assembly", "State Senate / Legislature", "Ballot Measures",
]


def _poll_office_label(office: Office) -> str:
    """The name a polling card/page shows for a race's office: a ballot measure is its number plus its own title ("Proposition 40: One-Time Wealth Tax on Billionaires"), not
    "Ballot Measure District ..." (its district column holds the measure's number)."""
    if office.type == OfficeType.BALLOT_MEASURE:
        return f"{office.district}: {office.title}" if office.district and office.title else (office.title or office.district or "Ballot measure")
    return _office_label(office)


def _is_city_mayor(office: Office) -> bool:
    """A city's mayor is filed under the GOVERNOR office type (app/services/local_places.py) but is listed and filtered on its own."""
    return office.type == OfficeType.GOVERNOR and office.state_fips in LOCAL_PLACE_FIPS


def _city_round(db: Session, race: Race) -> str | None:
    """"First Round" or "Runoff" for a city mayor's race held in two rounds (an officially nonpartisan office: its first round is not a party primary); None otherwise."""
    if not _is_city_mayor(race.office):
        return None
    if race.election_type == ElectionType.PRIMARY:
        return "First Round"
    first = db.query(Race.id).filter(Race.office_id == race.office_id, Race.election_type == ElectionType.PRIMARY).first()
    return "Runoff" if first else None


def _poll_office_group(office: Office) -> str:
    if _is_city_mayor(office):
        return "Mayor"
    return "Ballot Measures" if office.type == OfficeType.BALLOT_MEASURE else _OFFICE_LABELS.get(office.type, office.type.value.replace("_", " ").title())


def _office_group_sort_key(label: str) -> tuple[int, str]:
    if label in _OFFICE_GROUP_ORDER:
        return (_OFFICE_GROUP_ORDER.index(label), label)
    return (len(_OFFICE_GROUP_ORDER), label)


def _france_candidates() -> dict[str, dict]:
    """Declared 2027 candidates by name (ingestion/build_france_candidates.py): {party, color, photo}."""
    data = _load_static_json("france_candidates.json") or {}
    return {c["name"]: c for c in data.get("candidates", [])}


def _france_polls_sections() -> list[dict]:
    """/polls?country=FRA cards: the first round only (no hypothetical runoff polling is shown), built from france_polls.json (see
    ingestion/build_france_polls.py) -- France has no Race rows, same as Brazil."""
    data = _load_static_json("france_polls.json")
    if data is None:
        return []
    people = _france_candidates()
    election_dates = (data.get("meta") or {}).get("electionDates") or {}
    r1 = date.fromisoformat(election_dates.get("round1", "2027-04-11"))

    def person(name):
        return {"name": name, "photo_url": (people.get(name) or {}).get("photo")}

    entries = []
    fr = data.get("firstRound", {})
    if fr.get("polls"):
        averaged = fr.get("averaged", [])
        entries.append({
            "state_name": "France", "office_label": "President — Round 1", "party": None, "election_date": r1,
            "top_candidates": [person(a["candidate"]) for a in averaged[:2]],
            "other_candidates": [a["candidate"] for a in averaged[2:]],
            "href": "/polls/france/round1",
        })
    if not entries:
        return []
    return [{"election_type": "Presidential", "office_groups": [{"office_group": "President", "entries": entries}]}]


ELSALVADOR_ELECTION_DATE = date(2027, 2, 28)   # presidential, legislative and municipal elections on the same day


def _elsalvador_candidates() -> list[dict]:
    """Nominated 2027 presidential candidates (ingestion/build_elsalvador_candidates.py)."""
    return (_load_static_json("elsalvador_candidates.json") or {}).get("candidates", [])


def _elsalvador_polls_sections() -> list[dict]:
    """/polls?country=SLV cards: one for the presidential election and one for the legislative election, from
    elsalvador_polls.json (ingestion/build_elsalvador_polls.py) -- El Salvador has no Race rows, same as Italy."""
    data = _load_static_json("elsalvador_polls.json")
    if data is None:
        return []
    groups = []
    for key, label, group, slug in (("president", "President", "President", "president"),
                                    ("legislative", "Legislative Assembly", "Legislative Assembly", "legislative")):
        block = data.get(key) or {}
        if not block.get("polls"):
            continue
        averaged = block.get("averaged", [])
        groups.append({"election_type": "Presidential" if key == "president" else "Legislative", "office_groups": [{
            "office_group": group, "entries": [{
                "state_name": "El Salvador", "office_label": label, "party": None,
                "election_date": ELSALVADOR_ELECTION_DATE,
                "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
                "other_candidates": [a["party"] for a in averaged[2:]],
                "href": f"/polls/elsalvador/{slug}",
            }]}]})
    return groups


BULGARIA_PRESIDENTIAL_DATE = date(2026, 10, 25)   # first round; a runoff, if needed, is on 1 November


def _bulgaria_polls_sections() -> list[dict]:
    """/polls?country=BGR card for the presidential election, from bulgaria_polls.json (ingestion/build_bulgaria_president.py) --
    Bulgaria has no Race rows, same as Italy and El Salvador."""
    block = (_load_static_json("bulgaria_polls.json") or {}).get("president") or {}
    if not block.get("polls"):
        return []
    averaged = block.get("averaged", [])
    return [{"election_type": "Presidential", "office_groups": [{"office_group": "President", "entries": [{
        "state_name": "Bulgaria", "office_label": "President", "party": None, "election_date": BULGARIA_PRESIDENTIAL_DATE,
        "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
        "other_candidates": [a["party"] for a in averaged[2:]],
        "href": "/polls/bulgaria/president",
    }]}]}]


def _brazil_israel_polls_sections(country: str) -> list[dict]:
    """Real Brazil/Israel polling cards for /polls?country=BRA|ISR -- same
    "click Polls, see a race card, click through for the real numbers"
    pattern as the US listing above, just built from each country's own
    static-JSON polling file (see ingestion/build_brazil_polls.py /
    build_israel_polls.py) instead of the US-specific Poll/Race SQL model,
    since neither country has a real equivalent of a Race row (see
    brazil_client.py's own module docstring for why). Real, sourced
    candidate/party photos aren't wired in on this side yet (this app's
    own Candidate.photo_url convention has no Brazilian/Israeli
    equivalent) -- every card here falls back to the same generic
    placeholder avatar the frontend already uses for a US candidate with
    no real photo, rather than a broken image.
    """
    if country == "BRA":
        data = _load_static_json("brazil_polls.json")
        if data is None:
            return []
        entries = []
        fr = data.get("firstRound", {})
        if fr.get("polls"):
            averaged = fr.get("averaged", [])
            top = averaged[:2]
            other = [BRAZIL_CANDIDATE_FULL_NAMES.get(a["candidate"], a["candidate"]) for a in averaged[2:]]
            entries.append({
                "state_name": "Brazil", "office_label": "President — Round 1",
                "party": None, "election_date": date(2026, 10, 4),
                "top_candidates": [
                    {"name": BRAZIL_CANDIDATE_FULL_NAMES.get(a["candidate"], a["candidate"]), "photo_url": BRAZIL_CANDIDATE_PHOTOS.get(a["candidate"])}
                    for a in top
                ],
                "other_candidates": other,
                "href": "/polls/brazil/round1",
            })
        for opponent_key, matchup in data.get("secondRound", {}).items():
            if not matchup.get("polls"):
                continue
            opponent_name = BRAZIL_CANDIDATE_FULL_NAMES.get(opponent_key, opponent_key)
            entries.append({
                "state_name": "Brazil", "office_label": f"President — Round 2: Lula vs. {opponent_name}",
                "party": None, "election_date": date(2026, 10, 25),
                "top_candidates": [
                    {"name": BRAZIL_CANDIDATE_FULL_NAMES.get("Lula"), "photo_url": BRAZIL_CANDIDATE_PHOTOS.get("Lula")},
                    {"name": opponent_name, "photo_url": BRAZIL_CANDIDATE_PHOTOS.get(opponent_key)},
                ],
                "other_candidates": [],
                "href": f"/polls/brazil/round2/{opponent_key}",
            })
        if not entries:
            return []
        return [{"election_type": "Presidential", "office_groups": [{"office_group": "President", "entries": entries}]}]

    if country == "FRA":
        return _france_polls_sections()

    if country == "SLV":
        return _elsalvador_polls_sections()

    if country == "BGR":
        return _bulgaria_polls_sections()

    if country == "ITA":
        data = _load_static_json("italy_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Italy", "office_label": "General Election — Chamber & Senate",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/italy",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "General Election", "entries": entries}]}]

    if country == "POL":
        data = _load_static_json("poland_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Poland", "office_label": "Parliamentary Election — Sejm & Senate",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/poland",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "Parliamentary Election", "entries": entries}]}]

    if country == "EST":
        data = _load_static_json("estonia_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Estonia", "office_label": "Parliamentary Election — Riigikogu",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/estonia",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "Parliamentary Election", "entries": entries}]}]

    president = _polled_president(country) if country else None
    if president is not None:
        data = _load_static_json(f"com_{president['key']}_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": president["country"], "office_label": "Presidential Election",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": f"/polls/president/{president['key']}",
        }]
        return [{"election_type": "Presidential", "office_groups": [{"office_group": "Presidential Election", "entries": entries}]}]

    leg = _polled_legislature(country) if country else None
    if leg is not None:
        data = _load_static_json(f"leg_{leg['key']}_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": leg["country"], "office_label": f"{leg['title']} — {leg['chamber']}",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": f"/polls/legislature/{leg['key']}",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": leg["title"], "entries": entries}]}]

    if country == "SVK":
        data = _load_static_json("slovakia_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Slovakia", "office_label": "Parliamentary Election — National Council",
            "party": None, "election_date": None,
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/slovakia",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "Parliamentary Election", "entries": entries}]}]

    if country == "ISR":
        data = _load_static_json("israel_polls.json")
        if data is None or not (data.get("polls") or data.get("seatPolls")):
            return []
        averaged = [{"party": a["party"], "photo": a.get("photo")} for a in data["seatAveraged"]] if data.get("seatPolls") else data.get("averaged", [])
        entries = [{
            "state_name": "Israel", "office_label": "Knesset Election",
            "party": None, "election_date": date(2026, 10, 27),
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/israel",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "Knesset", "entries": entries}]}]

    if country == "NZL":
        data = _load_static_json("nz_election_results.json")
        if data is None or not data.get("partyVote", {}).get("polls"):
            return []
        party_vote = data["partyVote"]
        averaged = sorted(
            (p for p in party_vote["parties"] if p["pollingAvgPct"] is not None),
            key=lambda p: -p["pollingAvgPct"],
        )
        entries = [{
            "state_name": "New Zealand", "office_label": "Party Vote",
            "party": None, "election_date": date.fromisoformat(data["electionDate"]),
            "top_candidates": [{"name": p["name"], "photo_url": p.get("photo")} for p in averaged[:2]],
            "other_candidates": [p["name"] for p in averaged[2:]],
            "href": "/polls/nz",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "General Election", "entries": entries}]}]

    if country == "ESP":
        data = _load_static_json("spain_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Spain", "office_label": "Congress of Deputies",
            "party": None, "election_date": date(2026, 11, 29),
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/spain",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "General Election", "entries": entries}]}]

    if country == "SRB":
        sections = []
        for filename, election_type, group, office, day, href in (
            ("serbia_presidential_polls.json", "Presidential", "President", "President", date(2026, 12, 27), "/polls/serbia/president"),
            ("serbia_polls.json", "Legislative", "Parliamentary Election", "National Assembly", date(2026, 10, 25), "/polls/serbia"),
        ):
            data = _load_static_json(filename)
            if data is None or not data.get("polls"):
                continue
            averaged = data.get("averaged", [])
            sections.append({"election_type": election_type, "office_groups": [{"office_group": group, "entries": [{
                "state_name": "Serbia", "office_label": office, "party": None, "election_date": day,
                "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
                "other_candidates": [a["party"] for a in averaged[2:]],
                "href": href,
            }]}]})
        return sections

    if country == "GMB":
        data = _load_static_json("gambia_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        return [{"election_type": "Presidential", "office_groups": [{"office_group": "President", "entries": [{
            "state_name": "The Gambia", "office_label": "President", "party": None, "election_date": date(2026, 12, 5),
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/gambia",
        }]}]}]

    if country == "AUS":
        data = _load_static_json("australia_polls.json")
        if data is None or not data.get("polls"):
            return []
        averaged = data.get("averaged", [])
        entries = [{
            "state_name": "Victoria", "office_label": "Legislative Assembly",
            "party": None, "election_date": date(2026, 11, 28),
            "top_candidates": [{"name": a["party"], "photo_url": a.get("photo")} for a in averaged[:2]],
            "other_candidates": [a["party"] for a in averaged[2:]],
            "href": "/polls/australia",
        }]
        return [{"election_type": "Legislative", "office_groups": [{"office_group": "Victorian State Election", "entries": entries}]}]

    return []


@router.get("/settings")
def settings_page(request: Request):
    """The Settings page, opened from the gear menu: Appearance (light or dark, kept in the browser)."""
    return templates.TemplateResponse(request, "settings.html", {})


templates.env.globals["dark_theme_version"] = dark_theme.version


@router.get("/theme-dark.css")
def dark_theme_stylesheet():
    """The dark mode rules, derived from the light stylesheets (app/services/dark_theme.py). The page's link carries their version."""
    return Response(dark_theme.stylesheet(dark_theme.version()), media_type="text/css", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/faq")
def faq_page(request: Request):
    """The FAQ page (titled "FAQ", with a back arrow and the link to the Datasheet PDF).

    It is not a search result (base.html; owner, 2026-12-13: searching the site's name opened it). Someone who clicks a listing a search engine still holds goes to the main screen."""
    if _from_search_engine(request):
        return RedirectResponse("/", status_code=302, headers={"Cache-Control": "no-store", "Vary": "Referer"})
    return templates.TemplateResponse(request, "faq.html", {})


@router.get("/faq/datasheet")
def datasheet_page(request: Request):
    """The Datasheet PDF viewer: back arrow to the FAQ, a download link, the PDF embedded."""
    from app.services import datasheet_pdf

    path = datasheet_pdf.OUTPUT
    info = {"available": path.exists()}
    if path.exists():
        stat = path.stat()
        info["size_mb"] = f"{stat.st_size / 1_000_000:.1f}"
        info["built_at"] = datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime("%B %d, %Y %H:%M UTC")
    return templates.TemplateResponse(request, "datasheet.html", info)


@router.get("/datasheet.pdf")
def datasheet_pdf_file(download: int = 0):
    """The compiled Datasheet PDF (rebuilt periodically, see app/services/datasheet_updater.py)."""
    from fastapi.responses import FileResponse

    from app.services import datasheet_pdf

    if not datasheet_pdf.OUTPUT.exists():
        raise HTTPException(status_code=503, detail="The datasheet is still being compiled; try again in a few minutes.")
    disposition = "attachment" if download else "inline"
    return FileResponse(
        datasheet_pdf.OUTPUT, media_type="application/pdf",
        # noindex: a long document under the site's name would otherwise take the home page's place in search results, as the FAQ did.
        headers={"Content-Disposition": f'{disposition}; filename="The_Election_Terminal_Datasheet.pdf"', "X-Robots-Tag": "noindex"},
    )


US_POLL_YEARS = (2026, 2027, 2028)       # the U.S. polls pages, one per cycle (the Year menu on the page); Poll Grading is one cumulative database and is not split by year


def _poll_year(request: Request) -> int:
    year = request.query_params.get("year")
    return int(year) if year in {str(y) for y in US_POLL_YEARS} else US_POLL_YEARS[0]


def _calendar_poll_groups(db: Session, year: int) -> list[str]:
    """The contests on a later cycle's calendar, as the polls page names them -- what a poll could be added for. The presidential election of 2028 has no race rows yet."""
    offices = db.query(Office).join(Race, Race.office_id == Office.id).distinct().all()
    labels = sorted({_poll_office_group(office) for office in offices}, key=_office_group_sort_key)
    return (["President"] if year == 2028 else []) + labels


@router.get("/polls")
def polls_page(request: Request, db: Session = Depends(get_db)):
    """A flat, map-free list of every race this app has real polling data
    for (plus the national generic ballot) -- a directory/index page, not
    a data view. Deliberately shows no poll numbers itself; each entry
    just links through to that race's existing map/results page, where the
    real polling trend chart already lives (see renderPollingTrendChart in
    map_app.js).

    Grouped Primary vs General first (Primary races are their own distinct
    contests, not a subset of General ones), then by office type within
    each -- Senate/House/Governor before the less common statewide offices,
    matching the same ordering as the Election Maps nav dropdown.

    Israel/Brazil (see enterIsraelFromWorld/enterBrazilFromWorld in
    map_app.js) link here with a real ?country=ISR/BRA now that the Polls
    button is reachable from those countries too -- neither is part of
    this app's US-specific Poll/Race model, so that request renders this
    same card-listing template with each country's own real, sourced
    cards instead (see _brazil_israel_polls_sections), built from that
    country's own static-JSON polling file rather than this function's
    own US-only SQL query below. No state/office filter bar for either
    (filter_states/filter_offices empty) -- a single country's own small
    card list has nothing real to filter by.
    """
    country = request.query_params.get("country")
    if country and country != "US":
        sections = _brazil_israel_polls_sections(country)
        leg = _polled_legislature(country)
        return templates.TemplateResponse(
            request, "polls.html",
            {"sections": sections, "filter_states": [], "filter_offices": [], "poll_country": leg["iso3"] if leg else country},
        )
    year = _poll_year(request)
    db.info["election_year"] = year                      # every race below is read in that cycle only
    race_ids = [row[0] for row in db.query(Poll.race_id).distinct().all()]
    races = (
        db.query(Race)
        .options(joinedload(Race.office), joinedload(Race.candidates))
        .filter(Race.id.in_(race_ids))
        .all()
    )
    states_by_fips = {s.fips: s for s in db.query(State).all()}

    entries = []
    polling_by_race = polling_service.average_polling_many(db, races)
    for r in races:
        state = states_by_fips.get(r.office.state_fips)
        # "Major candidates" = the two candidates actually leading in this
        # race's own polls (real, computed, sourced -- the same averaging
        # used everywhere else polling shows up, see polling_service), not
        # a guess at who's "important". A blanket/nonpartisan primary with
        # a dozen-plus filed candidates (e.g. Alaska's Senate primary) still
        # reduces to a meaningful top two this way, same as an ordinary
        # D-vs-R general.
        polling = polling_by_race.get(r.id)
        top_candidates = polling["averaged"][:2] if polling else []
        active = [c for c in r.candidates if not c.withdrawn]
        if not top_candidates:
            # This race has a real Poll row (it's why it's on this page at
            # all) but no PollResponse rows resolved to it -- a candidate-
            # name mismatch from ingestion, not a genuine "nobody's polled
            # this" case (see SC's Senate REP primary, poll ids 26/27:
            # created with real sample_size/pollster/etc. but zero matched
            # responses). Rather than show a blank card, fall back to the
            # race's actual roster so it's never empty -- just without a
            # polling-derived ranking behind who's shown first.
            ordered_active = sorted(active, key=lambda c: _relevance_sort_key(c, (not c.incumbent, c.name)))
            top_candidates = [{"name": c.name, "party": c.party, "photo_url": _versioned_photo_url(c.photo_url)} for c in ordered_active[:2]]
        # "Other candidates" is the REST OF THE REAL BALLOT, not just
        # whoever else happened to also get individually polled -- Alaska's
        # 16-candidate Senate primary only has poll numbers for the top 2
        # (Sullivan/Peltola); the other 14 are still real, filed candidates
        # and belong in this list too, not silently dropped for lacking
        # their own polling number.
        top_names = {tc["name"] for tc in top_candidates}
        other_candidates = [c.name for c in active if c.name not in top_names]
        city_round = _city_round(db, r)
        entries.append({
            "race_id": r.id,
            "state_fips": r.office.state_fips,
            "state_name": state.name if state else r.office.state_fips,
            "office_label": f"{_poll_office_label(r.office)} {city_round}" if city_round else _poll_office_label(r.office),
            "office_group": _poll_office_group(r.office),
            "office_type": "MAYOR" if _is_city_mayor(r.office) else r.office.type.value,
            "election_type": "General" if _is_city_mayor(r.office) else r.election_type.value.title(),       # a city's rounds are not party primaries
            # A runoff primary is still grouped under the same "Primary"
            # section (it IS one -- just a later, narrower-field round of
            # the same real primary, see Race.is_runoff's own model
            # comment), but stays visually distinct on its own card here
            # -- previously identical-looking to the regular primary card
            # for the same office/party/state (confirmed live, South
            # Carolina's real Senate special: race 1919's regular 11 Aug
            # primary and race 1923's own 25 Aug runoff would otherwise
            # both just read "South Carolina — Senate (REP)").
            "is_runoff": r.is_runoff,
            "party": r.party,
            "election_date": r.election_date,
            "top_candidates": top_candidates,
            "other_candidates": other_candidates,
            "href": f"/polls/{r.id}",
        })
    entries.sort(key=lambda e: (e["state_name"], e["office_label"]))

    # The generic ballot and the topic series are 2026's national polls: a later cycle's page shows only polls of its own races.
    has_generic_ballot = year == US_POLL_YEARS[0] and db.query(GenericBallotPoll).first() is not None
    generic_ballot_top = polling_service.average_generic_ballot(db) if has_generic_ballot else None
    generic_ballot_candidates = generic_ballot_top["averaged"][:2] if generic_ballot_top else []

    sections = []
    for election_type in _ELECTION_TYPE_ORDER:
        type_entries = [e for e in entries if e["election_type"] == election_type]
        group_labels = sorted({e["office_group"] for e in type_entries}, key=_office_group_sort_key)
        office_groups = [
            {"office_group": label, "entries": [e for e in type_entries if e["office_group"] == label]}
            for label in group_labels
        ]
        if office_groups:
            sections.append({"election_type": election_type, "office_groups": office_groups})

    # Misc. -- anything polled that isn't itself a specific state race's
    # primary or general contest: the generic ballot (a national "which
    # party" question, not tied to any one race/office) and any TopicPoll
    # series (presidential approval, an organization's favorability among a
    # named subgroup, etc) that has real data loaded. Each is its own
    # single-card group, same treatment as Generic Ballot already had.
    misc_groups = []
    if has_generic_ballot:
        misc_groups.append({
            "office_group": "Generic Ballot",
            "entries": None,
            "single_card": {"href": "/polls/generic-ballot", "title": "Generic Congressional Ballot", "candidates": generic_ballot_candidates},
        })
    topics = polling_service.average_topic_polls(db, list(TOPIC_LABELS)) if year == US_POLL_YEARS[0] else {}
    for topic, label in (TOPIC_LABELS.items() if topics else ()):
        result = topics[topic]
        if result is None:
            continue
        misc_groups.append({
            "office_group": label,
            "entries": None,
            "single_card": {"href": f"/polls/topic/{topic}", "title": label, "candidates": result["averaged"][:2]},
        })
    if misc_groups:
        sections.append({"election_type": "Misc.", "office_groups": misc_groups})

    # Real options for the top-of-page filter bar (see polls.html/
    # renderPollsFilterBar in map_app.js) -- derived from this exact same
    # real `entries` list, never a hardcoded state/office roster, so a
    # dropdown never offers a choice with zero real cards behind it and
    # never goes stale as new races/offices get real polling data.
    filter_states = sorted(
        {(e["state_fips"], e["state_name"]) for e in entries}, key=lambda pair: pair[1]
    )
    filter_offices = sorted(
        {(e["office_type"], e["office_group"]) for e in entries},
        key=lambda pair: _office_group_sort_key(pair[1]),
    )

    return templates.TemplateResponse(
        request, "polls.html", {"sections": sections, "filter_states": filter_states, "filter_offices": filter_offices, "poll_year": year,
                                "calendar_groups": [] if sections or year == US_POLL_YEARS[0] else _calendar_poll_groups(db, year)}
    )


@router.get("/polls/generic-ballot")
def generic_ballot_polling_page(request: Request):
    """Same detail page as /polls/{race_id}, for the one polling card that
    isn't backed by a real Race row -- pulls from /api/generic-ballot/polling
    instead of /api/state/{fips}/race/{id}/polling client-side (see
    race_polling.js), everything else about the page is identical.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Generic Congressional Ballot", "is_generic_ballot": True,
            "state_fips": None, "race_id": None, "topic": None,
        },
    )


@router.get("/polls/topic/{topic}")
def topic_poll_page(request: Request, topic: str):
    """Same detail page as /polls/{race_id} and /polls/generic-ballot, for a
    non-race polling topic (presidential approval, etc) -- pulls from
    /api/topic-poll/{topic}/polling client-side.
    """
    if topic not in TOPIC_LABELS:
        raise HTTPException(status_code=404, detail="Unknown poll topic")
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": TOPIC_LABELS[topic], "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": topic,
        },
    )


@router.get("/polls/brazil/round1")
def brazil_polling_round1_page(request: Request):
    """Same detail-page shell as /polls/{race_id}, pointed at
    /api/brazil/polling/round1 instead (see that endpoint's own
    docstring) -- Brazil isn't part of this app's US-specific Poll/Race
    model, so this and the two routes below are this country's own
    equivalent of a /polls/{race_id} link, reached from its own real
    card on the /polls?country=BRA listing.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Brazil — President (Round 1)", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "BRA", "country_api_url": "/api/brazil/polling/round1", "back_href": "/polls?country=BRA",
            "kalshi_api_url": "/api/brazil/kalshi-odds", "kalshi_history_url": "/api/brazil/kalshi-odds-history",
        },
    )


@router.get("/polls/brazil/round2/{opponent}")
def brazil_polling_round2_page(request: Request, opponent: str):
    """Same shell as brazil_polling_round1_page above, for one real
    hypothetical Round 2 (runoff) matchup -- see /api/brazil/polling/
    round2/{opponent}'s own docstring.
    """
    if opponent not in BRAZIL_CANDIDATE_FULL_NAMES:
        raise HTTPException(status_code=404, detail="Unknown Brazil Round 2 matchup")
    opponent_name = BRAZIL_CANDIDATE_FULL_NAMES[opponent]
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": f"Brazil — President (Round 2: Lula vs. {opponent_name})", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "BRA", "country_api_url": f"/api/brazil/polling/round2/{opponent}", "back_href": "/polls?country=BRA",
            "kalshi_api_url": "/api/brazil/kalshi-odds", "kalshi_history_url": "/api/brazil/kalshi-odds-history",
        },
    )


@router.get("/polls/france/round1")
def france_polling_round1_page(request: Request):
    """Same detail-page shell as Brazil's, for France's 2027 presidential election (first round)."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "France — President (Round 1)", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "FRA", "country_api_url": "/api/france/polling/round1", "back_href": "/polls?country=FRA",
            "kalshi_api_url": "/api/france/kalshi-odds", "kalshi_history_url": "/api/france/kalshi-odds-history",
        },
    )


@router.get("/polls/israel")
def israel_polling_page(request: Request):
    """Same shell as brazil_polling_round1_page above, for Israel's 2026
    Knesset election -- see /api/israel/polling's own docstring.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Israel — Knesset Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "ISR", "country_api_url": "/api/israel/polling", "back_href": "/polls?country=ISR",
        },
    )


@router.get("/polls/nz")
def nz_polling_page(request: Request):
    """Same shell as brazil_polling_round1_page above, for New Zealand's
    2026 general election -- see /api/nz/polling's own docstring.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "New Zealand — Party Vote", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "NZL", "country_api_url": "/api/nz/polling", "back_href": "/polls?country=NZL",
        },
    )


@router.get("/polls/spain")
def spain_polling_page(request: Request):
    """Same shell as brazil_polling_round1_page above, for Spain's 2026
    general election -- see /api/spain/polling's own docstring.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Spain — General Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "ESP", "country_api_url": "/api/spain/polling", "back_href": "/polls?country=ESP",
        },
    )


@router.get("/polls/bulgaria/president")
def bulgaria_polling_page(request: Request):
    """Same shell as elsalvador_polling_page, for Bulgaria's 25 October 2026 presidential election."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Bulgaria — President", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "BGR", "country_api_url": "/api/bulgaria/polling/president", "back_href": "/polls?country=BGR",
        },
    )


@router.get("/polls/elsalvador/{office}")
def elsalvador_polling_page(request: Request, office: str):
    """Same shell as italy_polling_page below, for El Salvador's 2027 presidential / legislative elections."""
    if office not in ("president", "legislative"):
        raise HTTPException(status_code=404)
    title = "President" if office == "president" else "Legislative Assembly"
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": f"El Salvador — {title}", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "SLV", "country_api_url": f"/api/elsalvador/polling/{office}", "back_href": "/polls?country=SLV",
        },
    )


@router.get("/polls/italy")
def italy_polling_page(request: Request):
    """Same shell as spain_polling_page above, for Italy's next general election -- see /api/italy/polling."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Italy — General Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "ITA", "country_api_url": "/api/italy/polling", "back_href": "/polls?country=ITA",
        },
    )


@router.get("/polls/poland")
def poland_polling_page(request: Request):
    """Same shell as italy_polling_page above, for Poland's next parliamentary election -- see /api/poland/polling."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Poland — Parliamentary Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "POL", "country_api_url": "/api/poland/polling", "back_href": "/polls?country=POL",
        },
    )


@router.get("/polls/estonia")
def estonia_polling_page(request: Request):
    """Same shell as italy_polling_page above, for Estonia's next parliamentary election -- see /api/estonia/polling."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Estonia — Parliamentary Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "EST", "country_api_url": "/api/estonia/polling", "back_href": "/polls?country=EST",
        },
    )


@router.get("/polls/legislature/{key}")
def legislature_polling_page(request: Request, key: str):
    """Polling page for an upcoming legislative election with Wikipedia polling (legislature_polling_client.PAGES) -- see /api/legislature/{key}/polling."""
    leg = _polled_legislature(key)
    if leg is None:
        raise HTTPException(status_code=404, detail="No polling for this election")
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": f"{leg['country']} — {leg['title']}", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": leg["iso3"], "country_api_url": f"/api/legislature/{leg['key']}/polling", "back_href": f"/?country={leg['iso3']}&year={leg['worldYear']}",
        },
    )


@router.get("/polls/president/{key}")
def upcoming_president_polling_page(request: Request, key: str):
    """Polling page for an upcoming presidential race with a Wikipedia poll table -- see /api/president/{key}/polling."""
    ev = _polled_president(key)
    if ev is None:
        raise HTTPException(status_code=404, detail="No polling for this election")
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": f"{ev['country']} — Presidential Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": ev["iso3"], "country_api_url": f"/api/president/{ev['key']}/polling", "back_href": f"/?country={ev['iso3']}&year={ev['worldYear']}",
        },
    )


@router.get("/polls/slovakia")
def slovakia_polling_page(request: Request):
    """Same shell as poland_polling_page above, for Slovakia's next parliamentary election -- see /api/slovakia/polling."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Slovakia — Parliamentary Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "SVK", "country_api_url": "/api/slovakia/polling", "back_href": "/polls?country=SVK",
        },
    )


@router.get("/polls/serbia")
def serbia_polling_page(request: Request):
    """Same shell as spain_polling_page above, for Serbia's 2026
    parliamentary election -- see /api/serbia/polling's own docstring.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Serbia — Parliamentary Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "SRB", "country_api_url": "/api/serbia/polling", "back_href": "/polls?country=SRB",
        },
    )


@router.get("/polls/serbia/president")
def serbia_president_polling_page(request: Request):
    """Same shell as serbia_polling_page above, for the presidential election of 27 December 2026."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Serbia — President", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "SRB", "country_api_url": "/api/serbia/polling/president", "back_href": "/polls?country=SRB",
        },
    )


@router.get("/polls/gambia")
def gambia_polling_page(request: Request):
    """Same shell as serbia_president_polling_page above, for The Gambia's presidential election of 5 December 2026."""
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "The Gambia — President", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "GMB", "country_api_url": "/api/gambia/polling", "back_href": "/polls?country=GMB",
            "kalshi_api_url": "/api/gambia/kalshi-odds", "kalshi_history_url": "/api/gambia/kalshi-odds-history",
        },
    )


@router.get("/polls/australia")
def australia_polling_page(request: Request):
    """Same shell as serbia_polling_page above, for the Victorian state
    election of November 28, 2026 -- see /api/australia/polling's own docstring.
    """
    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": "Victoria — State Election", "is_generic_ballot": False,
            "state_fips": None, "race_id": None, "topic": None,
            "poll_country": "AUS", "country_api_url": "/api/australia/polling", "back_href": "/polls?country=AUS",
        },
    )


@router.get("/polls/{race_id}")
def race_polling_page(request: Request, race_id: int, db: Session = Depends(get_db)):
    """Full polling detail for one race -- where a /polls card's "further
    polling data" link actually lands. Renders a shell; the actual polling
    numbers are fetched client-side from the same
    /api/state/{fips}/race/{race_id}/polling endpoint the map sidebar's
    compact panel already uses (see race_polling.js), so there's exactly
    one source of truth for what's "the aggregate" rather than a second,
    possibly-diverging computation here.
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    state = db.get(State, race.office.state_fips)
    page_title = f"{state.name if state else race.office.state_fips} — {_poll_office_label(race.office)}"
    if senate_election_title(race.office):
        page_title = senate_election_title(race.office)
    if race.party:
        page_title += f" ({race.party})"
    page_title += f" — {_city_round(db, race) or race.election_type.value.title()}"
    if race.is_runoff:
        page_title += " Runoff"

    return templates.TemplateResponse(
        request,
        "race_polling.html",
        {
            "page_title": page_title,
            "is_generic_ballot": False,
            "state_fips": race.office.state_fips,
            "race_id": race.id,
            "topic": None,
        },
    )


# A GENERAL race hidden from the race selector because the office's real
# nomination process isn't actually finished yet, even though this app
# already has a Race row for it -- showing it as a selectable "general
# election" view would be premature, not just incomplete.
#
# South Carolina Senate: was here (real, confirmed 2026-08-22) while the
# REP side was still in its own real special-election runoff following
# Lindsey Graham's death -- resolved real, confirmed 2026-08-27: Darline
# Graham won that Aug 25 runoff, so both real nominees (Graham/REP, Annie
# Andrews/DEM) are now locked in and the general is real and displayable.
#
# Alaska Senate: was here (real, confirmed 2026-08-22) while this
# top-advancers blanket primary sat at 91.7% reporting with its 4th
# advancing spot still genuinely too close to call -- resolved real,
# confirmed 2026-09-04: at 99.5% reporting, general_candidate_derivation's
# own math-clinch check now locks all four real advancers (Mary Peltola,
# Dan S. Sullivan, Daniel J. Sullivan Jr., David Leslie) with zero pruning
# on re-check, so the general's real candidate field is determined and
# the general is real and displayable.
_PREMATURE_GENERAL_RACES: set[tuple[str, "OfficeType"]] = set()


@router.get("/api/state/{fips}/races")
def state_races(
    fips: str,
    election_type: ElectionType | None = Query(default=None),
    db: Session = Depends(get_db),
):
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    q = (
        db.query(Race)
        .join(Office)
        .options(joinedload(Race.office))
        .filter(Office.state_fips == fips, Office.type != OfficeType.HYPOTHETICAL_MARGIN,
                Office.type.notin_(STATE_LEGISLATIVE_OFFICE_TYPES))
        .order_by(Race.id)         # the order the rows were entered in, whichever index finds them
    )
    if election_type is not None:
        q = q.filter(Race.election_type == election_type)
    from app.services.statewide_secondary import registry as secondary_registry
    aliases=secondary_registry().get('aliases',{})
    if aliases:q=q.filter(~Race.id.in_([int(key) for key in aliases]))
    from app.services.ballot_measure_calls import registry as ballot_registry
    excluded = ballot_registry().get('excluded', {})
    if excluded:q=q.filter(~Race.id.in_([int(key) for key in excluded]))
    races = [
        r for r in q.all()
        if not (
            r.election_type == ElectionType.GENERAL
            and (fips, r.office.type) in _PREMATURE_GENERAL_RACES
        )
    ]

    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)

    if fips in LOCAL_PLACE_FIPS:
        # A city's runoff that will never be held (the first round was won outright) is not listed.
        settled = {(r.office_id, r.election_date.year) for r in races
                   if calendar_service.is_city_first_round(r) and calendar_service.effective_status(r, poll_closes, now) == RaceStatus.CALLED}
        held = {r.id for r in calendar_service.without_empty_runoffs(races)}
        races = [r for r in races if r.id in held or (r.office_id, r.election_date.year) not in settled]

    covered = state_results_coverage.covered_state_fips(db)
    covered_general = state_results_coverage.covered_state_fips(db, general=True)
    with_snapshots = state_results_coverage.race_ids_with_snapshots(db, [r.id for r in races])

    out = []
    for r in races:
        next_close = calendar_service.effective_poll_close_et(r.election_date, poll_closes)
        eff_status = calendar_service.effective_status(r, poll_closes, now).value
        out.append({
            "live_state": state_results_coverage.live_state(eff_status, fips, covered_general if r.election_type == ElectionType.GENERAL else covered, r.id in with_snapshots, race=r),
            "id": r.id,
            "aliases": [int(old) for old,canonical in aliases.items() if canonical==r.id],
            "office_type": r.office.type.value,
            "district": r.office.district,
            "title": r.office.title,
            "election_type": r.election_type.value,
            "party": r.party,
            "is_runoff": r.is_runoff,
            "is_special": r.is_special,
            "senate_class": _senate_cycle(db, r.office)[0],
            "is_special_election": _senate_cycle(db, r.office)[1],
            "is_key_race": _key_race(db, r.office),
            "election_date": r.election_date.isoformat(),
            "status": calendar_service.effective_status(r, poll_closes, now).value,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "poll_close_split": calendar_service.split_disclosure(r.election_date, poll_closes),
        })
    return out


@router.get("/api/state/{fips}/margin-scenarios")
def margin_scenarios(fips: str, db: Session = Depends(get_db)):
    """Looks up which Race backs each Margin Map hypothetical scenario for
    this state (see ingestion/compute_margin_scenarios.py), so the frontend
    can select one via the existing race_results/counties.geojson endpoints
    without these ever appearing in the normal race list (state_races
    explicitly excludes OfficeType.HYPOTHETICAL_MARGIN above). A state with
    no computed scenario yet (no HistoricalCountyResult data loaded for it)
    simply returns null for that key, not an error.
    """
    offices = (
        db.query(Office)
        .filter(Office.state_fips == fips, Office.type == OfficeType.HYPOTHETICAL_MARGIN)
        .all()
    )
    out: dict[str, int | None] = {"GOP_51": None, "DEM_51": None}
    for office in offices:
        if office.district not in out:
            continue
        race = db.query(Race).filter(Race.office_id == office.id).first()
        if race is not None:
            out[office.district] = race.id
    return out


@router.get("/api/state/{fips}/counties.geojson")
def state_counties_geojson(
    fips: str, race_id: int | None = None, db: Session = Depends(get_db), include_geometry: bool = True
):
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    race = db.get(Race, race_id) if race_id is not None else None

    if race is not None and race.office.state_fips != fips:
        raise HTTPException(status_code=404, detail="Race belongs to another state")
    if race is not None:
        from app.services.statewide_secondary import registry as secondary_registry
        canonical=secondary_registry().get('aliases',{}).get(str(race_id))
        if canonical:
            replacement=db.get(Race,canonical)
            if replacement is None or replacement.office.state_fips!=fips:
                raise HTTPException(status_code=404,detail='Unknown race')
            race=replacement

    # Alaska's real 2026 Senate/House/Governor races -- and, now that real
    # per-district 2022/2024 data has been sourced (see
    # AlaskaHouseDistrictHistoricalResult's own docstring), its Margin Map
    # scenarios too -- are attributed to its 40 real State House Districts
    # (see AlaskaHouseDistrict's docstring), not its boroughs/census areas.
    # Real, confirmed gap this closes (2026-08-22, well before the Margin
    # Map piece above existed yet): without treating every Alaska state
    # view this way, Anchorage-area detail was invisible until a race
    # happened to already be selected -- the borough-level view shows all
    # of Anchorage as a single undifferentiated shape, while the real 40
    # house districts split it into the ~8-10 real districts that make up
    # "the Anchorage bowl".
    use_ak_house_districts = fips == ALASKA_FIPS

    if use_ak_house_districts:
        districts = db.query(AlaskaHouseDistrict).options(*([] if include_geometry else [defer(AlaskaHouseDistrict.geometry_geojson)])).all()
        if not districts:
            seed_ak_house_districts(db)
            districts = db.query(AlaskaHouseDistrict).all()
        geo_units = [(d.district_number, d.name, d.geometry_geojson if include_geometry else True) for d in districts]
    else:
        counties = db.query(County).options(*([] if include_geometry else [defer(County.geometry_geojson)])).filter(County.state_fips == fips).all()
        if not counties:
            if fips in TOWN_LEVEL_STATE_FIPS:
                seed_town_subdivisions_for_state(db, fips)
            else:
                seed_counties_for_state(db, fips)
            counties = db.query(County).filter(County.state_fips == fips).all()
        geo_units = [(c.fips, c.name, c.geometry_geojson if include_geometry else True) for c in counties]

    # Batched instead of one ResultSnapshot query per county — the original
    # per-county version issued len(counties) round trips (254 for Texas),
    # measured at ~3s for a race with full statewide county coverage (e.g. a
    # Margin Map scenario, which — unlike a typical partially-reporting live
    # race — always has every county populated at once). Deduped in SQL (see
    # race_calling_service.best_snapshots_by_county) rather than fetching
    # this race's entire snapshot history into Python — a real, confirmed
    # gap (2026-08-27): Alaska's 2026 Senate primary alone had 1.27M+ real
    # historical rows across its 40 House districts, and loading every one
    # of them just to keep the single most authoritative row per (county,
    # candidate) made this endpoint take ~25s for that race.
    snapshots_by_county = race_calling_service.best_snapshots_by_county(db, race.id) if race is not None else {}
    # Batched the same way as snapshots_by_county above — one query for the
    # whole state rather than per county. Only ever non-empty for a Margin
    # Map scenario race (see margin_scenario_service's module docstring);
    # every other real race simply has no MarginScenarioCountyDetail rows.
    margin_detail_by_county: dict[str, MarginScenarioCountyDetail] = {}
    if race is not None and race.office.type == OfficeType.HYPOTHETICAL_MARGIN:
        margin_detail_by_county = {
            d.county_fips: d
            for d in db.query(MarginScenarioCountyDetail).filter(MarginScenarioCountyDetail.office_id == race.office_id).all()
        }
    # _runoff_advanced_names issues its own DB query and depends only on
    # `race`, not on any individual county — hoisted out of the loop below
    # for the same reason as snapshots_by_county above (was previously
    # re-run once per county).
    advanced_names = _runoff_advanced_names(db, race) if race is not None else None
    is_blanket = _is_blanket_primary(race)
    if race is not None:
        race.candidates        # the whole ballot in one query: each snapshot's .candidate below then comes from the session
    # A real, confirmed gap this closes (2026-08-21): ingestion/
    # finalize_stale_primaries.py only ever flips is_final on a race's
    # STATEWIDE snapshot (the source's own winner/advanced call, for an
    # old race no further recount has surfaced for) -- it never touches
    # individual county rows, which can stay stuck at partial pct_reporting
    # forever even after the race itself is genuinely certified/decided.
    # Once the race's own statewide result is real-final (see
    # race_calling_service.is_statewide_final), every county in it shows
    # ~0 votes left below, regardless of that county's own possibly-stale
    # row -- the race-level certification is authoritative, a stale
    # per-county snapshot is not evidence of real outstanding votes.
    statewide_latest_for_race = race_calling_service.statewide_latest_snapshots(db, race.id) if race is not None else []
    race_is_final = bool(statewide_latest_for_race) and all(s.is_final for s in statewide_latest_for_race)

    # The real race-level "expected votes left" figure (same real logic
    # _round_summary's own statewide panel uses -- see
    # _race_level_expected_votes_left), computed once here so counties with
    # no usable precinct-ratio signal of their own can fall back to a real
    # apportioned share of it (see _apportioned_county_votes_left) instead
    # of showing nothing. None whenever the race is already final (nothing
    # to apportion, every county already gets a flat 0 above) or has no
    # real statewide (county_fips IS NULL) row at all to compute from.
    race_level_votes_left = None
    if race is not None and not race_is_final:
        if statewide_latest_for_race:
            statewide_most_recent = max(statewide_latest_for_race, key=lambda s: s.timestamp)
            statewide_is_final = all(s.is_final for s in statewide_latest_for_race)
            race_level_votes_left, _ = _race_level_expected_votes_left(
                db, race, statewide_latest_for_race, statewide_is_final, statewide_most_recent.pct_reporting
            )
    # Counties whose own precinct-ratio estimate came back None (props dict,
    # that county's own real votes-so-far) -- filled in after the main loop
    # once statewide_votes_so_far (every county's real current total,
    # accumulated below) is known.
    pending_apportionment: list[tuple[dict, int]] = []
    statewide_votes_so_far = 0

    features = []
    photo_urls = {}  # version each portrait once per response, not once per county
    for unit_key, unit_name, unit_geometry_geojson in geo_units:
        if not unit_geometry_geojson:
            continue
        geom = json.loads(unit_geometry_geojson)["features"][0]["geometry"] if include_geometry else None

        props = {"fips": unit_key, "name": unit_name, "has_results": False}
        if fips in LOCAL_PLACE_FIPS and unit_key in area_populations():
            props.update(unit_type="local_area", population_estimate=area_populations()[unit_key], population_year=2020, population_describes_shape=True)
        if race is not None:
            snapshots = snapshots_by_county.get(unit_key, [])
            if race.office.type == OfficeType.BALLOT_MEASURE:
                from app.services.ballot_measure_calls import display_rows
                snapshots = display_rows(snapshots)
            if snapshots:
                # Most authoritative snapshot per candidate, in case of
                # multiple over time (e.g. a runoff, or a later ingestion
                # pull -- see race_calling_service.best_snapshot_per_
                # candidate's own docstring for why this is NOT simply
                # "latest by timestamp").
                latest = sorted(
                    race_calling_service.best_snapshot_per_candidate(snapshots).values(),
                    key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0,
                    reverse=True,
                )
                leader = latest[0]
                # A source can hand back a county row for a race that
                # genuinely hasn't started reporting yet (0% reporting,
                # every candidate at 0 votes) rather than omitting it —
                # confirmed live for FL-20's special primary, loaded days
                # before its own election date. That 0-0 tie would render
                # as a real razor-thin margin (near-white fill) rather than
                # the "no data yet" it actually is, so it's only treated as
                # real results once at least one candidate has a nonzero
                # vote count or the source's own reporting fraction is > 0
                # (the same signal a genuine, fully-reported all-zero
                # outcome for one candidate — verified real earlier this
                # session, e.g. Ohio's Heather Hill — still satisfies, since
                # that county's *other* candidates have real votes).
                has_started = any(s.votes for s in latest) or bool(leader.pct_reporting)
                # Margin of victory = leader's share minus runner-up's share, only
                # computable when both have a sourced vote_pct (never estimated).
                ranked_pct = [s.vote_pct for s in latest if s.vote_pct is not None]
                margin = ranked_pct[0] - ranked_pct[1] if len(ranked_pct) >= 2 else None
                county_votes_so_far = sum(s.votes for s in latest if s.votes is not None)
                if race.office.type == OfficeType.BALLOT_MEASURE and not county_votes_so_far:
                    has_started = False  # a progress-only zero shell cannot establish a Yes/No leader
                if race.office.type == OfficeType.BALLOT_MEASURE and county_votes_so_far:
                    margin = (latest[0].votes - latest[1].votes) / county_votes_so_far if len(latest) > 1 else 1.0

                # race_is_final (see above) overrides this to a flat 0 once
                # the race's own statewide result is certified, regardless
                # of this county's own possibly-stale row. Otherwise: this
                # county's own real precinct-ratio estimate (see
                # _precinct_ratio_votes_left's own docstring) if it has
                # enough signal to compute one -- cheap and batched (reuses
                # snapshots_by_county, no extra query per county) -- else
                # queued for the real apportioned-from-the-race fallback
                # filled in after the loop (see _apportioned_county_votes_left).
                if race_is_final:
                    county_votes_left = 0
                else:
                    county_votes_left = _precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting)
                    statewide_votes_so_far += county_votes_so_far

                props.update({
                    "has_results": has_started,
                    "leading_candidate": leader.candidate.name,
                    "leading_party": leader.candidate.party,
                    "leading_vote_pct": leader.vote_pct,
                    "margin": margin,
                    "pct_reporting": _reported_fraction(leader.reporting_basis, leader.pct_reporting),
                    "is_final": leader.is_final,
                    "candidates": _sorted_candidates(latest, advanced_names, is_blanket, photo_urls=photo_urls),
                    "votes_left": county_votes_left,
                })
                vote_shares.restate_leader(props)
                if race.office.type == OfficeType.BALLOT_MEASURE:
                    from app.services.ballot_measure_calls import display_candidates
                    props['candidates'] = display_candidates(props['candidates'])
                    if props['candidates']:
                        props['leading_vote_pct'] = props['candidates'][0]['vote_pct']
                # Margin Map's own real turnout-needed/independents-needed
                # breakdown for this county (see margin_scenario_service's
                # module docstring) -- only ever present for a
                # HYPOTHETICAL_MARGIN race's counties.geojson call.
                detail = margin_detail_by_county.get(unit_key)
                if detail is not None:
                    props.update({
                        "modeled_turnout_needed": detail.turnout_votes_needed,
                        "modeled_independents_needed": detail.independents_needed,
                        "modeled_independents_available": detail.independents_available,
                    })
                    if margin_scenario_service.is_exact_margin_office(race.office):
                        props["modeled_method"] = "fixed_turnout_odds_swing"
                # Alaska already has its own real, more precise fallback
                # for exactly this situation (map_app.js's countyVotesLeft,
                # apportioning by each real district's own registered-voter
                # share, not just current votes-so-far -- see
                # attachAlaskaDistrictTurnout) -- left at None here rather
                # than filled in by the generic apportionment below, so the
                # frontend's real per-district figure isn't silently
                # shadowed by this less-precise, state-agnostic one.
                if county_votes_left is None and has_started and fips != ALASKA_FIPS:
                    pending_apportionment.append((props, county_votes_so_far))

        features.append({"type": "Feature", "geometry": geom, "properties": props})

    for props, county_votes_so_far in pending_apportionment:
        props["votes_left"] = _apportioned_county_votes_left(
            race_level_votes_left, county_votes_so_far, statewide_votes_so_far
        )

    if race is not None and not race_is_final and fips != ALASKA_FIPS:
        _estimate_whole_state_votes_left(db, race, fips, features, {id(p) for p, _ in pending_apportionment}, statewide=statewide_latest_for_race, race_level_votes_left=race_level_votes_left)
    if race is not None:
        _apply_runoff_estimate_to_counties(db, race, features)

    return JSONResponse({"type": "FeatureCollection", "features": features})


def _county_vote_weights(db: Session, state_fips: str) -> dict[str, float]:
    """Each county's share of the state's votes, from the most recent real general-election county totals (HistoricalCountyResult, 2024 President where loaded). {} when the
    state has none -- no estimate is ever made without a real basis."""
    filters = (
        HistoricalCountyResult.state_fips == state_fips, HistoricalCountyResult.county_fips.isnot(None)
    )
    latest = db.query(func.max(HistoricalCountyResult.year)).filter(*filters).scalar_subquery()
    votes = (func.coalesce(HistoricalCountyResult.rep_votes, 0)
             + func.coalesce(HistoricalCountyResult.dem_votes, 0)
             + func.coalesce(HistoricalCountyResult.other_votes, 0))
    totals = dict(db.query(HistoricalCountyResult.county_fips, func.sum(votes)).filter(
        *filters, HistoricalCountyResult.year == latest
    ).group_by(HistoricalCountyResult.county_fips).all())
    whole = sum(totals.values())
    return {k: v / whole for k, v in totals.items()} if whole > 0 else {}


def _estimate_whole_state_votes_left(db: Session, race: Race, state_fips: str, features: list[dict], overridable: frozenset | set = frozenset(), *, statewide=None, race_level_votes_left: int | None = None) -> None:
    """Votes-Left map: once polls have closed, EVERY county gets an estimate, not only the counties already counted. The state's expected total vote is split by each county's
    historical share of the state's vote; a county's votes left is its expected vote minus what it has counted. Expected total: counted / progress once the count is well under way
    (progress >= 5%), else the historical-turnout baseline (an early progress figure from a handful of counties would swing wildly). A county with no sourced real precinct-ratio
    figure of its own (including one that only has the race-level apportioned stand-in) takes this estimate; one that has such a figure keeps it. Counties not yet counted get votes_left_estimated=True. Nothing is estimated before polls close,
    without a historical basis for every county on the map, or without an expected total."""
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == state_fips).all()
    now = datetime.now(timezone.utc)
    if calendar_service.effective_status(race, poll_closes, now) == RaceStatus.UPCOMING:
        return
    if statewide is None:
        statewide = race_calling_service.statewide_latest_snapshots(db, race.id)
    counted = sum(s.votes for s in statewide if s.votes is not None)
    progress = max((s.pct_reporting or 0.0 for s in statewide), default=0.0)
    if statewide and progress >= 1.0:
        return
    weights = _county_vote_weights(db, state_fips)
    if not weights or any(f["properties"]["fips"] not in weights for f in features):
        return
    baseline = _expected_votes_left(db, race)                  # the historical-turnout baseline for this race (an expected TOTAL)
    if counted > 0 and progress >= 0.05:
        expected_total = counted / progress
    elif baseline:
        expected_total = max(baseline, counted)
    elif counted > 0 and progress > 0:
        expected_total = counted / progress
    else:
        return
    estimated = []                                              # the counties this estimate fills in (their share of the statewide figure is what is reconciled below)
    fixed_total = 0                                             # votes left of counties whose own precinct-ratio figure stands
    for feature in features:
        props = feature["properties"]
        expected = weights[props["fips"]] * expected_total
        county_counted = sum(c.get("votes") or 0 for c in props.get("candidates") or []) if props.get("has_results") else 0
        if props.get("has_results") and props.get("votes_left") is not None and id(props) not in overridable:
            fixed_total += props["votes_left"]
            continue                                            # the county's own precinct-ratio figure stands (an apportioned stand-in does not)
        props["votes_left"] = max(0, round(expected - county_counted))
        props["expected_votes"] = round(expected)
        estimated.append(props)
        if not props.get("has_results"):
            props["votes_left_estimated"] = True
    # A county that has already counted more than its historical share cannot be negative, so clipping at 0 adds the overshoot to every other county's shortfall and the map's votes left sum to far more than the
    # statewide figure stated beside the results. Scale the estimated counties so they total what the statewide figure leaves after the counties with their own figures (never more than it).
    if race_level_votes_left is not None and estimated:
        raw_total = sum(p["votes_left"] for p in estimated)
        target = max(0, race_level_votes_left - fixed_total)
        if raw_total > target:
            factor = target / raw_total if raw_total else 0
            for props in estimated:
                props["votes_left"] = round(props["votes_left"] * factor)


@router.get("/api/state/{fips}/timezone-boundary.geojson")
def state_timezone_boundary_geojson(fips: str, db: Session = Depends(get_db)):
    """The real line(s) where this state's timezone regions meet (see
    app/geo/timezone_boundary.py) — an empty FeatureCollection for a
    single-timezone state, or a split state whose counties haven't had
    compute_county_timezones.py run for them yet. Never an approximate or
    hand-drawn line.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    return JSONResponse(timezone_boundary_geojson(db, fips))


@router.get("/api/state/{fips}/district/{district_fips}/timezone-boundary.geojson")
def district_timezone_boundary_geojson_route(
    fips: str,
    district_fips: str,
    office_type: OfficeType = Query(default=OfficeType.HOUSE),
    db: Session = Depends(get_db),
):
    """The real timezone line clipped to one House district's own extent
    (see app/geo/timezone_boundary.py's district_timezone_boundary_geojson)
    — empty for the overwhelming majority of districts, which sit entirely
    within a single timezone region even in an otherwise split state; only
    a district the line genuinely runs through gets a real line here.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    use_2024_boundaries = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    return JSONResponse(district_timezone_boundary_geojson(db, fips, district_fips, use_2024_boundaries))


@router.get("/api/world/us-election-summary")
def us_election_summary(db: Session = Depends(get_db)):
    """Backs the world map's United States tooltip — the real 2026 general
    election date plus each real US timezone's own poll-close spread (see
    calendar_service.national_general_election_summary for the full
    derivation; never hardcoded).
    """
    summary = calendar_service.national_general_election_summary(db)
    summary["pending_runoffs"] = _cached_pending_runoffs(db)
    return summary


_runoff_cache: dict = {"value": None, "at": 0.0, "refreshing": False}
_RUNOFF_TTL_SECONDS = 30.0


def _cached_pending_runoffs(db: Session) -> int:
    """The runoff count costs several seconds to compute, and the world map holds the United States
    gray until this endpoint answers. Serve the last value at once and recompute in the background when
    it is older than the TTL; only the very first call (no value yet) computes inline."""
    import threading

    from app.db import SessionLocal

    def recompute() -> int:
        session = SessionLocal()
        try:
            value = election_night_summary.pending_general_runoffs(session, datetime.now(timezone.utc))
            _runoff_cache.update(value=value, at=time.monotonic())
            return value
        finally:
            _runoff_cache["refreshing"] = False
            session.close()

    if _runoff_cache["value"] is None:
        _runoff_cache["refreshing"] = True
        return recompute()
    if time.monotonic() - _runoff_cache["at"] > _RUNOFF_TTL_SECONDS and not _runoff_cache["refreshing"]:
        _runoff_cache["refreshing"] = True
        threading.Thread(target=recompute, daemon=True).start()
    return _runoff_cache["value"]


@router.get("/api/us/chamber-call-counts/{office_type}")
def us_chamber_call_counts(office_type: str, db: Session = Depends(get_db)):
    """Backs the US Senate/House national map's own "seats up for grabs"
    bar — real, live count of how many of this cycle's races have been
    called for each party, fresh from the DB on every request (see
    chamber_call_counts.py's own module docstring; never cached/static,
    since this is exactly what needs to move the instant a real call is
    recorded on election night).
    """
    try:
        parsed_office_type = OfficeType(office_type)
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Unknown office type: {office_type}")
    if parsed_office_type not in (OfficeType.SENATE, OfficeType.HOUSE):
        raise HTTPException(status_code=400, detail="Only SENATE and HOUSE are supported")
    accounting = election_night_summary.seat_accounting(db, parsed_office_type)
    payload = {
        "totalRaces": accounting.seats,
        "calledDem": accounting.called_dem,
        "calledRep": accounting.called_rep,
        "calledOther": accounting.called_other,
        "uncalled": accounting.unresolved,
        "revision": accounting.revision,
    }
    # The contested seats must equal the chamber's sourced "seats up". A mismatch is an operational data problem to surface (the page then keeps its last good totals), not something to
    # repair by clamping an unresolved count.
    expected = _chamber_seats_up(parsed_office_type)
    if expected is not None and accounting.seats != expected:
        logger.warning("chamber seat accounting for %s found %d contested seats, expected %d", office_type, accounting.seats, expected)
        payload["issue"] = f"contested seats {accounting.seats} != sourced seats up {expected}"
    return payload


def _chamber_seats_up(office_type: OfficeType) -> int | None:
    name = "us_senate_balance.json" if office_type == OfficeType.SENATE else "us_house_balance.json"
    try:
        return int(json.loads((Path(__file__).resolve().parent.parent / "static" / "data" / name).read_text(encoding="utf-8"))["seatsUp"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


_VOTER_REGISTRATION_MODES = ("general", "republican", "democratic", "other")


def _voter_registration_value(reg: CountyVoterRegistration | AlaskaHouseDistrictVoterRegistration, mode: str) -> int | None:
    """The real, sourced figure backing one mode's choropleth. Works
    identically for a real County row or (for Alaska) a real
    AlaskaHouseDistrict row -- both models expose the exact same
    registered_voters/dem_registered_voters/rep_registered_voters columns.

    "other" (third party + independent + unaffiliated/no-party, combined
    into one number per the app's own request) is never stored as its own
    column — every party-breakdown source this app has sourced reports
    registered_voters as that county's TOTAL across all parties, so
    "other" is simply the remainder once Republican and Democratic are
    subtracted out. It's only computed when BOTH dem and rep are actually
    sourced for that county (same gate as the republican/democratic
    modes) — never derived from a partial split.
    """
    if mode == "general":
        return reg.registered_voters
    if mode == "republican":
        return reg.rep_registered_voters
    if mode == "democratic":
        return reg.dem_registered_voters
    if mode == "other":
        if reg.dem_registered_voters is None or reg.rep_registered_voters is None:
            return None
        return reg.registered_voters - reg.dem_registered_voters - reg.rep_registered_voters
    return None


@router.get("/api/state/{fips}/voter-registration.geojson")
def state_voter_registration_geojson(
    fips: str,
    mode: str = Query(default="general"),
    db: Session = Depends(get_db),
):
    """Registered voters per county, for the Voter Registration Map.

    `mode` selects which real, sourced figure backs the choropleth:
    - "general": total registered voters, regardless of party.
    - "republican" / "democratic": that party's registered voters.
    - "other": third party + independent + unaffiliated voters, combined
      into a single figure (registered_voters minus the two major-party
      columns — see _voter_registration_value).

    Party-level figures were only ever sourced for a handful of states so
    far (see CountyVoterRegistration.dem_registered_voters/
    rep_registered_voters) — a county lacking that specific field is a
    real, disclosed gap (has_data: false for that mode), same convention
    as a county missing the general total. pct_of_state and the returned
    `summary` are always computed only from counties that DO have data for
    the requested mode, never from an estimated true total.

    "general" mode additionally carries a party breakdown, per county
    (has_party_breakdown/dem_registered_voters/rep_registered_voters/
    other_registered_voters) and statewide (summary.party_breakdown) —
    wherever both major-party columns are actually sourced for that
    county. Omitted (not zeroed) wherever they aren't.

    Republican/Democratic/Other modes instead carry
    summary.pct_of_total_registered/overall_registered_total — that mode's
    own statewide total as a share of ALL registered voters (e.g. "40.5%
    of PA's total registered voter population is Republican"), summed
    over exactly the counties state_total itself covers.
    """
    if mode not in _VOTER_REGISTRATION_MODES:
        raise HTTPException(status_code=400, detail=f"Unknown mode {mode!r}; expected one of {sorted(_VOTER_REGISTRATION_MODES)}")

    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    # Alaska's Voter Registration Map uses real State House Districts (see
    # AlaskaHouseDistrictVoterRegistration's docstring) -- the Division of
    # Elections' own report already sums registered voters by house
    # district directly, more direct than the borough-level rows' own GIS
    # crosswalk (no DOE precinct-to-borough table exists at all). Unlike
    # the live-results county_fips split (which still needs boroughs for
    # Margin Maps' separately-sourced historical data), voter registration
    # has no such competing use, so this applies unconditionally for AK.
    if fips == ALASKA_FIPS:
        districts = db.query(AlaskaHouseDistrict).all()
        if not districts:
            seed_ak_house_districts(db)
            districts = db.query(AlaskaHouseDistrict).all()
        geo_units = [(d.district_number, d.name, d.geometry_geojson) for d in districts]
        reg_by_unit = {
            r.district_number: r
            for r in db.query(AlaskaHouseDistrictVoterRegistration)
            .filter(AlaskaHouseDistrictVoterRegistration.district_number.in_([d.district_number for d in districts]))
            .all()
        }
    else:
        counties = db.query(County).filter(County.state_fips == fips).all()
        if not counties:
            if fips in TOWN_LEVEL_STATE_FIPS:
                seed_town_subdivisions_for_state(db, fips)
            else:
                seed_counties_for_state(db, fips)
            counties = db.query(County).filter(County.state_fips == fips).all()
        geo_units = [(c.fips, c.name, c.geometry_geojson) for c in counties]
        reg_by_unit = {
            r.county_fips: r
            for r in db.query(CountyVoterRegistration)
            .filter(CountyVoterRegistration.county_fips.in_([c.fips for c in counties]))
            .all()
        }

    values_by_unit = {
        key: value
        for key, r in reg_by_unit.items()
        if (value := _voter_registration_value(r, mode)) is not None
    }
    state_total = sum(values_by_unit.values())

    # General mode also breaks each county — and the statewide total — down
    # by party, wherever that's actually sourced (same gate as the "other"
    # mode above: both major-party columns present). A county's absence
    # here is a real, disclosed gap, not a fabricated 0/0/0 split.
    party_totals = {"dem": 0, "rep": 0, "other": 0}
    counties_with_party = 0

    features = []
    for unit_key, unit_name, unit_geometry_geojson in geo_units:
        if not unit_geometry_geojson:
            continue
        geom = json.loads(unit_geometry_geojson)["features"][0]["geometry"]

        reg = reg_by_unit.get(unit_key)
        value = values_by_unit.get(unit_key)
        props = {"fips": unit_key, "name": unit_name, "has_data": False}
        if value is not None:
            props.update({
                "has_data": True,
                "registered_voters": value,
                "pct_of_state": (value / state_total) if state_total else None,
                "as_of_date": reg.as_of_date.isoformat(),
                "source_url": reg.source_url,
            })
            if mode == "general" and reg.dem_registered_voters is not None and reg.rep_registered_voters is not None:
                other = reg.registered_voters - reg.dem_registered_voters - reg.rep_registered_voters
                props.update({
                    "has_party_breakdown": True,
                    "dem_registered_voters": reg.dem_registered_voters,
                    "rep_registered_voters": reg.rep_registered_voters,
                    "other_registered_voters": other,
                })
                counties_with_party += 1
                party_totals["dem"] += reg.dem_registered_voters
                party_totals["rep"] += reg.rep_registered_voters
                party_totals["other"] += other

        features.append({"type": "Feature", "geometry": geom, "properties": props})

    summary = {
        "mode": mode,
        "total": state_total,
        "counties_with_data": len(values_by_unit),
        "counties_total": len(geo_units),
    }
    if mode == "general" and counties_with_party:
        summary["party_breakdown"] = {
            **party_totals,
            "counties_with_data": counties_with_party,
        }
    # Republican/Democratic/Other modes: this mode's own total as a share
    # of ALL registered voters -- e.g. "40.5% of PA's total registered
    # voter population is Republican." registered_voters is a required
    # (never-null) column, so it's always present for every county that
    # already contributed to state_total above; summed over that exact
    # same set of counties (never the whole state's general total, which
    # could include a county with a general figure but no party figure,
    # silently overstating the denominator relative to what state_total
    # itself actually covers).
    if mode != "general" and values_by_unit:
        overall_total = sum(reg_by_unit[unit_key].registered_voters for unit_key in values_by_unit)
        if overall_total:
            summary["overall_registered_total"] = overall_total
            summary["pct_of_total_registered"] = state_total / overall_total

    return JSONResponse({
        "type": "FeatureCollection",
        "features": features,
        "summary": summary,
    })


@router.get("/api/state/{fips}/early-vote.geojson")
def state_early_vote_geojson(fips: str, mode: str = Query(default="lead"), db: Session = Depends(get_db)):
    """County choropleth for the Early Voting Map (Data Maps & Tools): ballots requested / cast early by registered party, and how they compare with 2022 -- see app/services/early_vote_service.py.

    One map: each county is shaded by which party holds the most early ballots cast there (mail ballots returned + in-person early votes, by the voter's registered party), tinted by how far ahead
    it is -- like an election-night map. `mode` is kept for the URL's sake and only "lead" exists. A county whose state publishes no party, or no county figures, has has_data false.
    """
    if mode not in early_vote_service.MODES:
        raise HTTPException(status_code=400, detail=f"Unknown mode {mode!r}; expected one of {sorted(early_vote_service.MODES)}")
    if db.get(State, fips) is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    return JSONResponse(early_vote_service.state_geojson(db, fips, mode))


@router.get("/api/state/{fips}/early-vote-history")
def state_early_vote_history(fips: str, db: Session = Depends(get_db)):
    """Daily history of a state's statewide early ballots cast per source (one dated snapshot per real source update), with the change since the previous snapshot and corrections flagged."""
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    return JSONResponse(early_vote_service.history(state.abbr))


# Ethnic Maps subcategories -- the standard, mutually-exclusive Census
# race/ethnicity breakdown (see CountyEthnicity's own docstring for why
# Hispanic/Latino is its own column rather than folded into a race).
# key -> (display label, CountyEthnicity VOTING-AGE-population attribute
# name for that group's count -- see CountyEthnicity's own docstring on
# why Ethnic Maps shows voting-age population, not total population).
_DEMOGRAPHIC_ETHNIC_SUBCATEGORIES: dict[str, tuple[str, str]] = {
    "white": ("White", "white_alone_vap"),
    "black": ("Black or African American", "black_alone_vap"),
    "hispanic": ("Hispanic or Latino", "hispanic_latino_vap"),
    "asian": ("Asian", "asian_alone_vap"),
    "native_american": ("American Indian and Alaska Native", "american_indian_alaska_native_alone_vap"),
    "pacific_islander": ("Native Hawaiian and Other Pacific Islander", "native_hawaiian_pacific_islander_alone_vap"),
    "two_or_more": ("Two or More Races / Other", "two_or_more_or_other_vap"),
}

# Age Maps subcategories -- the four real Census age bins
# CountyAgeDistribution stores (see that model's own docstring for why
# these four, not the Census's own finer default bins, and why under-18
# isn't one of Age Maps' own subcategories).
# key -> (display label, CountyAgeDistribution attribute name).
_DEMOGRAPHIC_AGE_SUBCATEGORIES: dict[str, tuple[str, str]] = {
    "age_18_29": ("18 to 29", "age_18_29"),
    "age_30_44": ("30 to 44", "age_30_44"),
    "age_45_64": ("45 to 64", "age_45_64"),
    "age_65_plus": ("65 and Older", "age_65_plus"),
}

# Socioeconomic Maps subcategories. key -> (display label, unit,
# CountySocioeconomic numerator attribute, denominator attribute or None
# for a plain figure with no ratio -- e.g. median income).
_DEMOGRAPHIC_SOCIOECONOMIC_SUBCATEGORIES: dict[str, tuple[str, str, str, str | None]] = {
    "median_income": ("Median Household Income", "dollars", "median_household_income", None),
    "poverty_rate": ("Poverty Rate", "rate", "below_poverty", "poverty_universe"),
    # employed = civilian labor force minus unemployed (ACS B23025 lines 4 and 5 of 3); see the
    # employment_rate special case in state_demographics_geojson.
    "employment_rate": ("Employment Rate", "rate", "civilian_labor_force", "civilian_labor_force"),
}


# Education Maps subcategories (highest level attained, people 25 and older): key ->
# (display label, CountyEducation attribute). Each is that level's share of the
# county's population 25 and older (see CountyEducation's own docstring).
_DEMOGRAPHIC_EDUCATION_SUBCATEGORIES: dict[str, tuple[str, str]] = {
    "no_schooling": ("No Schooling Completed", "no_schooling"),
    "grade_school": ("Some Grade School (Through 8th Grade)", "grade_school"),
    "some_high_school": ("Some High School (No Diploma)", "some_high_school"),
    "high_school_diploma": ("High School Diploma or GED", "high_school_diploma"),
    "some_college": ("Some College (No Degree)", "some_college"),
    "associate": ("Associate Degree", "associate"),
    "bachelors": ("Bachelor's Degree", "bachelors"),
    "masters": ("Master's Degree", "masters"),
    "professional": ("Professional School Degree", "professional"),
    "doctorate": ("Doctorate", "doctorate"),
}


@router.get("/api/state/{fips}/demographic-breakdown")
def state_demographic_breakdown(fips: str, category: str = Query(...), db: Session = Depends(get_db)):
    """The statewide makeup for the Ethnic / Age / Education demographic maps as one list of segments (the stacked bar beside the headline number), the same way the Voter Registration
    Map shows Democratic / Republican / Other. Each segment is one of that category's own subcategories, summed over the counties that have ALL of the category's figures (so the
    segments always add to 100% of the same population); share = segment count / sum of the segments. Ethnic is of the total population, Age of the voting-age population, Education
    of residents 25 and older. Real ACS tables -- nothing is estimated."""
    # Ethnic: the TOTAL-population columns, not the voting-age ones the county map is shaded by. The *_alone columns are non-Hispanic and mutually exclusive (they sum to the total
    # population), so the seven segments are a true partition; the voting-age columns come from race tables that overlap Hispanic origin and cannot be stacked to 100%.
    ethnic_population = {key: (label, attr.removesuffix("_vap")) for key, (label, attr) in _DEMOGRAPHIC_ETHNIC_SUBCATEGORIES.items()}
    specs = {
        "ethnic": (CountyEthnicity, ethnic_population),
        "age": (CountyAgeDistribution, _DEMOGRAPHIC_AGE_SUBCATEGORIES),
        "education": (CountyEducation, _DEMOGRAPHIC_EDUCATION_SUBCATEGORIES),
    }
    if category not in specs:
        raise HTTPException(status_code=400, detail=f"Unknown category {category!r}; expected 'ethnic', 'age' or 'education'")
    if db.get(State, fips) is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    model, subcategories = specs[category]
    counties = db.query(County).filter(County.state_fips == fips).all()
    with_geometry = {c.fips for c in counties if c.geometry_geojson}
    rows = db.query(model).filter(model.county_fips.in_(with_geometry)).all() if with_geometry else []
    totals = {key: 0 for key in subcategories}
    used = 0
    for row in rows:
        values = {key: getattr(row, attr) for key, (_label, attr) in subcategories.items()}
        if any(v is None for v in values.values()):
            continue
        used += 1
        for key, v in values.items():
            totals[key] += v
    grand = sum(totals.values())
    if not used or not grand:
        return {"category": category, "available": False, "segments": [], "total": 0, "counties_with_data": 0}
    return {
        "category": category, "available": True, "total": grand, "counties_with_data": used,
        "segments": [{"key": key, "label": subcategories[key][0], "count": totals[key], "share": totals[key] / grand} for key in subcategories],
    }


@router.get("/api/state/{fips}/demographics.geojson")
def state_demographics_geojson(
    fips: str,
    category: str = Query(...),
    subcategory: str = Query(...),
    db: Session = Depends(get_db),
):
    """Real US Census ACS 5-Year Estimates per county, for the Demographic
    Maps' Ethnic Maps / Socioeconomic Maps (see CountyEthnicity/
    CountySocioeconomic and ingestion/load_census_demographics.py).

    category="ethnic": the map itself is shaded by `pct_of_state` (0-1
    fraction) -- this county's own share of the subcategory's real
    statewide total, i.e. how much this one county contributes to where
    that group's voters live statewide (mirrors Voter Registration Map's
    Republican/Democratic/Other modes exactly, which shade by the same
    kind of statewide-share figure rather than a county's own internal
    makeup). `value` is instead that subcategory's share of the county's
    OWN voting-age population (0-1 fraction) -- concentration among
    people old enough to vote within this county alone -- kept alongside
    pct_of_state for context, not for shading. `raw_count`/`raw_total`
    carry the real underlying voting-age count and the county's total
    voting-age population -- see CountyEthnicity's own docstring for why
    this is age-based only, not citizenship-adjusted.

    category="age": the map itself is shaded by `value` (0-1 fraction)
    -- this age bracket's own real count in this county, divided by the
    real STATE's own total voting-age population (`state_total_vap`, one
    single real number for the whole state, summed once from every
    county's own real VAP -- see the age branch's own in-code comment for
    why this doesn't shift subcategory to subcategory). This answers "how
    much of the state's ENTIRE real voting population does this one
    county's own bracket-N residents make up" -- deliberately NOT a
    county-local rate (that's `pct_of_county_vap`: this bracket's own
    share of just this county's own real VAP) and NOT that bracket's own
    statewide distribution (`pct_of_state`, same as Ethnic Maps -- this
    bracket's own real statewide total, not the state's whole real voting
    population). `raw_total` is the real voting-age population for that
    SAME county (county-local, same as `pct_of_county_vap`'s own
    denominator), joined from CountyEthnicity.total_voting_age_population
    -- both this and `state_total_vap` come from the exact same real ACS
    B01001 table (see CountyAgeDistribution's own docstring), so this is
    a real, already-sourced join, never a new fetch or a guess.

    category="socioeconomic", subcategory="median_income": `value` is the
    real dollar figure directly, `unit` is "dollars", no raw_count/raw_total.
    Every other socioeconomic subcategory is a real rate (0-1 fraction),
    with `raw_count`/`raw_total` carrying the real numerator/denominator
    (e.g. below_poverty/poverty_universe) the rate was computed from.

    A county absent from CountyEthnicity/CountySocioeconomic (has_data:
    false) is a real, disclosed gap -- ACS covers nearly every US county,
    but a just-created County row (e.g. a state seeded for the first time)
    won't have a demographic row until ingestion/load_census_demographics.py
    is next re-run.
    """
    if category == "ethnic":
        if subcategory not in _DEMOGRAPHIC_ETHNIC_SUBCATEGORIES:
            raise HTTPException(status_code=400, detail=f"Unknown ethnic subcategory {subcategory!r}")
        label, attr = _DEMOGRAPHIC_ETHNIC_SUBCATEGORIES[subcategory]
        unit = "pct"
    elif category == "age":
        if subcategory not in _DEMOGRAPHIC_AGE_SUBCATEGORIES:
            raise HTTPException(status_code=400, detail=f"Unknown age subcategory {subcategory!r}")
        label, attr = _DEMOGRAPHIC_AGE_SUBCATEGORIES[subcategory]
        unit = "pct"
    elif category == "socioeconomic":
        if subcategory not in _DEMOGRAPHIC_SOCIOECONOMIC_SUBCATEGORIES:
            raise HTTPException(status_code=400, detail=f"Unknown socioeconomic subcategory {subcategory!r}")
        label, unit, numerator_attr, denominator_attr = _DEMOGRAPHIC_SOCIOECONOMIC_SUBCATEGORIES[subcategory]
    elif category == "education":
        if subcategory not in _DEMOGRAPHIC_EDUCATION_SUBCATEGORIES:
            raise HTTPException(status_code=400, detail=f"Unknown education subcategory {subcategory!r}")
        label, attr = _DEMOGRAPHIC_EDUCATION_SUBCATEGORIES[subcategory]
        unit = "rate"
    else:
        raise HTTPException(status_code=400, detail=f"Unknown category {category!r}; expected 'ethnic', 'age', 'education', or 'socioeconomic'")
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    counties = db.query(County).filter(County.state_fips == fips).all()
    if not counties:
        if fips in TOWN_LEVEL_STATE_FIPS:
            seed_town_subdivisions_for_state(db, fips)
        else:
            seed_counties_for_state(db, fips)
        counties = db.query(County).filter(County.state_fips == fips).all()
    county_fips_list = [c.fips for c in counties]

    features = []
    state_numerator = 0
    state_denominator = 0
    counties_with_data = 0

    if category == "ethnic":
        eth_by_fips = {
            e.county_fips: e
            for e in db.query(CountyEthnicity).filter(CountyEthnicity.county_fips.in_(county_fips_list)).all()
        }
        # Two passes -- pct_of_state (this county's real share of the
        # subcategory's own statewide total, see Voter Registration Map's
        # identical two-pass shape in state_voter_registration_geojson)
        # can't be computed until every county's own count is known, so
        # the state total is accumulated first before a second pass adds
        # it to each county's props.
        pending: list[tuple[County, dict, int | None]] = []
        for county in counties:
            eth = eth_by_fips.get(county.fips)
            props = {"fips": county.fips, "name": county.name, "has_data": False}
            count = None
            if eth is not None and county.geometry_geojson:
                count = getattr(eth, attr)
                if count is not None and eth.total_voting_age_population:
                    props.update({
                        "has_data": True,
                        "value": count / eth.total_voting_age_population,
                        "unit": unit,
                        "raw_count": count,
                        "raw_total": eth.total_voting_age_population,
                        "vintage": eth.vintage,
                        "source_url": eth.source_url,
                    })
                    counties_with_data += 1
                    state_numerator += count
                    state_denominator += eth.total_voting_age_population
                else:
                    count = None
            pending.append((county, props, count))
        for county, props, count in pending:
            if count is not None and state_numerator:
                # How much of this subcategory's own real statewide total
                # (every county's count summed) sits in this one county --
                # "where do most of this group's voters actually live",
                # distinct from `value` above (that group's share of just
                # this county's own population). This is what the map
                # itself is shaded by (see demographicScale on the
                # frontend), mirroring Voter Registration Map's party
                # modes exactly.
                props["pct_of_state"] = count / state_numerator
            _append_demographic_feature(features, county, props)
    elif category == "age":
        age_by_fips = {
            a.county_fips: a
            for a in db.query(CountyAgeDistribution).filter(CountyAgeDistribution.county_fips.in_(county_fips_list)).all()
        }
        # Real voting-age population per county, from the exact same real
        # ACS B01001 table CountyAgeDistribution's own four brackets
        # already come from (see CountyAgeDistribution's own docstring) --
        # a real, already-sourced join, never a second fetch or a guessed
        # figure.
        vap_by_fips = {
            e.county_fips: e.total_voting_age_population
            for e in db.query(CountyEthnicity.county_fips, CountyEthnicity.total_voting_age_population)
            .filter(CountyEthnicity.county_fips.in_(county_fips_list))
            .all()
        }
        # The real STATE's own total voting-age population -- one single
        # real number for the whole state, summed from every county's own
        # real VAP regardless of which age bracket is currently selected
        # (so it doesn't shift subcategory to subcategory the way summing
        # only counties with THIS bracket's own data would). `value` below
        # is deliberately relative to THIS, not to each county's own local
        # VAP (that's `pct_of_county_vap` instead) and not to this
        # bracket's own statewide total (that's `pct_of_state`) -- "how
        # much of the STATE's real total voting population this county's
        # own real bracket-N residents make up", a single consistent
        # denominator every county and every subcategory shares.
        state_total_vap = sum(v for v in vap_by_fips.values() if v)
        # Same two-pass shape as the ethnic branch above (pct_of_state
        # needs every county's own count summed first).
        pending_age: list[tuple[County, dict, int | None]] = []
        for county in counties:
            age_row = age_by_fips.get(county.fips)
            props = {"fips": county.fips, "name": county.name, "has_data": False}
            count = None
            if age_row is not None and county.geometry_geojson:
                count = getattr(age_row, attr)
                vap = vap_by_fips.get(county.fips)
                if count is not None and vap and state_total_vap:
                    props.update({
                        "has_data": True,
                        "value": count / state_total_vap,
                        "pct_of_county_vap": count / vap,
                        "unit": unit,
                        "raw_count": count,
                        "raw_total": vap,
                        "state_total_vap": state_total_vap,
                        "vintage": age_row.vintage,
                        "source_url": age_row.source_url,
                    })
                    counties_with_data += 1
                    state_numerator += count
                    state_denominator += vap
                else:
                    count = None
            pending_age.append((county, props, count))
        for county, props, count in pending_age:
            if count is not None and state_numerator:
                props["pct_of_state"] = count / state_numerator
            _append_demographic_feature(features, county, props)
    elif category == "education":
        edu_by_fips = {
            e.county_fips: e
            for e in db.query(CountyEducation).filter(CountyEducation.county_fips.in_(county_fips_list)).all()
        }
        for county in counties:
            edu = edu_by_fips.get(county.fips)
            props = {"fips": county.fips, "name": county.name, "has_data": False}
            if edu is not None and county.geometry_geojson:
                count = getattr(edu, attr)
                if count is not None and edu.population_25_plus:
                    props.update({
                        "has_data": True,
                        "value": count / edu.population_25_plus,
                        "unit": unit,
                        "raw_count": count,
                        "raw_total": edu.population_25_plus,
                        "vintage": edu.vintage,
                        "source_url": edu.source_url,
                    })
                    counties_with_data += 1
                    state_numerator += count
                    state_denominator += edu.population_25_plus
            _append_demographic_feature(features, county, props)
    else:
        soc_by_fips = {
            s.county_fips: s
            for s in db.query(CountySocioeconomic).filter(CountySocioeconomic.county_fips.in_(county_fips_list)).all()
        }
        # Only needed to population-weight median_income's own statewide
        # figure below (a median can't be summed across counties into a
        # larger median the way a rate's real numerator/denominator can --
        # see state_numerator/state_denominator's own comment -- so this
        # uses each county's real population as a weight instead, same
        # population CountyEthnicity already carries for every county).
        population_by_fips = {
            e.county_fips: e.total_population
            for e in db.query(CountyEthnicity.county_fips, CountyEthnicity.total_population)
            .filter(CountyEthnicity.county_fips.in_(county_fips_list))
            .all()
        }
        median_income_weighted_sum = 0
        median_income_weight_total = 0
        for county in counties:
            soc = soc_by_fips.get(county.fips)
            props = {"fips": county.fips, "name": county.name, "has_data": False}
            if soc is not None and county.geometry_geojson:
                numerator = getattr(soc, numerator_attr)
                denominator = getattr(soc, denominator_attr) if denominator_attr else None
                if subcategory == "employment_rate":
                    # the employed share of the civilian labor force: labor force minus unemployed
                    numerator = (
                        soc.civilian_labor_force - soc.unemployed
                        if soc.civilian_labor_force is not None and soc.unemployed is not None else None
                    )
                if subcategory == "median_income":
                    if numerator is not None:
                        props.update({
                            "has_data": True, "value": numerator, "unit": unit,
                            "vintage": soc.vintage, "source_url": soc.source_url,
                        })
                        counties_with_data += 1
                        population = population_by_fips.get(county.fips)
                        if population:
                            median_income_weighted_sum += numerator * population
                            median_income_weight_total += population
                elif numerator is not None and denominator:
                    props.update({
                        "has_data": True,
                        "value": numerator / denominator,
                        "unit": unit,
                        "raw_count": numerator,
                        "raw_total": denominator,
                        "vintage": soc.vintage,
                        "source_url": soc.source_url,
                    })
                    counties_with_data += 1
                    state_numerator += numerator
                    state_denominator += denominator
            _append_demographic_feature(features, county, props)

    summary = {
        "category": category,
        "subcategory": subcategory,
        "label": label,
        "unit": unit,
        "counties_with_data": counties_with_data,
        "counties_total": len(counties),
    }
    # A real, population/universe-weighted statewide rate -- well-defined
    # for every subcategory except median_income (a median can't be summed
    # across counties into a larger median without the underlying
    # household-level data, which this app doesn't have).
    if subcategory != "median_income" and state_denominator:
        summary["statewide_value"] = state_numerator / state_denominator
        summary["statewide_raw_count"] = state_numerator
        summary["statewide_raw_total"] = state_denominator
    # median_income's own statewide figure instead: a real,
    # population-weighted AVERAGE of each county's own real median (never
    # a fabricated number, but also never claimed to be a true statewide
    # median -- disclosed as such in this field's own name rather than
    # reusing statewide_value, which every other subcategory uses for a
    # real rate). No raw_count/raw_total pair -- a dollar figure isn't
    # "N out of some total" the way a population share or rate is.
    elif subcategory == "median_income" and median_income_weight_total:
        summary["statewide_weighted_average"] = median_income_weighted_sum / median_income_weight_total

    return JSONResponse({"type": "FeatureCollection", "features": features, "summary": summary})


def _append_demographic_feature(features: list, county: County, props: dict) -> None:
    if not county.geometry_geojson:
        return
    geom = json.loads(county.geometry_geojson)["features"][0]["geometry"]
    features.append({"type": "Feature", "geometry": geom, "properties": props})


# Cached raw precinct rows (not yet scoped to one office) -- district_turnout
# itself is cheap to recompute per office_type from these, so only the real
# HTTP fetch to Alaska's own live precinct CSV needs the TTL, matching
# AlaskaResultsProvider's own _PAGE_CACHE_TTL_SECONDS-style caching (a
# separate cache from that provider's, since this route has no access to
# the live_updater.py polling loop's own long-lived provider instance).
_AK_TURNOUT_CACHE_TTL_SECONDS = 5 * 60.0
# Cached per stage ("general" / "primary"): the general and primary precinct files are different documents.
_ak_turnout_rows_cache: dict[bool, tuple[float, list[alaska_client.PrecinctChoiceRow]]] = {}


@router.get("/api/state/{fips}/ak-district-turnout")
async def ak_district_turnout(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Real expected-vote-counted estimate per Alaska State House District
    for one race (see alaska_client.expected_vote_counted's docstring): a
    real, comparable-election statewide expected-turnout figure (the same
    2022 baseline this app already uses for "expected votes left"
    elsewhere -- see turnout_service.project_expected_turnout_for_race)
    apportioned across districts by each district's own real current
    registered-voter share, compared against real ballots counted so far.
    A genuine, working alternative to Alaska's own Reporting_flag field,
    which is confirmed live to never read "1" anywhere in Alaska's current
    feed, for any precinct or any contest.

    Its own small endpoint (not folded into counties.geojson) since it
    needs Alaska's real precinct CSV fetched fresh -- no other state's
    per-district display has an equivalent real data source to fetch.
    """
    if fips != ALASKA_FIPS:
        return {"available": False}
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")
    if not alaska_client.is_supported_office(race.office.type):
        return {"available": False}

    expected_statewide_votes = turnout_service.project_expected_turnout_for_race(db, race, year=2022)
    if expected_statewide_votes is None:
        return {"available": False}

    now = time.monotonic()
    general = race.election_type == ElectionType.GENERAL        # a general race is read from the general-election precinct file, a primary from the primary one
    cached = _ak_turnout_rows_cache.get(general)
    if cached is None or now - cached[0] > _AK_TURNOUT_CACHE_TTL_SECONDS:
        try:
            # The same TLS context the Alaska results provider uses: elections.alaska.gov's intermediate certificate is not in the default bundle (see alaska_client.ssl_context).
            async with httpx.AsyncClient(timeout=20.0, verify=alaska_client.ssl_context()) as client:
                csv_text = await alaska_client.fetch_precinct_csv(client, general=general)
        except httpx.HTTPError:
            return {"available": False}
        cached = _ak_turnout_rows_cache[general] = (now, alaska_client.parse_precinct_csv(csv_text))

    turnout = alaska_client.district_turnout(cached[1], race.office.type)
    expected = alaska_client.expected_vote_counted(turnout, expected_statewide_votes)
    return {
        "available": True,
        "expected_statewide_votes": expected_statewide_votes,
        "districts": {
            district_number: {
                "ballots_counted": turnout[district_number].ballots_counted,
                "registered_voters": turnout[district_number].registered_voters,
                # The estimate is a 2022 baseline split by registration, so a district that turns out more than the baseline predicts
                # would read "108% counted". Counted vote can never be more than all of the vote, so display at most 100% (and expect at least what is counted).
                "expected_votes": max(e.expected_votes, turnout[district_number].ballots_counted),
                "expected_vote_counted_pct": None if e.pct_counted is None else min(1.0, e.pct_counted),
            }
            for district_number, e in expected.items()
        },
    }


_DISTRICT_GEOMETRY_CACHE: dict[tuple[str, bool], tuple[int, dict]] = {}


def _round_coords(coords, places=5):
    if isinstance(coords[0], (int, float)):
        return [round(coords[0], places), round(coords[1], places)]
    return [_round_coords(c, places) for c in coords]


def _district_geometry(district_fips: str, geometry_geojson: str, use_2024: bool) -> dict:
    """A district's boundary for the map, parsed once per process and rounded to 5 decimal places (~1 m): the
    stored coordinates carry ~14 digits, which made a Texas district list ~16 MB of JSON re-parsed and
    re-serialized on every request. Keyed by the stored string's hash, so a re-seeded boundary is picked up."""
    key = (district_fips, use_2024)
    digest = hash(geometry_geojson)
    cached = _DISTRICT_GEOMETRY_CACHE.get(key)
    if cached is not None and cached[0] == digest:
        return cached[1]
    geom = json.loads(geometry_geojson)["features"][0]["geometry"]
    geom = {"type": geom["type"], "coordinates": _round_coords(geom["coordinates"])}
    _DISTRICT_GEOMETRY_CACHE[key] = (digest, geom)
    return geom


# ---- House district lists (CODEBASE_AUDIT.md A11) --------------------------------------------------------------------------------
# A district list is mostly immovable geometry (8.6 MB for California or Texas) plus a few small fields that change with the election (status, close times, key
# race). It used to be rebuilt and re-serialized in full on every request (json.dumps was ~87% of a warm Texas request). Now:
#   * each district's geometry is parsed, rounded and serialized ONCE per process and kept as text; a response is those texts joined, never re-encoded;
#   * /districts/geometry.geojson serves the geometry + static properties with an ETag (a revalidation answers 304 with no body);
#   * /districts/statuses.json serves only the changing fields (a few KB);
#   * /districts.geojson (the original combined shape) stays for existing consumers and is assembled from the same cached texts.
_DISTRICT_PREPARED: dict[tuple[str, bool, bool], dict] = {}
_DISTRICT_STATUS_FIELDS = ("status", "next_poll_close_et", "is_key_race", "poll_close_split")


def _district_seed_token(fips: str, use_2024: bool) -> str | None:
    """The fingerprint the district seeder recorded when it last wrote this state's geometry (None if unknown): geometry is current while it is unchanged."""
    from app.geo.load_boundaries import _read_seed_stamp

    return _read_seed_stamp().get(f"2024:{fips}" if use_2024 else fips)


def _district_rows(db: Session, fips: str, use_2024: bool):
    """The state's district rows WITHOUT their geometry text (which is ~8 MB for Texas); seeds the table first if needed."""
    from sqlalchemy.orm import defer

    if use_2024:
        seed_2024_districts_for_state(db, fips)
        model = District2024
    else:
        seed_districts_for_state(db, fips)
        model = District
    return db.query(model).options(defer(model.geometry_geojson)).filter(model.state_fips == fips).all(), model


def _prepared_district_geometry(db: Session, fips: str, use_2024: bool, rows, model, overview: bool = False) -> dict:
    """{'token', 'geometry_text': {district fips: compact JSON of its rounded geometry}} parsed once per process. Reused while the seeder's token for the state is
    unchanged; with no token (never stamped) the stored geometry is re-read and compared by digest so a re-seeded boundary is still picked up."""
    token = _district_seed_token(fips, use_2024)
    cache_key = (fips, use_2024, overview)
    prepared = _DISTRICT_PREPARED.get(cache_key)
    if prepared is not None and token is not None and prepared["token"] == token and prepared["fips"] == {r.fips for r in rows}:
        return prepared
    texts: dict[str, str] = {}
    digest = []
    source_rows = db.query(model.fips, model.geometry_geojson).filter(model.state_fips == fips, model.geometry_geojson.isnot(None)).all()
    if overview:
        from app.services.district_overview import geometry_texts

        texts = geometry_texts(fips, use_2024, source_rows)
    for row in source_rows:
        digest.append((row.fips, hash(row.geometry_geojson)))
        if overview:
            continue
        if prepared is not None and token is None and prepared.get("digest") and dict(prepared["digest"]).get(row.fips) == hash(row.geometry_geojson):
            texts[row.fips] = prepared["geometry_text"][row.fips]
            continue
        geom = json.loads(row.geometry_geojson)["features"][0]["geometry"]
        texts[row.fips] = json.dumps({"type": geom["type"], "coordinates": _round_coords(geom["coordinates"])}, separators=(",", ":"))
    from app.geo.display_geometry import prepare_collection

    keys = list(texts)
    collection = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": json.loads(texts[key])} for key in keys]}
    stitched = prepare_collection(collection)
    if stitched is not collection:
        texts = {key: json.dumps(feature["geometry"], separators=(",", ":"))
                 for key, feature in zip(keys, stitched["features"])}
    prepared = {"token": token, "fips": {r.fips for r in rows}, "digest": digest, "geometry_text": texts}
    _DISTRICT_PREPARED[cache_key] = prepared
    return prepared


def _district_static_props(row) -> dict:
    return {"fips": row.fips, "district_number": row.district_number, "name": row.name, "is_at_large": row.is_at_large, "cook_pvi": row.cook_pvi}


def _district_status_props(db: Session, fips: str, rows, office_type: OfficeType, use_2024: bool) -> dict[str, dict]:
    """The fields that change with the election, per district (the same values the combined endpoint always carried)."""
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)
    # Batched instead of one Office lookup + one Race query per district (the same fix as _state_summaries).
    offices = db.query(Office).filter(Office.state_fips == fips, Office.type == office_type).all()
    office_by_district = {o.district: o for o in offices}
    races_by_office_id: dict[int, list[Race]] = {}
    office_ids = [o.id for o in offices]
    if office_ids:
        for r in db.query(Race).filter(Race.office_id.in_(office_ids)).all():
            races_by_office_id.setdefault(r.office_id, []).append(r)
    out: dict[str, dict] = {}
    district_general: dict[str, list[Race]] = {}
    district_closes: dict[str, list[PollClose]] = {}
    from app.services.district_timezones import zones_for_state

    district_zones = zones_for_state(db, fips, [r.fips for r in rows], use_2024)
    for district in rows:
        office = office_by_district.get(district.district_number)
        # A district's own close time(s), not the whole state's split status (see calendar_service.poll_closes_for_district).
        district_poll_closes = calendar_service.poll_closes_for_district(db, fips, district.fips, poll_closes, use_2024, zones=district_zones.get(district.fips, set()))
        races = races_by_office_id.get(office.id, []) if office else []
        if races:
            status, next_close, next_close_election_date = calendar_service.overall_status_toward_seat(races, district_poll_closes, now)
        else:
            status, next_close, next_close_election_date = "NO_DATA", None, None
        out[district.fips] = {
            "status": status,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "is_key_race": _key_race(db, office),
            "poll_close_split": calendar_service.split_disclosure(next_close_election_date, district_poll_closes),
        }
        general = election_night_summary.displayed_general(races)
        if general:
            district_closes[district.fips] = district_poll_closes
            district_general[district.fips] = general
    if district_general:
        flat = [r for races in district_general.values() for r in races]
        owner = {r.id: fips for fips, races in district_general.items() for r in races}
        by_race = election_night_summary.summaries_for(db, flat, lambda r: district_closes[owner[r.id]], now)
        for fips, races in district_general.items():
            combined = election_night_summary.combine([by_race[r.id] for r in races])
            if combined is not None:
                combined["election_year"] = races[0].election_date.year
                combined["election_type"] = "GENERAL"
                out[fips]["election_result"] = combined
    return out


def _district_context(db: Session, fips: str, office_type: OfficeType, overview: bool = False):
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    use_2024 = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    rows, model = _district_rows(db, fips, use_2024)
    prepared = _prepared_district_geometry(db, fips, use_2024, rows, model, overview)
    shown = [r for r in rows if r.fips in prepared["geometry_text"]]          # a district with no stored geometry is not drawn (as before)
    return use_2024, shown, prepared


def _feature_collection_bytes(features: list[str]) -> bytes:
    return ('{"type":"FeatureCollection","features":[' + ",".join(features) + "]}").encode("utf-8")


@router.get("/api/state/{fips}/districts/geometry.geojson")
def state_districts_geometry(request: Request, fips: str, office_type: OfficeType = Query(default=OfficeType.HOUSE), overview: bool = Query(default=False), db: Session = Depends(get_db)):
    """The district boundaries + the properties that do not change with the election (fips, number, name, at-large, Cook PVI), with a strong ETag. The
    frontend pairs it with /districts/statuses.json; a revalidation of unchanged geometry costs a 304 and no body."""
    import hashlib

    from fastapi.responses import Response

    use_2024, shown, prepared = _district_context(db, fips, office_type, overview)
    static = [json.dumps(_district_static_props(r), separators=(",", ":")) for r in shown]
    etag = '"' + hashlib.md5((str(prepared["token"]) + "|" + str(use_2024) + "|" + str(overview) + "|" + "|".join(static)).encode("utf-8") + b"|" + str(sorted(prepared["digest"])).encode("utf-8")).hexdigest() + '"'
    headers = {"ETag": etag, "Cache-Control": "public, max-age=300"}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    features = [f'{{"type":"Feature","geometry":{prepared["geometry_text"][r.fips]},"properties":{props}}}' for r, props in zip(shown, static)]
    return Response(content=_feature_collection_bytes(features), media_type="application/json", headers=headers)


@router.get("/api/state/{fips}/districts/statuses.json")
def state_districts_statuses(fips: str, office_type: OfficeType = Query(default=OfficeType.HOUSE), db: Session = Depends(get_db)):
    """{district fips: status fields} -- the small, changing half of the district list (see state_districts_geojson for the fields)."""
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    use_2024 = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    rows, _model = _district_rows(db, fips, use_2024)
    return JSONResponse({"statuses": _district_status_props(db, fips, rows, office_type, use_2024)}, headers={"Cache-Control": "no-cache"})


@router.get("/api/state/{fips}/districts.geojson")
def state_districts_geojson(
    fips: str, office_type: OfficeType = Query(default=OfficeType.HOUSE), db: Session = Depends(get_db)
):
    """US House district boundaries for a state, each tagged with its own race status/key-race flag (mirrors the national map's per-state rollup, just computed
    per district instead -- every district has its own Office/Race rows, unlike Senate/Governor's single statewide race). A state with only one district
    (is_at_large) is still returned normally here; the frontend decides to skip straight to that district's county view.

    office_type defaults to the regular-cycle HOUSE race per district. Also accepts HOUSE_SPECIAL, which shows 2024-election district boundaries instead of
    House's current-cycle ones in the ~10 states that redrew mid-decade (MID_DECADE_REDISTRICTED_STATES) -- everywhere else the two geometries are identical.
    A regular House view and HOUSE_SPECIAL both show every real district (a state's non-competitive districts are still real, gray/NO_DATA); the frontend keeps
    a NO_DATA district un-clickable (isNoDataDistrict in map_app.js).

    The original combined shape, kept for existing consumers: assembled from the cached geometry texts plus the statuses, never by re-encoding coordinates.
    """
    from fastapi.responses import Response

    use_2024, shown, prepared = _district_context(db, fips, office_type)
    statuses = _district_status_props(db, fips, shown, office_type, use_2024)
    features = []
    for r in shown:
        props = {**_district_static_props(r), **statuses[r.fips]}
        features.append(f'{{"type":"Feature","geometry":{prepared["geometry_text"][r.fips]},"properties":{json.dumps(props, separators=(",", ":"))}}}')
    return Response(content=_feature_collection_bytes(features), media_type="application/json")


@router.get("/api/state/{fips}/district/{district_fips}/races")
def district_races(
    fips: str,
    district_fips: str,
    election_type: ElectionType | None = Query(default=None),
    office_type: OfficeType = Query(default=OfficeType.HOUSE),
    db: Session = Depends(get_db),
):
    """Races for a single House district — same shape as /api/state/{fips}/races,
    scoped to one district's Office instead of a whole state's statewide office.
    office_type defaults to HOUSE; also accepts HOUSE_SPECIAL (see
    state_districts_geojson's docstring)."""
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    district = db.get(District, district_fips)
    if district is None or district.state_fips != fips:
        raise HTTPException(status_code=404, detail="Unknown district")

    office = (
        db.query(Office)
        .filter(Office.state_fips == fips, Office.type == office_type, Office.district == district.district_number)
        .first()
    )
    if office is None:
        return []

    q = db.query(Race).filter(Race.office_id == office.id)
    if election_type is not None:
        q = q.filter(Race.election_type == election_type)
    races = q.all()

    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)
    use_2024_boundaries = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    # This district's own real close time(s) -- see poll_closes_for_district's
    # own docstring for why a district's disclosure shouldn't just inherit
    # its whole state's split status.
    district_poll_closes = calendar_service.poll_closes_for_district(
        db, fips, district_fips, poll_closes, use_2024_boundaries
    )

    out = []
    for r in races:
        next_close = calendar_service.effective_poll_close_et(r.election_date, district_poll_closes)
        out.append({
            "id": r.id,
            "office_type": r.office.type.value,
            "district": r.office.district,
            "title": r.office.title,
            "election_type": r.election_type.value,
            "party": r.party,
            "is_runoff": r.is_runoff,
            "is_special": r.is_special,
            "senate_class": _senate_cycle(db, r.office)[0],
            "is_special_election": _senate_cycle(db, r.office)[1],
            "is_key_race": _key_race(db, r.office),
            "election_date": r.election_date.isoformat(),
            "status": calendar_service.effective_status(r, district_poll_closes, now).value,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "poll_close_split": calendar_service.split_disclosure(r.election_date, district_poll_closes),
        })
    return out


@router.get("/api/state/{fips}/state-house-districts.geojson")
def state_house_districts_geojson(fips: str, db: Session = Depends(get_db)):
    """Alaska's real 40 State House Districts (OfficeType.STATE_HOUSE),
    each with its OWN real Office/Race -- unlike Senate/House/Governor's
    single shared statewide race that AlaskaHouseDistrict also backs as a
    "county" substitute (see district_counties_geojson's own Alaska
    branch). Mirrors state_districts_geojson's own shape/status logic,
    minus the fields AlaskaHouseDistrict genuinely has no equivalent of
    (fips, is_at_large, cook_pvi -- see that model's own docstring) and
    the mid-decade-redistricting 2024-boundary branch (not applicable:
    Alaska's own real 2022 court-ordered map is still current).

    Alaska-only for now (state_fips must be "02") -- no other state has
    any STATE_HOUSE data, so this 404s rather than returning an empty,
    misleading FeatureCollection for anywhere else.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    if fips != "02":
        raise HTTPException(status_code=404, detail="State House districts are only modeled for Alaska right now")

    seed_ak_house_districts(db)
    districts = db.query(AlaskaHouseDistrict).all()

    offices = db.query(Office).filter(Office.state_fips == fips, Office.type == OfficeType.STATE_HOUSE).all()
    office_by_district = {o.district: o for o in offices}
    races_by_office_id: dict[int, list[Race]] = {}
    office_ids = [o.id for o in offices]
    if office_ids:
        for r in db.query(Race).filter(Race.office_id.in_(office_ids)).all():
            races_by_office_id.setdefault(r.office_id, []).append(r)

    # Alaska has no real split-timezone polling complexity the way a
    # multi-region state does (see poll_closes_for_district's own
    # docstring for why that function exists at all) -- the whole state's
    # own real poll-close list applies uniformly to every district here.
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)

    # The same election-night shading the U.S. House district map carries (see _district_status_props): each district's general-election
    # leader / called winner, so the overview is filled by who is ahead instead of only by status.
    general_by_district = {d.district_number: election_night_summary.displayed_general(races_by_office_id.get(office_by_district[d.district_number].id, []))
                           for d in districts if d.district_number in office_by_district}
    flat_general = [r for races in general_by_district.values() for r in races]
    race_summaries = election_night_summary.summaries_for(db, flat_general, lambda r: poll_closes, now) if flat_general else {}

    features = []
    for district in districts:
        if not district.geometry_geojson:
            continue
        office = office_by_district.get(district.district_number)
        races = races_by_office_id.get(office.id, []) if office else []
        if races:
            status, next_close, next_close_election_date = calendar_service.overall_status_toward_seat(
                races, poll_closes, now
            )
        else:
            status, next_close, next_close_election_date = "NO_DATA", None, None
        election_result = None
        general = general_by_district.get(district.district_number)
        if general:
            election_result = election_night_summary.combine([race_summaries[r.id] for r in general])
            if election_result is not None:
                election_result["election_year"] = general[0].election_date.year
                election_result["election_type"] = "GENERAL"

        # Share of this district's precincts counted (Alaska's feed reports precincts, see alaska_client.district_pct_reporting): the displayed general race's own figure,
        # absent when no votes are in yet so the tooltip shows nothing instead of a bare 0%.
        pct_reporting = None
        for race in general_by_district.get(district.district_number) or []:
            snaps = race_calling_service.statewide_latest_snapshots(db, race.id)
            if any(s.votes for s in snaps):
                pct_reporting = max((s.pct_reporting or 0.0 for s in snaps), default=0.0)

        geom = json.loads(district.geometry_geojson)["features"][0]["geometry"]
        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "district_number": district.district_number,
                "name": district.name,
                "status": status,
                **({"pct_reporting": pct_reporting, "reporting_basis": "precincts"} if pct_reporting is not None else {}),
                "next_poll_close_et": next_close.isoformat() if next_close else None,
                "is_key_race": _key_race(db, office),
                "poll_close_split": calendar_service.split_disclosure(next_close_election_date, poll_closes),
                **({"election_result": election_result} if election_result is not None else {}),
            },
        })

    return JSONResponse({"type": "FeatureCollection", "features": features}, headers={"Cache-Control": "no-cache"})


@router.get("/api/state/{fips}/state-house-district/{district_number}/races")
def state_house_district_races(fips: str, district_number: str, db: Session = Depends(get_db)):
    """Races for a single Alaska State House district -- same shape as
    district_races, keyed directly by AlaskaHouseDistrict.district_number
    (no district_fips indirection: that model has no .fips field at all,
    see its own docstring) and with office_type fixed to STATE_HOUSE
    (there's only ever the one office type per district here)."""
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    if fips != "02":
        raise HTTPException(status_code=404, detail="State House districts are only modeled for Alaska right now")
    district = db.get(AlaskaHouseDistrict, district_number)
    if district is None:
        raise HTTPException(status_code=404, detail="Unknown State House district")

    office = (
        db.query(Office)
        .filter(Office.state_fips == fips, Office.type == OfficeType.STATE_HOUSE, Office.district == district_number)
        .first()
    )
    if office is None:
        return []

    races = db.query(Race).filter(Race.office_id == office.id).all()
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)

    out = []
    for r in races:
        next_close = calendar_service.effective_poll_close_et(r.election_date, poll_closes)
        out.append({
            "id": r.id,
            "office_type": r.office.type.value,
            "district": r.office.district,
            "title": r.office.title,
            "election_type": r.election_type.value,
            "party": r.party,
            "is_runoff": r.is_runoff,
            "is_special": r.is_special,
            "senate_class": _senate_cycle(db, r.office)[0],
            "is_special_election": _senate_cycle(db, r.office)[1],
            "is_key_race": _key_race(db, r.office),
            "election_date": r.election_date.isoformat(),
            "status": calendar_service.effective_status(r, poll_closes, now).value,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "poll_close_split": calendar_service.split_disclosure(r.election_date, poll_closes),
        })
    return out


@router.get("/api/state/{fips}/district/{district_fips}/counties.geojson")
def district_counties_geojson(
    fips: str,
    district_fips: str,
    race_id: int | None = None,
    office_type: OfficeType = Query(default=OfficeType.HOUSE),
    db: Session = Depends(get_db),
    include_geometry: bool = True,
):
    """County (or, for Maine, township) geometry clipped to a single House
    district's boundary, optionally joined to a race's county-level results —
    same result-shaping as state_counties_geojson, just scoped to a district's
    clipped county set instead of a whole state's. See counties_clipped_to_district
    for why the geometry itself is computed on demand rather than read from
    the (whole-county) County table. office_type defaults to HOUSE; also
    accepts HOUSE_SPECIAL, which clips to the district's 2024-election
    shape instead of House's current-cycle one in the ~10 mid-decade-redrawn
    states (see state_districts_geojson's docstring) — same district_fips
    GEOID either way, since a redraw doesn't change how many districts a
    state has, just their shape.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    race = db.get(Race, race_id) if race_id is not None else None
    if race_id is not None and (race is None or race.office.state_fips != fips or race.office.type != office_type):
        raise HTTPException(status_code=404, detail="Race does not belong to this district")

    if fips == ALASKA_FIPS:
        # Alaska's real US House seat is at-large -- the "district" IS the
        # whole state, exactly like Senate/Governor -- so its drill-down
        # must be identical to state_counties_geojson's (real State House
        # Districts, see AlaskaHouseDistrict's docstring), not this
        # endpoint's normal congressional-district-clipped-counties shape,
        # which would silently fall back to Alaska's 30 real boroughs
        # instead and make the House map disagree with Senate/Governor's
        # own district-level view for no real reason -- Alaska has no
        # congressional sub-geography to clip to in the first place.
        return state_counties_geojson(fips, race_id, db, include_geometry=include_geometry)

    use_2024_boundaries = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES

    # Same always-refresh reasoning as state_districts_geojson above — keep
    # the District table in sync with the current boundary sources before
    # validating the requested district against it.
    if use_2024_boundaries:
        seed_2024_districts_for_state(db, fips)
        district = db.get(District2024, district_fips)
    else:
        seed_districts_for_state(db, fips)
        district = db.get(District, district_fips)
    if district is None or district.state_fips != fips:
        raise HTTPException(status_code=404, detail="Unknown district")
    if race is not None and race.office.district != district.district_number:
        raise HTTPException(status_code=404, detail="Race does not belong to this district")

    clipped = counties_clipped_to_district(fips, district_fips, use_2024_boundaries=use_2024_boundaries)

    # Same N+1 fix as state_counties_geojson above — one query for the whole
    # race instead of one per county in the district.
    # The current row per county and candidate only: a long count keeps hundreds of thousands of history rows, and loading them all took half a minute.
    snapshots_by_county: dict[str, list[ResultSnapshot]] = race_calling_service.best_snapshots_by_county(db, race.id) if race is not None else {}
    advanced_names = _runoff_advanced_names(db, race) if race is not None else None
    is_blanket = _is_blanket_primary(race)
    # See state_counties_geojson's identical computation/comment: once the
    # race's own statewide result is real-final, every county shows ~0
    # votes left below regardless of that county's own possibly-stale row.
    race_is_final = race is not None and race_calling_service.is_statewide_final(db, race.id)

    # See state_counties_geojson's identical computation/comment.
    race_level_votes_left = None
    if race is not None and not race_is_final:
        statewide_latest_for_race = race_calling_service.statewide_latest_snapshots(db, race.id)
        if statewide_latest_for_race:
            statewide_most_recent = max(statewide_latest_for_race, key=lambda s: s.timestamp)
            statewide_is_final = all(s.is_final for s in statewide_latest_for_race)
            race_level_votes_left, _ = _race_level_expected_votes_left(
                db, race, statewide_latest_for_race, statewide_is_final, statewide_most_recent.pct_reporting
            )
    pending_apportionment: list[tuple[dict, int]] = []
    statewide_votes_so_far = 0

    # District-wide fallback: some races (e.g. special elections whose feed
    # only ever published one certified county_fips-NULL total, never a
    # per-county breakdown — CA-01/CA-14's special elections are the case
    # that surfaced this) have a real, final, sourced result at the district
    # level but zero county-level ResultSnapshot rows. Leaving the whole
    # district gray in that case reads as "no results" even though a real
    # result exists, so fall back to shading every county in the district
    # with that district-wide result, but only once that result is FINAL (see the check below) — flagged `district_wide_only` so the
    # tooltip can disclose it's not a county-specific number rather than
    # implying county-level precision that was never sourced.
    district_wide_props: dict | None = None
    if race is not None and not snapshots_by_county:
        district_snaps = race_calling_service.statewide_latest_snapshots(db, race.id)
        if district_snaps:
            # See state_counties_geojson's identical comment -- most
            # authoritative snapshot per candidate, not simply latest by
            # timestamp.
            latest = sorted(
                race_calling_service.best_snapshot_per_candidate(district_snaps).values(),
                key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0,
                reverse=True,
            )
            leader = latest[0]
            has_started = any(s.votes for s in latest) or bool(leader.pct_reporting)
            # Only a FINAL district-wide result may stand in for its counties. While the count is still coming in, a district total is not any county's
            # result (election night 2026-11-03: Indiana districts had every county shaded when one county had reported), so those counties stay unshaded
            # until a county's own row exists.
            if has_started and (race_is_final or leader.is_final):
                ranked_pct = [s.vote_pct for s in latest if s.vote_pct is not None]
                margin = ranked_pct[0] - ranked_pct[1] if len(ranked_pct) >= 2 else None
                district_wide_props = {
                    "has_results": True,
                    "leading_candidate": leader.candidate.name,
                    "leading_party": leader.candidate.party,
                    "leading_vote_pct": leader.vote_pct,
                    "margin": margin,
                    "pct_reporting": leader.pct_reporting,
                    "is_final": leader.is_final,
                    "candidates": _sorted_candidates(latest, advanced_names, is_blanket),
                    "district_wide_only": True,
                    # See state_counties_geojson's identical field for the
                    # real, disclosed scope/method this estimate uses.
                    "votes_left": (
                        0 if race_is_final else _precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting)
                    ),
                }
                vote_shares.restate_leader(district_wide_props)

    features = []
    for _, row in clipped.iterrows():
        # Stable boundaries can be retained by the browser while result
        # properties refresh. Avoid rebuilding and transmitting coordinates.
        geom = row["geometry"].__geo_interface__ if include_geometry else None
        county_fips = row["GEOID"]

        props = {"fips": county_fips, "name": row["DISPLAY_NAME"], "has_results": False}
        if race is not None and district_wide_props is not None:
            props.update(district_wide_props)
        elif race is not None:
            snapshots = snapshots_by_county.get(county_fips, [])
            if snapshots:
                # See state_counties_geojson's identical comment -- most
                # authoritative snapshot per candidate, not simply latest
                # by timestamp.
                latest = sorted(
                    race_calling_service.best_snapshot_per_candidate(snapshots).values(),
                    key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0,
                    reverse=True,
                )
                leader = latest[0]
                # See state_counties_geojson's identical check for why —
                # a source's 0%-reporting/all-zero county row (a race that
                # hasn't happened yet) must not render as a real razor-thin
                # tie.
                has_started = any(s.votes for s in latest) or bool(leader.pct_reporting)
                ranked_pct = [s.vote_pct for s in latest if s.vote_pct is not None]
                margin = ranked_pct[0] - ranked_pct[1] if len(ranked_pct) >= 2 else None
                county_votes_so_far = sum(s.votes for s in latest if s.votes is not None)

                # See state_counties_geojson's identical logic/comments.
                if race_is_final:
                    county_votes_left = 0
                else:
                    county_votes_left = _precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting)
                    statewide_votes_so_far += county_votes_so_far

                props.update({
                    "has_results": has_started,
                    "leading_candidate": leader.candidate.name,
                    "leading_party": leader.candidate.party,
                    "leading_vote_pct": leader.vote_pct,
                    "margin": margin,
                    "pct_reporting": leader.pct_reporting,
                    "is_final": leader.is_final,
                    "candidates": _sorted_candidates(latest, advanced_names, is_blanket),
                    "votes_left": county_votes_left,
                })
                vote_shares.restate_leader(props)
                # Alaska never reaches this function at all (see the
                # ALASKA_FIPS delegation to state_counties_geojson above),
                # so no fips guard is needed here the way that function has
                # one.
                if county_votes_left is None and has_started:
                    pending_apportionment.append((props, county_votes_so_far))

        features.append({"type": "Feature", "geometry": geom, "properties": props})

    for props, county_votes_so_far in pending_apportionment:
        props["votes_left"] = _apportioned_county_votes_left(
            race_level_votes_left, county_votes_so_far, statewide_votes_so_far
        )

    if race is not None:
        _apply_runoff_estimate_to_counties(db, race, features)

    return JSONResponse({"type": "FeatureCollection", "features": features})


def _apply_runoff_estimate_to_counties(db: Session, race: Race, features: list[dict]) -> None:
    """Where early votes post before precincts (app/services/early_first_estimate.py), the parish map and hover boxes show the same estimate as the parish cards. The
    precinct-share figure they would otherwise carry is wrong while early votes are in and hardly any precinct is (millions of "votes left" in one parish)."""
    by_county = early_first_estimate.remaining_by_parish(db, race)
    for feature in features if by_county else []:
        props = feature["properties"]
        counted = sum(c.get("votes") or 0 for c in props.get("candidates") or [])
        found = early_first_estimate.vote_estimate(by_county, counted, props.get("pct_reporting"), bool(props.get("is_final")), props["fips"])
        if found is None:
            continue
        props["votes_left"], props["expected_votes"] = found[0], counted + found[0]
        if counted:
            props["pct_reporting"] = found[1]
        else:
            props["votes_left_estimated"] = True


def _place_dict(p: Place) -> dict:
    return {
        "fips": p.fips,
        "name": p.name,
        "lat": p.lat,
        "lon": p.lon,
        "population": p.population,
        "is_capital": p.is_capital,
    }


@router.get("/api/state/{fips}/places")
def state_places(
    fips: str,
    limit: int = Query(default=STATEWIDE_TOP_N, ge=1, le=30),
    db: Session = Depends(get_db),
):
    """This state's map-pin cities: its top `limit` (default 10, see
    STATEWIDE_TOP_N) most populous places plus its capital (see
    app/geo/load_places.py) -- annotated with cluster membership (see
    app/services/city_cluster_service.py) so the frontend knows, at the
    state's default zoom, which pins are a metro cluster's lone
    representative vs. a member only revealed once the map is zoomed in on
    that area. `limit` lets the frontend ask for more pins once collapsing
    a sidebar has freed up real map width -- see map_app.js's
    desiredCityLimit; the default stays exactly the original top 10 for
    everyone who's never touched a sidebar toggle.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    places = db.query(Place).filter(Place.state_fips == fips).all()
    if not places and db.query(Place.fips).first() is None:  # one load fills every state; a city with a local election has none of its own
        load_places(db)
        places = db.query(Place).filter(Place.state_fips == fips).all()

    selected = select_top_places(places, limit)
    clustered = city_cluster_service.cluster_places([_place_dict(p) for p in selected], city_cluster_service.TERRITORY_CLUSTER_RADIUS_KM.get(fips, city_cluster_service.CLUSTER_RADIUS_KM))
    return clustered


@router.get("/api/state/{fips}/districts/places")
def districts_overview_places(
    fips: str,
    office_type: OfficeType = Query(default=OfficeType.HOUSE),
    db: Session = Depends(get_db),
):
    """The city pins for the statewide House overview: every district's own top DISTRICT_TOP_N places plus the capital (the same rule district_places applies to one district), each place once, clustered at
    a radius scaled to the state so only pins that would sit on top of each other merge. Built per state once and cached on disk (app/geo/district_places_index.py)."""
    from app.geo import district_places_index

    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    use_2024_boundaries = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    index = district_places_index.district_index(db, fips, use_2024_boundaries)
    places = district_places_index.overview_places(index)
    if not places:
        return []
    lats, lons = [p["lat"] for p in places], [p["lon"] for p in places]
    radius = city_cluster_service.district_cluster_radius_km(min(lons), min(lats), max(lons), max(lats))
    return city_cluster_service.cluster_places(places, radius)


@router.get("/api/state/{fips}/district/{district_fips}/places")
def district_places(
    fips: str,
    district_fips: str,
    office_type: OfficeType = Query(default=OfficeType.HOUSE),
    limit: int = Query(default=DISTRICT_TOP_N, ge=1, le=20),
    db: Session = Depends(get_db),
):
    """This district's own top `limit` (default 5, see DISTRICT_TOP_N)
    most populous places plus the state capital (one more if the capital
    falls within this district but isn't already in that top N by
    population) -- computed independently from the state-level top 10,
    not a filtered subset of it, since a district's biggest cities aren't
    necessarily anywhere near the state's overall top 10 (see
    select_top_places in app/geo/load_places.py). Candidates are every
    real place in the state (point-in-polygon against the same district
    geometry district_counties_geojson uses), not just the state's own
    top 10. `limit` mirrors state_places's -- see its docstring.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    use_2024_boundaries = office_type == OfficeType.HOUSE_SPECIAL and fips in MID_DECADE_REDISTRICTED_STATES
    places = db.query(Place).filter(Place.state_fips == fips).all()
    if not places and db.query(Place.fips).first() is None:  # one load fills every state; a city with a local election has none of its own
        load_places(db)
        places = db.query(Place).filter(Place.state_fips == fips).all()

    # Preserve split-city membership, but reuse the expensive geographic work
    # across requests and server restarts. This cache contains no vote data.
    from app.geo.district_city_cache import district_response, selected_places

    def build():
        districts_gdf = load_districts_2024(fips) if use_2024_boundaries else load_districts(fips)
        district_rows = districts_gdf[districts_gdf["GEOID"] == district_fips]
        if district_rows.empty:
            raise HTTPException(status_code=404, detail="Unknown district")
        district_geom = district_rows.iloc[0]["geometry"]
        # The trimmed shape loses small islands, which the county map draws (see load_boundaries._restore_islands): a city on them (Key West) is a member too.
        drawn = counties_clipped_to_district(fips, district_fips, use_2024_boundaries=use_2024_boundaries)
        district_geom = unary_union([district_geom, *drawn.geometry])
        selected = selected_places(places, district_geom, fips, limit)
        min_lon, min_lat, max_lon, max_lat = district_geom.bounds
        radius = city_cluster_service.district_cluster_radius_km(min_lon, min_lat, max_lon, max_lat)
        return city_cluster_service.cluster_places(selected, radius)

    return district_response(places, fips, district_fips, limit, use_2024_boundaries, build)


def _relevance_sort_key(candidate: Candidate, secondary) -> tuple:
    """Shared candidate-list sort key used everywhere a race's candidates
    are shown as a ranked list: a display image (including the local person
    placeholder) sorts before a missing reference, then by the real relevance signal this context
    already has on hand (live vote share, incumbency, live polling
    average, live fundraising, live market odds — see each call site).
    Never a fabricated ranking. `secondary` must already be oriented so
    ascending sort order means "most relevant first" (e.g. pass a negated
    percentage for a descending-percentage signal, or a tuple like
    `(not incumbent, name)` when there's no numeric signal at all).
    """
    # Replacing an unverified photo with the person icon must not demote a
    # leading candidate behind another candidate just because of photo rights.
    return (candidate.photo_url is None, secondary)


def _candidate_dict(
    s: ResultSnapshot,
    advanced_names: set[str] | None = None,
    suppress_winner: bool = False,
    projected_winner_name: str | None = None,
    projected_runoff_names: set[str] | None = None,
    projected_winner_math_clinched: bool = False,
    implied_final_winner_name: str | None = None,
    *, photo_urls: dict | None = None,
) -> dict:
    # A candidate can be flagged winner=True by the source data purely
    # because they led that particular contest, even when the office was
    # actually unresolved (it went to a runoff). If we know — from a real
    # runoff Race that actually exists for this office/party — who advanced,
    # that's a more accurate signal than the source's raw "winner" flag, so
    # it takes precedence rather than showing someone as having "won" a race
    # that in fact isn't decided yet.
    winner = s.winner
    # See _round_summary's own implied_final_winner_name computation --
    # only set at all when a certified/final count has nobody already
    # flagged winner, so this never overrides a real sourced result; the
    # advanced_names/suppress_winner checks right below still take final
    # precedence over it exactly like they already do over the raw
    # sourced flag above.
    if implied_final_winner_name is not None and s.candidate.name == implied_final_winner_name:
        winner = True
    advanced = s.advanced
    if advanced_names is not None and s.candidate.name in advanced_names:
        winner = False
        advanced = True
    # A blanket/jungle primary (California's top-two, Alaska's top-four) has
    # no single "winner" — the top finisher(s), of any party, simply advance
    # to the general. The source's per-candidate "advanced" flag already
    # reflects who that is, so just drop the misleading "winner" flag here.
    if suppress_winner:
        winner = False
    is_projected_winner = projected_winner_name is not None and s.candidate.name == projected_winner_name
    is_projected_runoff = bool(projected_runoff_names) and s.candidate.name in projected_runoff_names
    photo = s.candidate.photo_url
    if photo_urls is not None:
        if photo not in photo_urls:
            photo_urls[photo] = _versioned_photo_url(photo)
        photo = photo_urls[photo]
    else:
        photo = _versioned_photo_url(photo)
    return {
        "name": s.candidate.name,
        "party": s.candidate.party,
        "incumbent": s.candidate.incumbent,
        "photo_url": photo,
        "votes": s.votes,
        "vote_pct": s.vote_pct,
        "is_final": s.is_final,
        "winner": winner,
        "advanced": advanced,
        "withdrawn": s.candidate.withdrawn,
        # This app's own real-arithmetic projection (see
        # race_calling_service) — never set alongside a real winner/advanced
        # flag above (see _round_summary: only computed when call_state
        # rules those out), so the frontend can render distinct
        # "PROJECTED WINNER"/"ADVANCES TO RUNOFF" language rather than
        # implying a provider actually certified either outcome.
        "projected_winner": is_projected_winner,
        "projected_runoff": is_projected_runoff,
        # True when the projected_winner/projected_runoff flag above came
        # from pure real-vote arithmetic certainty (race_calling_service's
        # is_mathematically_clinched/is_majority_clinched/
        # top_n_clinched_indices), not a statistical prediction --
        # projected_runoff is always arithmetic-sourced today, but
        # projected_winner can also come from _ap_style_projected_winner's
        # real county-lean model (GENERAL races only), a genuine prediction
        # that must keep saying "PROJECTED WINNER" rather than "WINNER".
        # See map_app.js's candidateBadges.
        "math_clinched": (is_projected_winner and projected_winner_math_clinched) or is_projected_runoff,
    }


def _sorted_candidates(
    snapshots: list[ResultSnapshot],
    advanced_names: set[str] | None = None,
    suppress_winner: bool = False,
    projected_winner_name: str | None = None,
    projected_runoff_names: set[str] | None = None,
    projected_winner_math_clinched: bool = False,
    implied_final_winner_name: str | None = None,
    *, photo_urls: dict | None = None, other: bool = True,
) -> list[dict]:
    # A candidate who's since dropped out shouldn't appear in a "who's
    # running" roster — see Candidate.withdrawn. One who got votes all the same is part of the count and is listed.
    active = [s for s in snapshots if not s.candidate.withdrawn or (s.votes or 0) > 0]
    # Live results rank purely by real vote share, most votes first —
    # unlike _relevance_sort_key's photo-first tiering (used for the
    # pre-results ballot preview, where there's no vote data to rank by at
    # all), a candidate with a real photo but fewer votes must never
    # outrank one with more, since the whole point of a live results list
    # is showing who's actually leading. A candidate with no vote_pct yet
    # sorts last, same convention as everywhere else in this file.
    # candidate_list: the shares shown add to 100 and nobody is counted twice (app/services/vote_shares.py).
    return vote_shares.candidate_list([
        _candidate_dict(
            s, advanced_names, suppress_winner, projected_winner_name, projected_runoff_names,
            projected_winner_math_clinched, implied_final_winner_name, photo_urls=photo_urls,
        )
        for s in sorted(active, key=lambda s: -(s.vote_pct if s.vote_pct is not None else -1.0))
    ], other=other, state_fips=getattr(getattr(getattr(active[0].candidate, "race", None), "office", None), "state_fips", None) if active else None)


def _is_blanket_primary(race: "Race | None") -> bool:
    """True for a nonpartisan blanket/jungle primary (e.g. California's
    top-two, Alaska's top-four): no fixed party on the race itself. In this
    app's PRIMARY data, Race.party is only ever left None for a genuine
    blanket primary (ingestion always sets a specific party for ordinary/
    runoff primaries, even in runoff-heavy states like TX/OK/SC/SD) — so
    that alone identifies one among PRIMARY races. Requiring more than one
    candidate just excludes the degenerate single-candidate case; it
    deliberately does NOT require the candidates to span more than one real
    party, since a blanket primary can legitimately send two candidates of
    the same party to the general (e.g. two Democrats advancing from a
    safe-blue California district).

    Explicitly scoped to election_type == PRIMARY: a GENERAL race can also
    have party=None (e.g. a ballot measure's Yes/No race — see
    ingestion/load_ballot_measures.py — Yes/No isn't party-scoped either),
    and that must never be mistaken for a blanket primary, or its real
    "winner" (which side actually passed/prevailed) gets wrongly suppressed
    the same way an actual blanket primary's single-round "winner" concept
    is suppressed in favor of "advanced".
    """
    if race is None or race.election_type != ElectionType.PRIMARY or race.party is not None:
        return False
    if calendar_service.is_city_first_round(race) and any(s.winner for s in race_calling_service.statewide_latest_snapshots(object_session(race), race.id)):
        return False                                              # a city's first round won outright has a winner, like any election
    return len(race.candidates) > 1


def _runoff_advanced_names(db: Session, race: Race | None) -> set[str] | None:
    """Candidate names in the runoff race that followed this one, if any.

    Only meaningful for a non-runoff race that actually produced a runoff —
    used to correct the "winner" display on the first-round race (see
    _candidate_dict) without touching the stored data.

    Deliberately doesn't require the runoff to share this race's
    election_type: a nonpartisan blanket special election's decisive round
    is classified GENERAL (it *is* the election that seats the winner), even
    though its qualifying first round stays PRIMARY -- see the House
    (Special) map's CA-14/GA-13/GA-14/TX-18 races. is_runoff=True within
    the same office+party is what actually identifies "the runoff race
    that followed this one", not election_type parity.
    """
    if race is None or race.is_runoff:
        return None
    runoff = (
        db.query(Race)
        .filter(
            Race.office_id == race.office_id,
            Race.party == race.party,
            Race.is_runoff.is_(True),
        )
        .first()
    )
    if runoff is None:
        return None
    return {c.name for c in runoff.candidates}


def _precinct_ratio_votes_left(snapshots: list[ResultSnapshot], is_final: bool, pct_reporting: float | None) -> int | None:
    """Rough estimate of votes still outstanding, derived from real reported
    data (votes counted so far and the fraction of precincts reporting) —
    assumes turnout is roughly even across precincts, so this is a real,
    disclosed *estimate*, not a certified number. None (not a fabricated 0)
    whenever there isn't enough reported data yet to estimate from at all.
    """
    if is_final:
        return 0
    if any(getattr(s, "reporting_basis", None) in {"counties_reporting", "source_progress"} for s in snapshots):
        return None
    if not pct_reporting or pct_reporting <= 0:
        return None
    if pct_reporting >= 1.0:
        return 0
    total_votes = sum(s.votes for s in snapshots if s.votes is not None)
    if total_votes <= 0:
        return None
    return round(total_votes * (1 - pct_reporting) / pct_reporting)


def _apportioned_county_votes_left(
    race_level_votes_left: int | None, county_votes_so_far: int, statewide_votes_so_far: int
) -> int | None:
    """Real, disclosed fallback for a county with no usable precinct-ratio
    signal of its own (see _precinct_ratio_votes_left's "None, not a
    fabricated 0" rule -- e.g. a source whose per-county reporting-percent
    field never populates at all, the same real gap Alaska's per-precinct
    Reporting_flag has, confirmed live to also affect Wyoming's per-county
    "Counties Reporting: N of 23" figure, which is genuinely a STATEWIDE
    count of fully-certified counties, not a per-county completion ratio).

    Splits the race's own real, already-computed expected-votes-left figure
    (see _race_level_expected_votes_left) across counties proportional to
    each county's own real share of votes counted so far -- the same real
    apportionment principle as Alaska's own expected_vote_counted (splits a
    real statewide baseline by each real district's own registered-voter
    share), generalized here to use votes-counted-so-far as the share basis
    instead, since that's universally available for every state without
    needing extra per-county registration data this app doesn't have for
    most states. Real, sourced signal at both ends (a real race-level
    total, split by real current per-county counts) -- never a guess; None
    only when there's genuinely no real race-level figure to work from at
    all. A real race-level total of exactly 0 (the race's own statewide
    pct_reporting already at 100%, or genuinely final) is a real, confident
    "nothing left" signal, not a missing one -- apportions to a flat 0 for
    every county, same as race_is_final's own override, rather than being
    treated the same as "unknown".
    """
    if race_level_votes_left is None:
        return None
    if race_level_votes_left <= 0:
        return 0
    if statewide_votes_so_far <= 0:
        return None
    return round(race_level_votes_left * (county_votes_so_far / statewide_votes_so_far))


# Most recent comparable midterm — kept as one constant so _ballot_preview,
# _round_summary, and _rcv_summary all cite the same source year.
_TURNOUT_PROJECTION_YEAR = 2022


def _expected_votes_left(db: Session, race: Race) -> int | None:
    """The historical-turnout fallback used whenever there's no live signal
    to extrapolate from yet (0%/no reporting), same real-data-or-nothing
    rule as turnout_service itself. The only "votes left" figure ever
    exposed to the frontend/API response -- precinct_ratio_votes_left (the
    live extrapolation) stays internal, used only as Alaska's own
    comparison basis (see _ak_extended_absentee_expected_votes_left), per
    product decision: showing two competing "votes left" numbers side by
    side was more confusing than useful.

    Named "expected" (not "projected") to match AP/network election-night
    convention: AP's real "Expected Vote" is likewise a modeled TOTAL-vote
    estimate, deliberately used instead of precinct-reporting as the
    progress metric, since precinct completion doesn't track real vote-
    count progress well (see _ak_extended_absentee_expected_votes_left's
    docstring for a real, confirmed case of exactly that failure mode).
    This app's version is a cruder proxy than AP's (a single fixed prior-
    comparable-year baseline, not continuously re-estimated from live
    absentee/turnout signals the way AP's is) — same underlying concept,
    less sophisticated model. The source year is deliberately not surfaced
    to the UI (kept internal) -- disclosed here in code/docs instead.
    """
    return turnout_service.project_expected_turnout_for_race(db, race, year=_TURNOUT_PROJECTION_YEAR)


# Alaska's own live ENR feed explicitly flags U.S. Senator/U.S.
# Representative (never Governor) under "federalAbsenteeContestNames" --
# confirmed live 2026-08-20 against elections.alaska.gov/enr26/results/
# statewide.js. These two federal offices get a legally extended absentee-
# ballot count window (UOCAVA overseas/military ballots) that runs well
# past when Alaska's own precinct-reporting ratio reads ~100% (in-person/
# early-vote precinct tabulation finishes quickly, while a real, separate
# pool of federal absentee ballots keeps arriving and being counted for
# about ten more days -- confirmed live: the 2026 primary's real "final
# unofficial tally" isn't until August 28, ten days after election day).
# _precinct_ratio_votes_left's precinct-ratio math has no way to know this,
# so it can badly UNDERSTATE real outstanding votes for these two offices.
#
# The actual live-fetch/cache/correction logic (elections.alaska.gov's own
# real ballots-issued-vs-received table) now lives in
# race_calling_service._ak_extended_absentee_expected_votes_left -- moved
# there 2026-08-22 so this app's own clinch decisions (which candidate has
# mathematically locked a spot -- see that module's own docstring on the
# block) read the exact same corrected number this page's "expected votes
# left" display does, rather than two independently-drifting copies.


def _ak_extended_absentee_expected_votes_left(
    db: Session, race: Race, total_votes_so_far: int, live_estimate: int | None
) -> int | None:
    return race_calling_service._ak_extended_absentee_expected_votes_left(db, race, total_votes_so_far, live_estimate)


# California Elections Code 3020 lets a real Vote-By-Mail ballot postmarked
# on or before Election Day arrive and count up to 7 days later (E+7) --
# applies to every real California race (not office-restricted the way
# Alaska's federal-only UOCAVA carve-out is), confirmed live 2026-08-21:
# CA SOS's own June 2026 primary press release reported 3.6 million real
# ballots still outstanding statewide days after election night. This
# app currently tracks exactly one real California race (see
# california_client's own module docstring: the 2026 CD-14 special
# election, entirely contained in Alameda County) -- narrowly scoped to
# that one real, known county rather than generalized to a full 58-county
# mechanism this app has no other California race to apply it to yet.
_CA_EXTENDED_VBM_STATE_FIPS = "06"
_CA_SINGLE_COUNTY_NAME = "Alameda"

_CA_OUTSTANDING_BALLOTS_CACHE_TTL_SECONDS = 5 * 60.0
# Beyond this age the cached figure is old enough that showing it as a live
# estimate would be misleading (e.g. services/ballot_stats_updater.py's own
# background refresh loop has been failing/unreachable for a while) -- the
# request path falls back to None (no estimate shown) rather than serving an
# increasingly stale number forever. 6x the normal refresh cadence, so a
# couple of consecutive transient failures don't immediately blank it out.
_CA_OUTSTANDING_BALLOTS_STALE_AFTER_SECONDS = 6 * _CA_OUTSTANDING_BALLOTS_CACHE_TTL_SECONDS
_ca_outstanding_ballots_cache: int | None = None
_ca_outstanding_ballots_cache_at: float = 0.0


def _refresh_ca_outstanding_ballots() -> None:
    """The one place that actually makes the real, live HTTP call -- called
    only from services/ballot_stats_updater.py's own background loop, never
    from a request handler (see _ca_outstanding_ballots' own docstring for
    why: a 15s-timeout synchronous fetch has no place blocking a results
    request just because this cache happened to expire mid-request)."""
    global _ca_outstanding_ballots_cache, _ca_outstanding_ballots_cache_at
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.get(california_client.UNPROCESSED_BALLOTS_URL, headers=california_client.HEADERS)
            resp.raise_for_status()
            html = resp.text
        _ca_outstanding_ballots_cache = california_client.outstanding_ballots_for_county(
            html, _CA_SINGLE_COUNTY_NAME
        )
    except httpx.HTTPError:
        pass  # a transient failure never clobbers a previously real, successfully-fetched figure
    _ca_outstanding_ballots_cache_at = time.monotonic()


def _ca_outstanding_ballots() -> int | None:
    """Reads whatever services/ballot_stats_updater.py's background loop
    last fetched -- never makes a network call itself, so a results request
    is never held up waiting on sos.ca.gov. None (no estimate shown, not a
    guess) once the cache is older than _CA_OUTSTANDING_BALLOTS_STALE_AFTER_
    SECONDS or was never populated yet (e.g. right after server startup,
    before the background loop's first run completes)."""
    if _ca_outstanding_ballots_cache_at == 0.0:
        return None
    if time.monotonic() - _ca_outstanding_ballots_cache_at > _CA_OUTSTANDING_BALLOTS_STALE_AFTER_SECONDS:
        return None
    return _ca_outstanding_ballots_cache


def _ca_extended_vbm_expected_votes_left(race: Race, live_estimate: int | None) -> int | None:
    """California's real, live Unprocessed Ballots Status figure for
    Alameda County (this app's one tracked CA race), surfaced only when
    it's meaningfully larger than the live precinct-ratio estimate --
    same "never guess, never duplicate a live figure that already roughly
    agrees" rule as _ak_extended_absentee_expected_votes_left. None
    (never a fallback to a cruder historical baseline) when the live page
    doesn't have real data for this county right now -- e.g. it's
    currently serving a different California election entirely, a real,
    disclosed possibility this page's own docstring covers."""
    if race.office.state_fips != _CA_EXTENDED_VBM_STATE_FIPS:
        return None
    outstanding = _ca_outstanding_ballots()
    if outstanding is None:
        return None
    netted = (live_estimate or 0) + outstanding
    if live_estimate is not None and netted <= live_estimate:
        return None
    return netted


# Washington is a real all-mail state (every registered voter is
# automatically mailed a ballot -- no precinct-day voting to speak of), so
# _precinct_ratio_votes_left's precinct-completion math has essentially no
# real signal to work with there at all. sos.wa.gov's own real, live
# Power BI "Ballot Return Statistics" dashboard (see washington_client.py's
# module docstring for how this was reverse-engineered and confirmed
# replayable via plain httpx) exposes a real "# Accepted" figure -- ballots
# that have passed signature verification and are queued for tabulation.
# Netting Accepted against this app's own live vote total gives a real,
# bounded "ballots already in the pipeline, will be counted soon" count.
#
# Deliberately NOT using # TotalReturned (includes ballots not yet
# verified, some of which get rejected) or the dashboard's separate
# "VotersInElection" figure (~5.1M ballots mailed to every registered
# voter, the overwhelming majority of whom simply won't return one) --
# either would badly OVERSTATE real outstanding votes, the same Florida-
# style mistake this app's history already documents avoiding.
#
# Confirmed live 2026-08-21 (a real regression this restriction guards):
# Accepted/TotalReturned/Challenged are STATEWIDE aggregates only -- the
# dashboard's own per-county breakdown visual has no per-county "# Accepted"
# figure, only percentages of ambiguous denominator -- and this app's only
# currently-tracked Washington races are single-congressional-district
# House races. Naively netting the statewide Accepted figure against one
# district's votes-so-far produced a wildly wrong ~1.68M "expected votes
# left" for a single district in a live spot-check. Restricted to real
# statewide offices only (Senate/Governor), where the statewide figure is
# actually the correct scope -- currently dormant (this app tracks no WA
# Senate/Governor race yet) but correct and ready the moment one is added,
# rather than shipping a district-level number this data source can't
# safely support.
_WA_EXTENDED_COUNT_STATE_FIPS = "53"
_WA_EXTENDED_COUNT_OFFICE_TYPES = frozenset({OfficeType.SENATE, OfficeType.GOVERNOR})

# Matched against the dashboard's own real, live "Election Title" field
# (see washington_client.parse_election_title) so this never silently
# applies a different election's ballot-return figures -- same real-label-
# matching rule as alaska_client.outstanding_ballots's <h3> text.
_WA_ELECTION_TITLE_SUBSTRING = "2026 August Primary"

_WA_BALLOT_STATS_CACHE_TTL_SECONDS = 5 * 60.0
# See _CA_OUTSTANDING_BALLOTS_STALE_AFTER_SECONDS's identical reasoning.
_WA_BALLOT_STATS_STALE_AFTER_SECONDS = 6 * _WA_BALLOT_STATS_CACHE_TTL_SECONDS
_wa_ballot_stats_cache: washington_client.BallotReturnStats | None = None
_wa_ballot_stats_cache_at: float = 0.0


def _refresh_wa_ballot_return_stats() -> None:
    """The one place that actually makes the real, live HTTP calls --
    called only from services/ballot_stats_updater.py's own background
    loop, never from a request handler (see _wa_ballot_return_stats' own
    docstring for why)."""
    global _wa_ballot_stats_cache, _wa_ballot_stats_cache_at
    try:
        with httpx.Client(timeout=15.0) as client:
            title_resp = client.post(
                washington_client.QUERY_URL, headers=washington_client.HEADERS, json=washington_client.title_query_body()
            )
            title_resp.raise_for_status()
            title = washington_client.parse_election_title(title_resp.json())
            if title is not None and _WA_ELECTION_TITLE_SUBSTRING.lower() in title.lower():
                stats_resp = client.post(
                    washington_client.QUERY_URL,
                    headers=washington_client.HEADERS,
                    json=washington_client.stats_query_body(),
                )
                stats_resp.raise_for_status()
                stats = washington_client.parse_ballot_return_stats(stats_resp.json())
                if stats is not None:
                    _wa_ballot_stats_cache = stats
            # A real but non-matching title (dashboard has moved on to a
            # different election) means there's nothing real to show --
            # falls through without touching the cache, same as a fetch
            # error, rather than clobbering a still-real cached value.
    except httpx.HTTPError:
        pass  # a transient failure never clobbers a previously real, successfully-fetched figure
    _wa_ballot_stats_cache_at = time.monotonic()


def _wa_ballot_return_stats() -> washington_client.BallotReturnStats | None:
    """Reads whatever services/ballot_stats_updater.py's background loop
    last fetched -- never makes a network call itself. None once the cache
    is older than _WA_BALLOT_STATS_STALE_AFTER_SECONDS or was never
    populated yet."""
    if _wa_ballot_stats_cache_at == 0.0:
        return None
    if time.monotonic() - _wa_ballot_stats_cache_at > _WA_BALLOT_STATS_STALE_AFTER_SECONDS:
        return None
    return _wa_ballot_stats_cache


def _wa_extended_count_expected_votes_left(race: Race, total_votes_so_far: int, live_estimate: int | None) -> int | None:
    """Washington's real, live Accepted-ballots-in-the-pipeline figure
    (see above), surfaced only when it's meaningfully larger than the live
    precinct-ratio estimate. Restricted to real statewide offices (see
    _WA_EXTENDED_COUNT_OFFICE_TYPES's own comment for why) -- returns None
    for any district-level race, since the dashboard's Accepted figure has
    no real per-district breakdown to net against one. None (never a
    fallback to a cruder historical baseline -- Washington has no
    comparable prior-cycle baseline wired up) when the dashboard is
    unreachable or currently serving a different Washington election."""
    if race.office.state_fips != _WA_EXTENDED_COUNT_STATE_FIPS:
        return None
    if race.office.type not in _WA_EXTENDED_COUNT_OFFICE_TYPES:
        return None
    stats = _wa_ballot_return_stats()
    if stats is None:
        return None
    outstanding = stats.accepted - total_votes_so_far
    if outstanding <= 0:
        return None
    netted = (live_estimate or 0) + outstanding
    if live_estimate is not None and netted <= live_estimate:
        return None
    return netted


def _extended_count_expected_votes_left(
    db: Session, race: Race, total_votes_so_far: int, live_estimate: int | None
) -> int | None:
    """Tries every state-specific "the live precinct-ratio badly
    understates real outstanding votes" override this app knows a real,
    live fix for (currently Alaska, California, and Washington -- see each
    function's own docstring for why that state's precinct-ratio signal
    specifically needs this). None if the race's state isn't one of them,
    or if that state's own real live source has nothing meaningfully
    different to add right now."""
    ak = _ak_extended_absentee_expected_votes_left(db, race, total_votes_so_far, live_estimate)
    if ak is not None:
        return ak
    ca = _ca_extended_vbm_expected_votes_left(race, live_estimate)
    if ca is not None:
        return ca
    return _wa_extended_count_expected_votes_left(race, total_votes_so_far, live_estimate)


def _pct_reporting_from_expected_total(total_votes_so_far: int, expected_votes_left: int) -> float:
    """Real votes counted so far ÷ the real expected TOTAL (counted +
    expected remaining) -- the honest completion ratio backing a race's
    expected-vote-based "votes left" figure, used to override a
    misleadingly-high precinct-completion pct_reporting (and therefore the
    green reporting bar, which renders directly off this same number) once
    that figure is known to badly understate real outstanding votes -- see
    _ak_extended_absentee_expected_votes_left."""
    expected_total = total_votes_so_far + expected_votes_left
    if expected_total <= 0:
        return 0.0
    return min(total_votes_so_far / expected_total, 1.0)


def _ap_style_county_states(db: Session, race: Race) -> list[ap_style_call_service.CountyRaceState] | None:
    """Real per-county CountyRaceState rows for ap_style_call_service's
    general-election projection -- None whenever this race has no real
    per-county results at all (most states/races today) or isn't a clean
    real two-party (exactly one REP, one DEM active candidate) matchup,
    the real, disclosed scope limits that module's docstring describes,
    never a guess."""
    from app.services.georgia_results import active_candidates as current_candidates
    active = current_candidates(race)
    rep_candidates = [c for c in active if c.party == "REP"]
    dem_candidates = [c for c in active if c.party == "DEM"]
    if len(rep_candidates) != 1 or len(dem_candidates) != 1:
        return None
    rep_id, dem_id = rep_candidates[0].id, dem_candidates[0].id

    by_county = race_calling_service.best_snapshots_by_county(db, race.id)
    if not by_county:
        return None

    counties = []
    for county_fips, county_snaps in by_county.items():
        # See state_counties_geojson's identical comment -- most
        # authoritative snapshot per candidate, not simply latest by
        # timestamp.
        latest = list(race_calling_service.best_snapshot_per_candidate(county_snaps).values())
        if not latest:
            continue
        if any(getattr(row,'reporting_basis',None) in {'counties_reporting','source_progress'} for row in latest):
            return None
        rep_votes = next((s.votes or 0 for s in latest if s.candidate_id == rep_id), 0)
        dem_votes = next((s.votes or 0 for s in latest if s.candidate_id == dem_id), 0)
        other_votes = sum((s.votes or 0) for s in latest if s.candidate_id not in (rep_id, dem_id))
        counties.append(ap_style_call_service.CountyRaceState(
            county_fips=county_fips, rep_votes=rep_votes, dem_votes=dem_votes,
            other_votes=other_votes, pct_reporting=latest[0].pct_reporting,
        ))
    return counties or None


def _ap_style_projected_winner(db: Session, race: Race, overall_pct_reporting: float | None) -> str | None:
    """This app's own AP-style statistical projection (see
    ap_style_call_service.py's module docstring for the real methodology
    and its real, disclosed scope limits) -- None whenever this race has
    no real per-county data, no real historical baseline to compare
    against, the projection simply isn't clinched yet, or an independent
    real vote-count source disagrees enough to withhold the call (see
    corroborates_with_external_votes). Only ever called for GENERAL
    elections (see _round_summary) -- there is no real historical dataset
    for a primary's same-party/blanket candidate field to model against,
    so primaries keep race_calling_service's pure-arithmetic check
    unchanged.
    """
    if (getattr(race.office,'seats',None) or 1) > 1 or getattr(race,'is_rcv',False):
        return None
    # After November 2026 our calls come from one model (model_call_service), which records them; this older on-screen-only projection could show a winner the race
    # did not have, and left out counties with nothing reported.
    if race.election_date > date(2026, 11, 3):
        return None
    counties = _ap_style_county_states(db, race)
    if counties is None:
        return None
    rows = margin_scenario_service.fetch_historical_rows(db, race.office.state_fips)
    county_lean = margin_scenario_service.compute_county_lean(rows)
    projection = ap_style_call_service.project_general_election(counties, county_lean)
    if projection is None:
        return None
    if not ap_style_call_service.is_general_election_clinched(projection, overall_pct_reporting):
        return None

    from app.services.georgia_results import active_candidates as current_candidates
    active = current_candidates(race)
    rep_candidate = next(c for c in active if c.party == "REP")
    dem_candidate = next(c for c in active if c.party == "DEM")

    # Real, independent data-quality cross-check (see
    # corroborates_with_external_votes) -- a fetch/match failure here is
    # never treated as disagreement, since external coverage is best-effort.
    external_votes = None
    try:
        votes_by_id = nbc_call_service.fetch_corroboration_votes_for_race(db, race)
    except Exception:
        votes_by_id = None
    if votes_by_id is not None:
        rep_votes = votes_by_id.get(rep_candidate.id)
        dem_votes = votes_by_id.get(dem_candidate.id)
        if rep_votes is not None and dem_votes is not None:
            external_votes = (rep_votes, dem_votes)
    if not ap_style_call_service.corroborates_with_external_votes(projection, external_votes):
        return None

    leader = rep_candidate if projection.rep_projected >= projection.dem_projected else dem_candidate
    return leader.name


def _source_progress_votes_left(snapshots: list[ResultSnapshot], pct_reporting: float | None) -> int | None:
    """Votes still to come, extrapolated from a live source's own "percent in" (reporting_basis == source_progress: the NBC/NPR/civicAPI general-election feeds, whose
    progress figure is an estimate of the vote counted). counted x (1 - p) / p, the same ratio as _precinct_ratio_votes_left, which skips these sources because its basis
    is precinct completion. None when there is no live signal yet (no votes, or 0% / 100% in) -- never a fabricated figure."""
    if not any(getattr(s, "reporting_basis", None) == "source_progress" for s in snapshots):
        return None
    if not pct_reporting or not 0 < pct_reporting < 1:
        return None
    counted = sum(s.votes for s in snapshots if s.votes is not None)
    if counted <= 0:
        return None
    return round(counted * (1 - pct_reporting) / pct_reporting)


def _race_level_expected_votes_left(
    db: Session, race: Race, latest: list[ResultSnapshot], is_final: bool, pct_reporting: float | None
) -> tuple[int | None, float | None]:
    """The real "expected votes left" figure for a race (statewide, or one
    county's own local version of the same math -- see below), plus the
    pct_reporting value that should accompany it (overridden away from the
    raw precinct-ratio figure only when a state-specific extended-count
    override actually fires -- see _extended_count_expected_votes_left).

    Extracted out of _round_summary/_rcv_summary (which both compute the
    exact same thing for their own statewide `latest`) so
    state_counties_geojson/district_counties_geojson's per-county
    apportionment fallback (see _apportioned_county_votes_left) can call
    the identical real logic for the whole race, rather than a second,
    possibly-drifting copy.
    """
    precinct_ratio_votes_left = _precinct_ratio_votes_left(latest, is_final, pct_reporting)
    if precinct_ratio_votes_left is None and not is_final:
        # Votes left must FALL as votes are counted. Once the count is well under way (>= 5% in) it is extrapolated from the source's own progress (counted x (1 - p) / p);
        # before that it is the historical-turnout baseline (an expected TOTAL) minus what is already counted. A baseline returned as-is never moved with the count.
        counted = sum(s.votes for s in latest if s.votes is not None)
        progress_left = _source_progress_votes_left(latest, pct_reporting)
        baseline_total = _expected_votes_left(db, race)
        if progress_left is not None and pct_reporting is not None and pct_reporting >= 0.05:
            expected = progress_left
        elif baseline_total is not None:
            expected = max(0, baseline_total - counted)
        else:
            expected = progress_left
        return expected, pct_reporting
    if not is_final:
        total_votes_so_far = sum(s.votes for s in latest if s.votes is not None)
        extended = _extended_count_expected_votes_left(db, race, total_votes_so_far, precinct_ratio_votes_left)
        if extended is not None:
            return extended, _pct_reporting_from_expected_total(total_votes_so_far, extended)
        return precinct_ratio_votes_left, pct_reporting
    # is_final=True means every real vote this race will ever have is
    # already counted -- the raw pct_reporting field, whatever it happens
    # to still read (e.g. a stale ~86% from a source's last pull before
    # this app's own reconciliation separately marked the race final --
    # see race_calling_service.reconcile_status_from_sourced_results),
    # would contradict that by implying real votes are still outstanding.
    # 1.0 is the only real, honest figure for a certified/final result.
    return None, 1.0


# A snapshot basis for results whose source gives vote counts but no figure for how much of the vote they are (the Northern Marianas' unofficial runoff: late absentee ballots still
# to arrive, number unknown). The progress figure is then omitted from the payload, never shown as 0%.
PROGRESS_UNKNOWN_BASIS = "progress_unknown"


def _reported_fraction(basis: str | None, value: float | None) -> float | None:
    return None if basis == PROGRESS_UNKNOWN_BASIS else value


def _source_fields(most_recent: ResultSnapshot) -> dict:
    """The provenance fields the 2026-general consistency contract adds to
    every statewide payload (improvements.txt plan, section 2a/2e):
    reporting_basis says what pct_reporting actually measures (null for a
    row written before the column existed -- the UI then just says
    "reporting"), source_updated_at is the SOURCE's own last-updated stamp
    when it publishes one (null otherwise; `timestamp` remains when this
    app fetched it)."""
    return {
        "reporting_basis": most_recent.reporting_basis,
        "source_provider": getattr(most_recent, "source_provider", None),
        "source_updated_at": (
            most_recent.source_published_at.isoformat() if most_recent.source_published_at else None
        ),
    }


def _source_called_winner_name(db: Session, race: Race, latest: list[ResultSnapshot]) -> str | None:
    """For a race that IS called but whose newest statewide feed flags no winner: the candidate a source flagged winner when it made the call, provided that
    candidate is still the vote leader in the numbers shown. Nothing is inferred -- the flag is a source's own, from an earlier batch. (Massachusetts' Senate: the
    network feed called it, then the civicAPI feed, which carries no winner flags, became the newest and the called race showed "Leads by" instead of WINNER.)"""
    ranked = [s for s in latest if s.votes is not None]
    if not ranked:
        return None
    leader = max(ranked, key=lambda s: s.votes)
    flagged = (db.query(ResultSnapshot.candidate_id)
               .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None), ResultSnapshot.winner.is_(True))
               .order_by(ResultSnapshot.timestamp.desc(), ResultSnapshot.id.desc()).limit(1).scalar())
    return leader.candidate.name if flagged is not None and flagged == leader.candidate_id else None


def _round_summary(
    db: Session,
    race: Race,
    snapshots: list[ResultSnapshot],
    advanced_names: set[str] | None = None,
    suppress_winner: bool = False,
) -> dict:
    """Most-authoritative-per-candidate statewide result summary.

    Only ever the single current tally — no first-round/final split. Some
    races genuinely have multiple ResultSnapshot timestamps (a fresher data
    pull superseding an older one), but that's an ingestion-history detail,
    not a second real result worth showing side by side; only the single
    most authoritative snapshot per candidate is used -- NOT simply the
    latest by timestamp (see race_calling_service.best_snapshot_per_
    candidate's own docstring for the real, confirmed regression this
    guards: a later ingestion pull can return a less complete snapshot
    than an already-sourced earlier one). Actual multi-stage tabulation
    (ranked-choice voting) is a different, explicit thing — see
    _rcv_summary, used instead of this whenever Race.is_rcv is true.
    """
    # A result row whose candidate row no longer exists (a duplicate removed after the row was written) has no one to show; it must not take the whole summary down (Michigan's AG race did).
    latest = [s for s in race_calling_service.best_snapshot_per_candidate(snapshots).values() if s.candidate is not None]
    if race.office.type == OfficeType.BALLOT_MEASURE and race.election_date.year == 2026:
        from app.services import ballot_measure_calls as ballot
        decision = ballot.decide(race, latest)
        most_recent = max(latest, key=lambda s: s.timestamp)
        valid = ballot.display_rows(latest)
        is_final = all(s.is_final for s in latest)
        expected_votes_left, pct_reporting = _race_level_expected_votes_left(db, race, valid, is_final, most_recent.pct_reporting)
        shown = []
        for snapshot in sorted(valid, key=lambda s: s.votes or 0, reverse=True):
            candidate = _candidate_dict(snapshot, suppress_winner=True)
            accepted = bool(race.status == RaceStatus.CALLED and decision and snapshot.candidate_id == decision.candidate_id)
            is_math = accepted and decision.basis == CallBasis.MATH_CLINCHED
            candidate['winner'] = accepted and not is_math
            candidate['projected_winner'] = bool(is_math)
            candidate['math_clinched'] = bool(is_math)
            shown.append(candidate)
        rule = ballot.policy(race)
        return {
            'available': True, 'pct_reporting': pct_reporting, 'is_final': is_final,
            'expected_votes_left': expected_votes_left, 'timestamp': most_recent.timestamp.isoformat(),
            **_source_fields(most_recent), 'candidates': ballot.display_candidates(shown),
            'is_blanket_primary': False, 'blanket_top_n_locked': False,
            'call_basis': race.call_basis.value if race.call_basis else None,
            'call_state': None if decision or (rule and rule.get('kind') == 'local_aggregate') else ('too_close' if (pct_reporting or 0) >= .95 else 'too_early'),
        }
    most_recent = max(latest, key=lambda s: s.timestamp)
    is_final = all(s.is_final for s in latest)

    # See _race_level_expected_votes_left's own docstring -- this is the
    # exact same real logic (historical-turnout fallback, state-specific
    # extended-count override, or the plain precinct-ratio estimate,
    # whichever real signal is available) shared with the per-county
    # apportionment fallback in state_counties_geojson/
    # district_counties_geojson.
    expected_votes_left, pct_reporting = _race_level_expected_votes_left(
        db, race, latest, is_final, most_recent.pct_reporting
    )

    # "Too Early/Too Close to Call", a projected outright winner, or a
    # projected top-N advance -- all this app's own real-arithmetic
    # projections (see race_calling_service), never a provider certification
    # (is_final already rules those out inside call_state itself).
    # candidates_for_call stays index-aligned with votes_for_call (same
    # filter, same order) specifically so top_n_clinched_indices' returned
    # indices can be used to look candidates back up directly -- neither
    # list is sorted by vote count, unlike ranked_by_votes below, which
    # exists purely for the single-outright-winner case and must NOT be
    # assumed to line up with these.
    candidates_for_call = [s for s in latest if s.votes is not None]
    votes_for_call = [s.votes for s in candidates_for_call]
    # Uses the corrected `pct_reporting` from _race_level_expected_votes_left
    # above (falls back to most_recent.pct_reporting's own raw value for
    # every race with no override), not most_recent.pct_reporting directly
    # -- see clinched_leader_from_snapshots's own docstring on why the raw
    # field can badly understate real outstanding votes for a race like
    # Alaska's Senate/House (extended federal-absentee count window).
    clinch_progress = pct_reporting if race_calling_service._clinch_pct_reporting(latest) is not None else None
    race_call_state = race_calling_service.call_state(votes_for_call, clinch_progress, is_final)
    ranked_by_votes = sorted(latest, key=lambda s: s.votes if s.votes is not None else -1, reverse=True)
    runoff_on = runoff_states.general_runoff_date(race.office.state.abbr if race.office.state is not None else None, race.office.type, race.election_date)
    rcv_on = race.office.state is not None and runoff_states.general_uses_rcv(race.office.state.abbr, race.office.type, race.election_date)
    # A source has named a winner, or the leader holds more than half the votes counted: nobody is shown as advancing to a runoff, even when a majority cannot yet be proved from
    # the feed's progress figure (an estimate), which used to put "ADVANCES TO RUNOFF" on both of the top two in races already won outright.
    won_outright = any(s.winner for s in latest) or (bool(votes_for_call) and max(votes_for_call) * 2 > sum(votes_for_call))

    projected_winner_name = None
    projected_winner_math_clinched = False
    projected_runoff_names: set[str] | None = None
    # True only once the ENTIRE top-N group (not just individual advancers,
    # see projected_runoff_names's own per-candidate reasoning below) is
    # simultaneously, mathematically locked in -- distinct real-world fact
    # from any one candidate's own spot being individually safe. Drives the
    # frontend's badge wording (map_app.js candidateBadges): an individually
    # -clinched candidate says "PROJECTED TO ADVANCE" while the fight for
    # the remaining spot(s) is still open, and only the whole group's own
    # unhedged "ADVANCES TO GENERAL" once nobody outside the top N can
    # possibly catch anybody inside it anymore -- user-directed standing
    # rule (2026-08-22).
    blanket_top_n_locked = False
    is_blanket = race.election_type == ElectionType.PRIMARY and race.party is None
    if is_blanket:
        # A genuine nonpartisan blanket/jungle primary (see
        # _is_blanket_primary) never has a single "projected winner" -- a
        # huge lead over 2nd place doesn't decide anything on its own here
        # (see race_call_state == "clinched" below, which is specifically
        # an outright-winner concept that doesn't apply to a blanket
        # primary at all). The only real question is which candidates,
        # individually, can no longer be caught by whoever's currently
        # sitting just outside the top N -- checked regardless of whether
        # call_state also happens to read "clinched" from the unrelated
        # #1-vs-#2 gap. Deliberately per-candidate (clinched_advancers_from_
        # snapshots), not "is the whole top-N group decided yet": a big
        # early leader can lock in their own top-N spot well before the
        # fight for the remaining spots resolves -- an all-or-nothing check
        # would show nobody as advancing at all until that whole fight
        # ended.
        # race_call_state is not None covers the live, still-reporting
        # case; `is_final` covers the OTHER real case -- a certified/
        # 100%-reporting blanket primary -- separately, since call_state()
        # deliberately returns None once is_final (see its own docstring:
        # "the plain FINAL/WINNER language already covers it"), a premise
        # that's only true for an ordinary single-winner race. A blanket
        # primary has no single winner for that language to cover, so
        # without this second condition a real, fully-certified blanket
        # primary showed NO advancement signal at all for any candidate.
        # Real, confirmed gap this closes (2026-09-02): Alaska's real 2026
        # Senate primary sitting at 100% reporting/is_final with zero
        # "advanced"/"projected_runoff" flags set on anyone.
        if (race_call_state is not None or is_final) and advanced_names is None and not race.is_runoff:
            # Only projected for a state this app actually has a real
            # advance-count fact for (e.g. Alaska's top FOUR) -- a blanket
            # primary in an unlisted state simply gets no projection here,
            # same as any other real, disclosed gap.
            state = db.query(State).filter(State.fips == race.office.state_fips).first()
            advance_n = blanket_primary_states.advance_count(state.abbr) if state is not None else None
            if advance_n is not None and len(candidates_for_call) > advance_n:
                if is_final:
                    # A certified/final result has ZERO real remaining
                    # uncertainty -- clinched_advancers_from_snapshots's
                    # own UNCOUNTED_BALLOT_SAFETY_MARGIN floor (built for a
                    # still-counting race, where a provider's raw "100%
                    # reporting" often still isn't truly complete -- see
                    # its own docstring) would otherwise keep a real,
                    # certified top-N spot looking artificially unclinched
                    # forever, exactly the real bug this closes: Alaska's
                    # real 2026 Senate primary, is_final/100% reporting,
                    # where David Leslie's own real 4th-place finish (a
                    # 109-vote margin over 5th, in a ~166,000-vote race)
                    # never cleared that 0.5%-of-total safety floor. A
                    # final, certified count needs no safety margin at
                    # all -- just the real top-N by certified vote count,
                    # including anyone genuinely TIED at the cutoff (never
                    # arbitrarily broken by list order).
                    real_ranked = [s for s in ranked_by_votes if s.votes is not None]
                    cutoff_votes = real_ranked[advance_n - 1].votes
                    advanced_names = {s.candidate.name for s in real_ranked if s.votes >= cutoff_votes}
                    blanket_top_n_locked = True
                else:
                    # pct_reporting: the corrected figure (see this
                    # function's own race_call_state assignment above),
                    # not each snapshot's own raw field -- same Alaska
                    # Senate/House extended-absentee reasoning.
                    clinched = race_calling_service.clinched_advancers_from_snapshots(
                        latest, advance_n, pct_reporting
                    )
                    if clinched:
                        projected_runoff_names = {c.name for c in clinched}
                    blanket_top_n_locked = race_calling_service.is_top_n_clinched_from_snapshots(
                        latest, advance_n, pct_reporting
                    )
    elif rcv_on and race_call_state is not None and advanced_names is None:
        # Alaska's ranked-choice general: only an outright first-choice majority is a winner on the first count. A plurality leader is never projected -- the later rounds can change who wins.
        leader = race_calling_service.clinched_leader_from_snapshots(latest, require_majority=True, pct_reporting=pct_reporting)
        if leader is not None:
            projected_winner_name = leader.name
            projected_winner_math_clinched = True
    elif (
        runoff_on is not None
        and not race.is_runoff
        and race_call_state is not None
        and advanced_names is None
    ):
        # Louisiana's 2026 U.S. House open primary (see runoff_states.GENERAL_RUNOFF_DATES): only an outright majority wins on 3 November; otherwise the top two go to the
        # runoff. The same majority-or-top-two projection an ordinary majority-runoff primary gets, never the plain-plurality general-election branch below.
        leader = race_calling_service.clinched_leader_from_snapshots(latest, require_majority=True, pct_reporting=pct_reporting)
        if leader is not None:
            projected_winner_name = leader.name
            projected_winner_math_clinched = True
        elif len(candidates_for_call) >= 3 and not won_outright:
            clinched = race_calling_service.clinched_advancers_from_snapshots(latest, 2, pct_reporting, lenient_progress=True)
            if clinched:
                projected_runoff_names = {c.name for c in clinched}
    elif (
        race.election_type == ElectionType.GENERAL
        and race.office.type != OfficeType.HYPOTHETICAL_MARGIN
        and race_call_state is not None
        and advanced_names is None
    ):
        # A real two-party (REP vs. DEM) general election gets this app's
        # own AP-style statistical projection first (see
        # ap_style_call_service.py: real per-county results modeled
        # against real historical county-level partisan lean, not a
        # worst-case "any outstanding vote could flip" assumption) --
        # falls back to the plain arithmetic check whenever this app
        # doesn't have both a real per-county feed AND a real historical
        # baseline for this specific race (most races, today), a real
        # disclosed scope limit, never a guess. race_call_state is not
        # None also skips this entirely once a race is already final or
        # has no real vote data yet -- same as every branch below it --
        # and HYPOTHETICAL_MARGIN (Margin Maps' own already-modeled
        # scenario, which happens to be tagged GENERAL) never needs a
        # second, redundant layer of modeling on top of the first.
        ap_winner = None if most_recent.reporting_basis in {'counties_reporting','source_progress'} else _ap_style_projected_winner(db, race, most_recent.pct_reporting)
        if ap_winner is not None:
            projected_winner_name = ap_winner
            # projected_winner_math_clinched stays False -- a real
            # statistical projection, not a pure-arithmetic certainty, so
            # the frontend must keep saying "PROJECTED WINNER", never
            # "WINNER", even though this branch also happens to use the
            # word "projected_winner" for both cases.
        elif race_call_state == "clinched":
            leader = race_calling_service.clinched_leader_from_snapshots(
                latest, require_majority=False, pct_reporting=pct_reporting
            )
            if leader is not None:
                projected_winner_name = leader.name
                projected_winner_math_clinched = True
    elif (
        race.election_type == ElectionType.PRIMARY
        and not race.is_runoff
        # A real runoff Race already exists for this office/party (real,
        # sourced data) — that's a stronger signal than a live projection,
        # so never second-guess it with our own math here.
        and advanced_names is None
        and race_call_state is not None
    ):
        # Ordinary party primary (not blanket, not itself a runoff): a
        # majority-runoff state (see runoff_states.py) needs a real
        # guaranteed MAJORITY before this counts as an outright win --
        # merely being unbeatable for 1st place (is_mathematically_clinched)
        # still means a runoff there if nobody's crossed 50%. Every other
        # state's plurality clinch is already a win. When the leader is
        # unbeatable for 1st but hasn't secured a majority yet, this falls
        # through to the same guaranteed-top-two projection the blanket
        # branch above uses, so the top two correctly show "ADVANCES TO
        # RUNOFF" instead of a false "WINNER" for whoever's ahead.
        state = db.query(State).filter(State.fips == race.office.state_fips).first()
        requires_majority = state is not None and runoff_states.requires_runoff_majority(state.abbr)
        leader = race_calling_service.clinched_leader_from_snapshots(
            latest, require_majority=requires_majority, pct_reporting=pct_reporting
        )
        if leader is not None:
            projected_winner_name = leader.name
            projected_winner_math_clinched = True
        elif requires_majority and len(candidates_for_call) >= 3 and not won_outright:
            clinched = race_calling_service.clinched_advancers_from_snapshots(latest, 2, pct_reporting)
            if clinched:
                projected_runoff_names = {c.name for c in clinched}
    elif race_call_state == "clinched" and advanced_names is None:
        # Every other race type not covered above -- a runoff race itself
        # (GENERAL or PRIMARY), always ~2 real candidates by construction,
        # where plurality and majority are mathematically identical (see
        # is_majority_clinched's own docstring). advanced_names is None is
        # trivially already true for an actual runoff race (_runoff_
        # advanced_names always returns None for one) -- added as an
        # explicit guard here after a real, confirmed regression
        # (2026-08-22, South Carolina's real Aug 11 2026 US Senate special
        # Republican primary): a non-blanket, non-runoff PRIMARY race
        # whose advanced_names is NOT None (a real, sourced runoff already
        # exists for it -- see the branch above, which correctly declines
        # to second-guess that) was falling through to THIS branch instead,
        # which has no majority-awareness and no knowledge a real runoff
        # already exists -- showing a 32.7%-of-the-vote leader as a plain
        # "WINNER" months before her own real runoff even happens. Same
        # "a real runoff Race already exists -- never second-guess it with
        # our own math" principle as the branch above, just extended here
        # too.
        leader = race_calling_service.clinched_leader_from_snapshots(
            latest, require_majority=False, pct_reporting=pct_reporting
        )
        if leader is not None:
            projected_winner_name = leader.name
            projected_winner_math_clinched = True

    # A provider can mark a race is_final=True (its own count is complete/
    # certified) without ever flagging any individual candidate winner=True
    # -- confirmed real gap (2026-08-27): OklahomaResultsProvider's
    # RaceResultRecord has no winner field at all, so a live-polled,
    # multi-candidate primary that reaches is_final=True this way (Oklahoma's
    # real 2026 Governor Democratic primary: Cyndi Munson, 74.9% of a
    # 100%-reporting certified count) shows no WINNER badge at all -- not
    # because it's undecided, but because nothing ever recorded the
    # obviously-implied conclusion the certified count itself already
    # settles. call_state() deliberately returns None once is_final (see its
    # own docstring: "the plain FINAL/WINNER language already covers it"),
    # so none of the projected_winner branches above ever run for a race
    # like this either. Only fires when truly nobody is already flagged
    # winner (never overrides a real sourced winner/loser split), and -- for
    # a majority-runoff state's own first-round primary -- only once the
    # leader has a genuine outright majority of the certified count, not a
    # mere plurality (a first-round plurality there still means a real
    # runoff is needed regardless of is_final; see requires_majority above,
    # recomputed here since it isn't in scope in every branch that sets it).
    implied_final_winner_name = None
    # (Nor when the source already flagged who advanced: a multi-member primary's top-N all advance.)
    if is_final and not any(s.winner for s in latest) and not any(s.advanced for s in latest):
        real_votes = [s for s in latest if s.votes is not None]
        if real_votes:
            total_votes = sum(s.votes for s in real_votes)
            top = max(real_votes, key=lambda s: s.votes)
            state = db.query(State).filter(State.fips == race.office.state_fips).first()
            requires_majority_here = (
                race.election_type == ElectionType.PRIMARY
                and not race.is_runoff
                and race.party is not None
                and state is not None
                and runoff_states.requires_runoff_majority(state.abbr)
            ) or (runoff_on is not None and not race.is_runoff) or (rcv_on and not race.is_rcv)
            if not requires_majority_here or (total_votes and top.votes > 0.5 * total_votes):
                implied_final_winner_name = top.candidate.name

    # A called race whose newest feed flags no winner keeps the call a source already made (see _source_called_winner_name). Not for races decided by rounds or runoffs.
    if (implied_final_winner_name is None and projected_winner_name is None and race.status == RaceStatus.CALLED and advanced_names is None and not suppress_winner
            and not is_blanket and (runoff_on is None or race.is_runoff) and not (rcv_on and not race.is_rcv)
            and all(s.winner is None for s in latest) and not any(s.advanced for s in latest)):      # None: the feed makes no calls (an explicit False is a withdrawn one)
        implied_final_winner_name = _source_called_winner_name(db, race, latest)

    # The label shown to the reader. "clinched" stays as it was (the winning row carries the PROJECTED WINNER badge, no banner). "Too early"/"too close" now come from the one shared
    # rule (see call_characterization): they need a count that is really coming in, and they are withheld whenever any projection above already called the race -- previously an
    # AP-style projection could sit beside a "Too Close to Call" banner.
    # A runoff certain under the majority rule: nobody can still reach 50%, so say so rather than leaving a plurality leader looking like the winner-in-waiting.
    runoff_expected = None
    if runoff_on is not None and not race.is_runoff and projected_winner_name is None and implied_final_winner_name is None and not any(s.winner for s in latest):
        # Once the runoff itself has a winner, the first round is no longer "heading" anywhere.
        runoff_decided = any(r.is_runoff and r.election_date == runoff_on and r.status == RaceStatus.CALLED for r in race.office.races)
        if not runoff_decided and race_calling_service.is_majority_unreachable(votes_for_call, race_calling_service._majority_pct_reporting(latest), is_final):
            runoff_expected = {"date": runoff_on.isoformat()}

    # Certain to go to ranked-choice tabulation: nobody can still reach a first-choice majority. Only then is it said -- a race that may still be won outright is not labelled.
    rcv_expected = bool(rcv_on and not race.is_rcv and projected_winner_name is None and implied_final_winner_name is None and not any(s.winner for s in latest)
                        and race_calling_service.is_majority_unreachable(votes_for_call, race_calling_service._majority_pct_reporting(latest), is_final))

    shown_call_state = race_call_state
    if race_call_state in (call_characterization.TOO_EARLY, call_characterization.TOO_CLOSE):
        called = (
            projected_winner_name is not None
            or implied_final_winner_name is not None
            or race.status == RaceStatus.CALLED
            or blanket_top_n_locked
            or (not is_blanket and len(projected_runoff_names or ()) >= 2)    # a runoff state's top two are both locked in
            or bool(advanced_names)                                           # a real runoff race already names who advanced: nothing left to call in this round
        )
        characterization = call_characterization.characterize(
            live=call_characterization.results_are_live(most_recent.timestamp),
            called=called,
            is_final=is_final,
            counted_votes=sum(votes_for_call),
            fraction_counted=call_characterization.usable_fraction(pct_reporting, sum(votes_for_call), expected_votes_left, most_recent.reporting_basis),
            batches=call_characterization.distinct_batches(
                s.timestamp for s in snapshots if s.county_fips is None and s.votes
            ),
            contenders=len(candidates_for_call),
        )
        shown_call_state = characterization.state if characterization else None

    return {
        "available": True,
        "pct_reporting": _reported_fraction(most_recent.reporting_basis, pct_reporting),
        "is_final": is_final,
        "expected_votes_left": expected_votes_left,
        "timestamp": most_recent.timestamp.isoformat(),
        **_source_fields(most_recent),
        "candidates": _sorted_candidates(
            latest, advanced_names, suppress_winner, projected_winner_name, projected_runoff_names,
            projected_winner_math_clinched, implied_final_winner_name,
        ),
        "is_blanket_primary": suppress_winner,
        "blanket_top_n_locked": blanket_top_n_locked,
        "call_basis": race.call_basis.value if race.call_basis else None,
        "call_state": shown_call_state,
        **({"runoff_expected": runoff_expected} if runoff_expected else {}),
        **({"rcv_expected": True} if rcv_expected else {}),
    }


def _rcv_summary(db: Session, race: Race, snapshots: list[ResultSnapshot]) -> dict:
    """Full round-by-round ranked-choice tabulation summary, built from
    ResultSnapshot.round_number-tagged rows (see ingestion/load_rcv_rounds.py)
    — every round's standings, who was eliminated after each round (derived
    by diffing consecutive rounds' candidate sets, not separately stored),
    and the final result.

    A real, confirmed crash this guards (2026-08-22, Maine's real RCV
    primaries): `snapshots` (this race's full statewide set, from
    race_results' own query) can also carry a row with round_number None --
    a separately-sourced "certified overall winner" snapshot, not one of
    load_rcv_rounds.py's own per-round rows -- which broke sorting the round
    numbers (None isn't ordered against an int) and 500'd every real RCV
    race's results endpoint outright. Excluded here rather than grouped in:
    it carries no real round of its own to display.
    """
    by_round: dict[int, list[ResultSnapshot]] = {}
    for s in snapshots:
        if s.round_number is None:
            continue
        by_round.setdefault(s.round_number, []).append(s)
    round_numbers = sorted(by_round)
    max_round = round_numbers[-1]

    rounds = []
    for i, rn in enumerate(round_numbers):
        # Same "most votes first, always" ranking as _sorted_candidates —
        # an RCV round's standings must reflect real vote totals for that
        # round, not photo availability.
        round_snaps = sorted(by_round[rn], key=lambda s: -(s.votes if s.votes is not None else -1))
        eliminated = None
        if i + 1 < len(round_numbers):
            names_this_round = {s.candidate.name for s in round_snaps}
            names_next_round = {s.candidate.name for s in by_round[round_numbers[i + 1]]}
            gone = names_this_round - names_next_round
            if gone:
                eliminated = sorted(gone)
        rounds.append({
            "round": rn,
            "candidates": vote_shares.candidate_list([_candidate_dict(s) for s in round_snaps], other=False),
            "eliminated": eliminated,
        })

    final_snaps = by_round[max_round]
    most_recent = max(final_snaps, key=lambda s: s.timestamp)
    is_final = all(s.is_final for s in final_snaps)
    # See _round_summary's identical use of this shared helper.
    expected_votes_left, pct_reporting = _race_level_expected_votes_left(
        db, race, final_snaps, is_final, most_recent.pct_reporting
    )
    # A ranked-choice tabulation that has produced its winner has counted every ballot there is: its progress is complete even while the result is still unofficial (no turnout model applies).
    if race.status == RaceStatus.CALLED and any(s.winner for s in final_snaps):
        expected_votes_left, pct_reporting = 0, 1.0

    # Only the first and final round -- user-directed standing rule
    # (2026-08-22): the full elimination-by-elimination detail of every
    # intermediate round isn't the point for an at-a-glance results view,
    # just the opening standings and the actual outcome. Trimmed here
    # (not just in the frontend) so every consumer of this endpoint sees
    # the same two rounds, never the full sequence. `rounds_skipped` lets
    # the frontend still disclose that real intermediate rounds exist
    # without needing the full list to compute that count itself.
    #
    # The first round's own `eliminated` list (built above against round
    # 2, the very next real round) gets recomputed here against the FINAL
    # round instead -- "who was eliminated between round 1→2" is a strange,
    # partial fact to show once round 2 itself is never displayed; "who
    # didn't make it to the final round at all" is the real, meaningful
    # complement to a first+final view.
    rounds_skipped = max(0, len(rounds) - 2)
    if rounds_skipped > 0:
        first_round, last_round = rounds[0], rounds[-1]
        names_first = {c["name"] for c in first_round["candidates"]}
        names_final = {c["name"] for c in last_round["candidates"]}
        gone = names_first - names_final
        first_round = {**first_round, "eliminated": sorted(gone) if gone else None}
        rounds = [first_round, last_round]

    return {
        "available": True,
        "is_rcv": True,
        "pct_reporting": pct_reporting,
        "is_final": is_final,
        "expected_votes_left": expected_votes_left,
        "timestamp": most_recent.timestamp.isoformat(),
        **_source_fields(most_recent),
        "candidates": _sorted_candidates(final_snaps, other=False),
        "rounds": rounds,
        "rounds_skipped": rounds_skipped,
        "call_basis": race.call_basis.value if race.call_basis else None,
    }


def _synthesize_statewide_from_counties(db: Session, race: Race) -> list[ResultSnapshot]:
    """A real statewide summary for a race whose provider only ever writes
    per-county/town ResultSnapshot rows and never a separate statewide
    (county_fips IS NULL) total of its own -- Massachusetts's own real
    per-town architecture (see massachusetts_client.py's module docstring:
    there is no unified statewide feed at all, only whichever real towns
    this app has a hand-verified parser for) is the confirmed real gap
    this closes (2026-09-02: real per-town votes were flowing into the DB
    correctly, but race_results only ever looked for the county_fips-IS-
    NULL row that a per-town-only provider like Massachusetts's never
    produces, so the UI kept showing "no votes yet" underneath real,
    reported vote counts). Generic to any race in the same real shape,
    not Massachusetts-specific.

    Sums each candidate's LATEST snapshot per town (never double-counts a
    town's own older, stale snapshot, and never sums two snapshots from
    the same town). pct_reporting is the real, sourced fraction of the
    state's CountyVoterRegistration total that currently-reporting towns
    account for -- never a guessed/assumed number, and honestly reflects
    genuine partial coverage (e.g. Massachusetts: this app's own real,
    disclosed per-town scraping coverage, a real subset of the state's 351
    towns) rather than implying full statewide reporting. vote_pct is
    computed the same way _round_summary's real callers expect it (each
    candidate's share of the real matched-candidate vote total), since
    _sorted_candidates ranks and _candidate_dict displays by vote_pct
    directly, never by raw votes.

    Returns transient, unpersisted ResultSnapshot objects (an in-memory
    read-time view synthesized fresh on every request, never written to
    the DB) with each one's own real `candidate` relationship set directly
    so every downstream reader (_round_summary, _sorted_candidates,
    race_calling_service's clinch checks, ...) that expects a real
    ResultSnapshot works completely unchanged. Empty when this race has no
    real per-town snapshots at all yet -- race_results falls through to
    its own existing "no votes yet"/ballot-preview handling in that case,
    same as before this existed.
    """
    rows = [row for county in race_calling_service.best_snapshots_by_county(db, race.id).values() for row in county]
    if not rows:
        return []

    registration_rows = (
        db.query(County.fips, CountyVoterRegistration.registered_voters)
        .join(CountyVoterRegistration, CountyVoterRegistration.county_fips == County.fips)
        .filter(County.state_fips == race.office.state_fips)
        .all()
    )
    return _synthesize_statewide_from_snapshots(race, rows, dict(registration_rows))


def _synthesize_statewide_from_snapshots(
    race: Race, county_snapshots: list[ResultSnapshot], registered_voters_by_town: dict[str, int],
) -> list[ResultSnapshot]:
    """The pure computation _synthesize_statewide_from_counties wraps around
    a DB fetch -- split out so it's unit-testable with plain constructed
    objects, matching this file's own existing convention (e.g.
    _race_level_expected_votes_left's own siblings) of keeping DB access
    and the actual arithmetic in separate functions. `county_snapshots`
    need not be pre-sorted or de-duplicated -- the most recent row per
    (county_fips, candidate_id) is picked here, same as the DB-backed
    caller's own real ordering guarantees."""
    latest_by_town_candidate: dict[tuple[str, int], ResultSnapshot] = {}
    for row in county_snapshots:
        key = (row.county_fips, row.candidate_id)
        current = latest_by_town_candidate.get(key)
        if current is None or row.timestamp > current.timestamp:
            latest_by_town_candidate[key] = row

    totals: dict[int, int] = {}
    latest_ts: dict[int, datetime] = {}
    reporting_towns: set[str] = set()
    for (town_fips, candidate_id), row in latest_by_town_candidate.items():
        reporting_towns.add(town_fips)
        if row.votes is not None:
            totals[candidate_id] = totals.get(candidate_id, 0) + row.votes
        if candidate_id not in latest_ts or row.timestamp > latest_ts[candidate_id]:
            latest_ts[candidate_id] = row.timestamp

    total_registered = sum(registered_voters_by_town.values())
    reporting_registered = sum(
        reg for fips, reg in registered_voters_by_town.items() if fips in reporting_towns
    )
    pct_reporting = (reporting_registered / total_registered) if total_registered else 0.0

    total_votes_all = sum(totals.values())
    candidates_by_id = {c.id: c for c in race.candidates}
    synthesized: list[ResultSnapshot] = []
    for candidate_id, votes in totals.items():
        candidate = candidates_by_id.get(candidate_id)
        if candidate is None:
            continue
        snap = ResultSnapshot(
            race_id=race.id,
            county_fips=None,
            candidate_id=candidate_id,
            votes=votes,
            vote_pct=(votes / total_votes_all) if total_votes_all else None,
            pct_reporting=pct_reporting,
            timestamp=latest_ts[candidate_id],
            is_final=False,  # a partial, synthesized sum is never a source's own final/certified count
            winner=None,
            advanced=None,
        )
        snap.candidate = candidate
        synthesized.append(snap)
    return synthesized


def _margin_scenario_stats(db: Session, race: Race) -> dict:
    """Statewide turnout-needed/independents-needed numbers for a Margin
    Map scenario race (see margin_scenario_service's module docstring),
    aggregated from the real per-county MarginScenarioCountyDetail rows.
    modeled_independents_needed keeps each county's own real SIGN when
    summed (see that model's own docstring) -- negative means the
    statewide scenario is the "worst case victory" branch (independents
    modeled defecting AWAY from the target party to trim a real blowout
    down to a bare margin), positive means the ordinary "converting
    toward the target party" branch; the frontend renders each direction
    with its own real wording (see marginScenarioStatsHtml in map_app.js).
    {"is_modeled_scenario": False} for any other race -- no independents/
    turnout keys at all, rather than a family of always-null fields
    cluttering every real race's response."""
    if race.office.type != OfficeType.HYPOTHETICAL_MARGIN:
        return {"is_modeled_scenario": False}
    if margin_scenario_service.is_exact_margin_office(race.office):
        return {"is_modeled_scenario": True, "modeled_method": "fixed_turnout_odds_swing",
                "modeled_turnout_needed": 0, "modeled_independents_needed": None,
                "modeled_independents_available": None}
    details = db.query(MarginScenarioCountyDetail).filter(MarginScenarioCountyDetail.office_id == race.office_id).all()
    with_indep_data = [d for d in details if d.independents_available is not None]
    return {
        "is_modeled_scenario": True,
        "modeled_turnout_needed": sum(d.turnout_votes_needed for d in details),
        "modeled_independents_needed": sum(d.independents_needed for d in with_indep_data) if with_indep_data else None,
        "modeled_independents_available": sum(d.independents_available for d in with_indep_data) if with_indep_data else None,
    }


def _has_pending_sibling_primary(race: Race) -> bool:
    """True when `race` is a GENERAL race and some PRIMARY race under the
    same office hasn't been CALLED yet -- see race_calling_service.
    reconcile_status_from_sourced_results's identical guard for the real
    bug this exists to catch: general_candidate_derivation.py only
    upserts a party's nominee onto the GENERAL race once THAT party's own
    primary is actually decided, so a GENERAL race can show only one real
    Candidate row for a purely temporary reason (the OTHER party's primary
    is still LIVE/UPCOMING), not because it's genuinely uncontested."""
    if race_calling_service.ballot_unsettled(race):        # a list of declared candidates is not a ballot yet (nobody on it is unopposed)
        return True
    return race.election_type == ElectionType.GENERAL and any(
        r.election_type == ElectionType.PRIMARY and r.status != RaceStatus.CALLED
        for r in race_calling_service.same_cycle_races(race)
    )


@router.get("/api/state/{fips}/race/{race_id}/vote-history")
def race_vote_history(fips: str, race_id: int, round_number: int | None = None, db: Session = Depends(get_db)):
    from fastapi.responses import JSONResponse
    from app.services.vote_history import history
    from app.services.statewide_secondary import registry
    race = db.get(Race, race_id)
    if race is None or race.office.state_fips != fips:
        raise HTTPException(status_code=404, detail="Unknown race")
    canonical = registry().get('aliases', {}).get(str(race_id))
    if canonical:
        race = db.get(Race, canonical)
        if race is None or race.office.state_fips != fips:
            raise HTTPException(status_code=404, detail="Unknown race")
    if round_number is not None and round_number < 1:
        raise HTTPException(status_code=422, detail="Round must be positive")
    return JSONResponse(history(db, race, round_number=round_number), headers={"Cache-Control": "no-store"})


def _with_flip_info(handler):
    """Adds `previous_party` (the party that held the seat going in) and `flipped` to a race-results payload: true when the accepted winner's party family differs from it."""
    import functools

    @functools.wraps(handler)
    def wrapper(*args, **kwargs):
        payload = handler(*args, **kwargs)
        if not isinstance(payload, dict) or "candidates" not in payload:
            return payload
        db = kwargs.get("db")
        race = db.get(Race, kwargs.get("race_id")) if db is not None else None
        previous = None
        if race is not None and (race.election_date.year <= OFFICE_FACTS_YEAR or race.status == RaceStatus.CALLED):
            previous = election_night_summary.holder_party(db, race)
        winners = [c for c in payload["candidates"] if c.get("winner")]
        winner_family = election_night_summary.party_family(winners[0].get("party")) if len(winners) == 1 else None
        if winners and race is not None and race.office.state_fips in LOCAL_PLACE_FIPS and (winners[0].get("party") or "NP") == "NP":
            previous = None                                           # a city winner of no stated party: neither a hold nor a flip
        deciding = race is not None and (race.election_type == ElectionType.GENERAL or calendar_service.is_city_first_round(race))
        payload["previous_party"] = previous
        payload["flipped"] = bool(deciding and race.status == RaceStatus.CALLED and previous and winner_family and winner_family != previous)
        return payload

    return wrapper


def _with_runoff_estimate(endpoint):
    @functools.wraps(endpoint)
    def wrapped(fips: str, race_id: int, db: Session = Depends(get_db)):
        payload = endpoint(fips=fips, race_id=race_id, db=db)
        race = db.get(Race, race_id) if isinstance(payload, dict) and payload.get("available") else None
        if race is not None:
            counted = sum(c.get("votes") or 0 for c in payload.get("candidates", []))
            found = early_first_estimate.vote_estimate(early_first_estimate.remaining_by_parish(db, race), counted, payload.get("pct_reporting"), bool(payload.get("is_final")))
            if found:
                payload = {**payload, "expected_votes_left": found[0], "pct_reporting": found[1], "runoff_vote_estimate": True}
        return payload
    return wrapped


@router.get("/api/state/{fips}/race/{race_id}/results")
@_with_runoff_estimate
@_with_flip_info
def race_results(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Statewide/racewide result summary (county_fips IS NULL rows).

    Covers races that were never polled by a live results feed — e.g. a
    primary that already happened before this deployment existed — where
    ingestion/load_results.py loaded certified statewide totals directly.
    A candidate may have multiple snapshots over time (e.g. a fresher data
    pull); only the latest snapshot per candidate is shown — except a race
    actually decided by ranked-choice tabulation (Race.is_rcv), which
    returns the full round-by-round breakdown instead.

    A race with real per-county/town data but no separate statewide total
    of its own (see _synthesize_statewide_from_counties) gets a real,
    honestly-partial summary synthesized from that county/town data
    instead of falling through to a misleading "no votes yet".
    """
    from app.services.us_general_results import request_local_refresh
    request_local_refresh(race_id)
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")
    if race.office.state_fips != fips:
        raise HTTPException(status_code=404, detail="Race belongs to another state")

    # A ranked-choice race needs every round's own rows (see _rcv_summary,
    # which groups by round_number) -- race_calling_service.
    # statewide_latest_snapshots collapses to one row per candidate and
    # would silently discard every round but whichever one happened to
    # win the authority ordering. Every other race only ever shows its
    # single current tally (see _round_summary), so it can use that
    # SQL-ranked helper instead of loading and reducing this race's full
    # statewide history in Python on every request.
    from app.services.statewide_secondary import registry as secondary_registry
    canonical=secondary_registry().get('aliases',{}).get(str(race_id))
    if canonical and race.office.state_fips==fips:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(f'/api/state/{fips}/race/{canonical}/results',status_code=307)
    if race.is_rcv:
        snapshots = (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None))
            .all()
        )
    else:
        snapshots = race_calling_service.statewide_latest_snapshots(db, race_id)
    if not snapshots:
        snapshots = _synthesize_statewide_from_counties(db, race)

    # A genuinely uncontested race (exactly one real, non-withdrawn
    # candidate) projects as decided instantly -- being the only name on
    # the ballot IS the win, a logical certainty rather than a guess (see
    # race_calling_service.reconcile_status_from_sourced_results's own
    # identical uncontested check, which keeps Race.status=CALLED in sync
    # for the map/ticker's own benefit). Checked unconditionally, before
    # any poll-close/snapshot-dependent branch below, so it fires
    # regardless of whether polls have opened yet, closed yet, or any
    # vote data has been sourced at all. winner=True (never
    # projected_winner/math_clinched) since there's no vote-count
    # arithmetic behind this -- just the one name on the ballot -- so the
    # frontend's WINNER badge (not "PROJECTED WINNER") is the correct,
    # honest label. Still shows a real sourced vote count/share alongside
    # it whenever one already exists (never discards real data just
    # because the outcome was already certain without it).
    from app.services.georgia_results import active_candidates as current_candidates
    active = current_candidates(race)
    # Real, confirmed gap (2026-09-09, several MA 2026 primaries): a real
    # ballot can carry more than one active Candidate row (e.g. Governor
    # DEM's own real Matthew Dewar/Andrea James alongside Maura Healey)
    # while the Secretary of the Commonwealth's own certified export
    # still only discloses ONE of them individually -- the others' real
    # votes are real, but only ever folded into that office's real "All
    # Others" pool, never attributed to a specific person (this app never
    # fabricates a number for them just to make the row count match).
    # That's the exact same real shape as a literal one-name ballot: only
    # one candidate has any real, individually-known vote count to be a
    # share OF, so this widens the branch below to also cover it, rather
    # than leaving it to the ordinary multi-candidate path (which would
    # otherwise show that one real candidate's share of the real TOTAL
    # ballots cast -- including the same real blanks/write-ins this
    # branch's own vote_pct override exists to set aside).
    with_real_votes = [
        c for c in active
        if any(s.candidate_id == c.id and s.votes is not None for s in snapshots)
    ]
    solo_real_candidate = with_real_votes[0] if len(active) > 1 and len(with_real_votes) == 1 else None
    # A GENERAL race showing only one candidate isn't always genuinely
    # uncontested -- general_candidate_derivation.py only upserts a party's
    # nominee onto the GENERAL race once THAT party's own primary is
    # actually decided, so a still-LIVE/UPCOMING sibling primary under the
    # same office means the apparent "one name on the ballot" is just a
    # temporary derivation gap, not a real fact (see race_calling_service.
    # reconcile_status_from_sourced_results's identical guard -- real,
    # confirmed bug this closes, 2026-09-10: Rhode Island's Governor
    # general showed Helena Foulkes as an uncontested WINNER while Guckian
    # vs. Pelino's own real Republican primary was still LIVE).
    pending_sibling_primary = _has_pending_sibling_primary(race)
    if not pending_sibling_primary and (len(active) == 1 or solo_real_candidate is not None):
        nominee = active[0] if len(active) == 1 else solo_real_candidate
        # The single most authoritative snapshot for this candidate (see
        # race_calling_service.best_snapshot_per_candidate) -- NOT just the
        # first one found. Real, confirmed regression this closes
        # (2026-09-09, MA Attorney General): a candidate can carry more
        # than one real statewide snapshot over time (an earlier, real
        # "race called" marker with no vote count attached yet, alongside
        # this app's own later certified-count row) -- picking whichever
        # one happened to come back first from the DB could silently grab
        # the older, vote-less one and show blank votes/pct for a
        # candidate this app actually has real numbers for.
        nominee_snap = race_calling_service.best_snapshot_per_candidate(snapshots).get(nominee.id)
        return {
            "available": True,
            "uncontested": True,
            "no_votes_yet": False,
            "is_blanket_primary": False,
            "candidates": [{
                "name": nominee.name,
                "party": nominee.party,
                "incumbent": nominee.incumbent,
                "photo_url": _versioned_photo_url(nominee.photo_url),
                "votes": nominee_snap.votes if nominee_snap else None,
                # Real-terms this candidate's own real vote_pct (see
                # ResultSnapshot.vote_pct) is against the real total ballots
                # cast for the office, including real write-ins/blanks -- a
                # real 2026 MA example: Secretary of State's own William
                # Francis Galvin got 84.4% by that measure, the other 15.6%
                # being real blank ballots/write-ins, never an opposing
                # named candidate. "Uncontested" is real and true either
                # way (no one else was ever on the ballot), so this shows
                # 100% here instead -- share of the real NAMED vote, the
                # only real number an uncontested race even has an opponent
                # to be short of. User-directed standing rule (2026-09-08).
                "vote_pct": 1.0 if nominee_snap and nominee_snap.votes else (nominee_snap.vote_pct if nominee_snap else None),
                "is_final": True,
                "winner": True,
                "advanced": None,
                "withdrawn": False,
            }],
            "title": race.office.title,
            "description": race.office.description,
            "official_text": race.office.official_text,
            "ballot_summary": _ballot_summary_for(race),
            "pass_rule": _pass_rule_for(race),
            "is_modeled_scenario": False,
        }

    if snapshots:
        if race.is_rcv:
            result = _rcv_summary(db, race, snapshots)
        else:
            result = _round_summary(db, race, snapshots, _runoff_advanced_names(db, race), _is_blanket_primary(race))
        result["title"] = race.office.title
        result["description"] = race.office.description
        result["official_text"] = race.office.official_text
        result["ballot_summary"] = _ballot_summary_for(race)
        result["pass_rule"] = _pass_rule_for(race)
        result.update(_margin_scenario_stats(db, race))
        return result

    # A ballot preview ("no votes yet") is only honest for a race whose
    # polls genuinely haven't closed — e.g. a future general election with
    # nominees already set. A race whose polls HAVE closed but that simply
    # has no sourced results (a real gap, not "hasn't happened yet") must
    # say so plainly instead, or it'd misleadingly read as still upcoming.
    # (HYPOTHETICAL_MARGIN races always have snapshots the instant they're
    # created — see ingestion/compute_margin_scenarios.py — so this branch
    # never actually applies to one, but the flag is added defensively
    # below too rather than relying on that.)
    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)
    if calendar_service.effective_status(race, poll_closes, now) == RaceStatus.UPCOMING:
        result = _ballot_preview(db, race)
        if result.get("available"):
            result["title"] = race.office.title
            result["description"] = race.office.description
            result["official_text"] = race.office.official_text
            result["ballot_summary"] = _ballot_summary_for(race)
            result["pass_rule"] = _pass_rule_for(race)
            result.update(_margin_scenario_stats(db, race))
        return result

    # Polls have closed and no live results feed has produced anything for
    # this race yet — a real, disclosed gap (e.g. Wyoming: confirmed live
    # 2026-08-18 that sos.wyo.gov publishes no incremental live feed at
    # all, just a single delayed statewide drop — see
    # WyomingResultsProvider's docstring), not "hasn't happened yet".
    # Rather than a bare "data unavailable" that tells the user nothing at
    # all, show who's really running — the same real candidate roster +
    # relevance ordering as the UPCOMING ballot preview — with wording that
    # makes plain this is a closed race awaiting results, not a future one.
    if len(active) >= 2:
        result = _ballot_preview(db, race, polls_closed=True)
        if result.get("available"):
            result["title"] = race.office.title
            result["description"] = race.office.description
            result["official_text"] = race.office.official_text
            result["ballot_summary"] = _ballot_summary_for(race)
            result["pass_rule"] = _pass_rule_for(race)
            result.update(_margin_scenario_stats(db, race))
        return result

    return {"available": False, "reason": "data unavailable", "polls_closed": True}


def _ballot_summary_for(race: Race) -> dict | None:
    """The plain-language summary (about / what Yes does / what No does) of a ballot measure, or None for any other race or a measure with none on file."""
    office = race.office
    if office.type != OfficeType.BALLOT_MEASURE or office.state is None:
        return None
    return ballot_summaries.summary_for(office.state.abbr, office.district, race.election_date)


def _pass_rule_for(race: Race) -> str | None:
    """"60% rule" for a ballot measure that needs more than a simple majority to pass, from its reviewed passage rule; None for every other race."""
    from app.services import ballot_measure_calls
    return ballot_measure_calls.pass_rule_label(ballot_measure_calls.policy(race))


def _ballot_preview(db: Session, race: Race, polls_closed: bool = False) -> dict:
    """A "who's on the ballot" preview for a race with no votes yet — either
    a future GENERAL election whose nominees are already known from primary
    winners (see ingestion/derive_general_candidates.py) plus any sourced
    third-party/independent candidates, or (polls_closed=True) a race
    that's already happened but has no live-feed results at all yet — see
    race_results' own two call sites for exactly which. Either way, no one
    has cast/reported votes yet as far as this app can tell, so there's
    nothing to report a vote share for.
    """
    from app.services.georgia_results import active_candidates as current_candidates
    active = current_candidates(race)
    if not active:
        return {"available": False, "reason": "data unavailable", "polls_closed": polls_closed}

    # Real average polling standing (see polling_service.average_polling,
    # a DB-only read -- no live external call, cheap enough to run on every
    # ballot preview) is a stronger relevance signal than incumbency alone
    # when it exists. Needed live: Alaska's 16-candidate blanket Senate
    # primary has real polling for exactly its two actual frontrunners
    # (Sullivan, Peltola), who otherwise fell behind several minor,
    # never-polled candidates under a pure incumbent-then-alphabetical
    # sort. Falls back to incumbent-then-name for every candidate no real
    # poll has ever tested -- never a guessed ranking either way.
    polling = polling_service.average_polling(db, race)
    avg_pct_by_name = {c["name"]: c["avg_pct"] for c in polling["averaged"]} if polling else {}

    def _ballot_relevance(c: Candidate) -> tuple:
        polled = c.name in avg_pct_by_name
        return (not polled, -avg_pct_by_name.get(c.name, 0.0), not c.incumbent, c.name)

    ordered = sorted(active, key=lambda c: _relevance_sort_key(c, _ballot_relevance(c)))
    # A real, sourced historical-turnout baseline — NOT a live estimate
    # (there's no vote data at all yet) — see turnout_service.py's module
    # docstring. None whenever no sourced data exists for this state/race
    # yet; never a guessed fallback.
    expected_votes_left = _expected_votes_left(db, race)
    return {
        "available": True,
        "pct_reporting": 0.0,
        "is_final": False,
        "timestamp": None,
        "is_blanket_primary": _is_blanket_primary(race),
        "no_votes_yet": True,
        # Explicit, server-decided signal for the frontend's own candidate-
        # row renderer (see map_app.js's formatVoteLine) to use INSTEAD of
        # inferring "uncontested" purely from candidates.length === 1 --
        # real, confirmed bug this closes (2026-09-10, Rhode Island's
        # Governor general): a lone known nominee here can be a genuine
        # uncontested general OR just a still-pending derivation gap (see
        # _has_pending_sibling_primary) while the other party's own primary
        # is still undecided -- only this endpoint knows which.
        "uncontested": len(active) == 1 and not _has_pending_sibling_primary(race),
        "polls_closed": polls_closed,
        "expected_votes_left": expected_votes_left,
        "candidates": [
            {
                "name": c.name,
                "party": c.party,
                "incumbent": c.incumbent,
                "photo_url": _versioned_photo_url(c.photo_url),
                "votes": None,
                "vote_pct": None,
                "is_final": False,
                "winner": None,
                "advanced": None,
                "withdrawn": c.withdrawn,
            }
            for c in ordered
        ],
    }


@router.get("/api/state/{fips}/race/{race_id}/county/{county_fips}")
def county_detail(fips: str, race_id: int, county_fips: str, db: Session = Depends(get_db)):
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    snapshots = (
        db.query(ResultSnapshot)
        .filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips == county_fips)
        .all()
    )
    if not snapshots:
        return {"available": False, "reason": "data unavailable"}

    # County-level results are always first-choice only (never round-tagged;
    # only the statewide tally has published RCV rounds), so this always
    # uses the plain single-result summary — but the frontend still needs to
    # know the statewide race was RCV, to caveat that this isn't the final
    # county-level picture.
    result = _round_summary(db, race, snapshots, _runoff_advanced_names(db, race), _is_blanket_primary(race))
    result["is_rcv_statewide"] = race.is_rcv
    counted = sum(c.get("votes") or 0 for c in result.get("candidates", []))
    found = early_first_estimate.vote_estimate(early_first_estimate.remaining_by_parish(db, race), counted, result.get("pct_reporting"), bool(result.get("is_final")), county_fips)
    if found:
        result["expected_votes_left"], result["pct_reporting"], result["runoff_vote_estimate"] = found[0], found[1], True
    return result


@router.get("/api/state/{fips}/race/{race_id}/polling")
def race_polling(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Aggregate polling average for a race (see
    app/services/polling_service.py for the house-effect-corrected
    averaging logic, shared with the ticker's key-race poll items).

    For a past race this is inherently "the polling as of the time" — every
    loaded poll's field_end_date is on or before the day polls closed, since
    that's what was actually published; there's no separate "as of" cutoff
    to apply here beyond what was actually loaded.
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    result = polling_service.average_polling(db, race)
    if result is None:
        return {"available": False, "reason": "no qualifying polling found"}

    polls = result["polls"]
    candidates_by_id = result["candidates_by_id"]
    adjusted_by_poll = result["adjusted_by_poll"]

    # The rest of the ballot (candidates no poll asked about): in a blanket primary, who advanced; in a top-four general election every candidate on the ballot is an advancer.
    unpolled = result["unpolled_candidates"]
    if unpolled or (race.election_type == ElectionType.PRIMARY and _is_blanket_primary(race)):
        advanced: set[str] = set()
        order: dict[str, int] = {}
        if race.election_type == ElectionType.PRIMARY:
            summary = race_results(fips, race_id, db)
            ranked = summary.get("candidates", []) if isinstance(summary, dict) else []
            advanced = {c["name"] for c in ranked if c.get("advanced")}
            order = {c["name"]: i for i, c in enumerate(ranked)}
        else:
            advanced = {c["name"] for c in unpolled}
        for c in unpolled:
            c["advanced"] = c["name"] in advanced
        unpolled.sort(key=lambda c: (bool(c.get("withdrawn")), not c["advanced"], order.get(c["name"], 10**6), c["name"]))      # withdrawn candidates last
        if race.election_type == ElectionType.PRIMARY and advanced:
            for c in result["averaged"]:
                c["advanced"] = c["name"] in advanced                     # the polled candidates who advanced are marked too
    return {
        "available": True,
        "n_polls": len([p for p in polls if p.rcv_stage not in ("ROUND_1", "ROUND_2", "ROUND_3", "FINAL_ROUND")]) or len(polls),      # a ranked-choice poll counts once, not once per round
        "latest_field_end_date": polls[0].field_end_date.isoformat(),
        "candidates": result["averaged"],
        "final_round": result["final_round"],
        "unpolled_candidates": unpolled,
        # Added for race_polling.js's standalone detail page (the map
        # sidebar's own caller already has these from its own in-memory
        # race object, so this is purely additive, not a breaking change).
        "election_type": race.election_type.value,
        "election_date": race.election_date.isoformat() if race.election_date else None,
        "is_blanket_primary": _is_blanket_primary(race),
        "polls": [
            {
                "pollster": p.pollster,
                "field_end_date": p.field_end_date.isoformat(),
                "sample_size": p.sample_size,
                "population": p.population,
                "source_url": p.source_url,
                "margin_of_error": polling_service.poll_margin_of_error(p.sample_size),
                "rcv_stage": p.rcv_stage,
                "responses": {
                    candidates_by_id[cid].name: pct
                    for cid, pct in adjusted_by_poll.get(p.id, {}).items()
                    if cid in candidates_by_id
                },
            }
            for p in polls
        ],
    }


# On a public website these three sources are asked at most once per race per interval however many visitors open the page: one visitor's request used to be
# one (or several) outside requests, so a crowd -- or one script -- could exhaust the FEC key's hourly allowance or get the server's address blocked. A
# desktop launch keeps asking on every refresh, as before (security.upstream_cache is inert there).
_KALSHI_ODDS_CACHE = security.upstream_cache(20.0)
_KALSHI_HISTORY_CACHE = security.upstream_cache(300.0)
_FEC_CACHE = security.upstream_cache(1800.0)


@router.get("/api/state/{fips}/race/{race_id}/kalshi-odds")
def race_kalshi_odds(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Live Kalshi win-probability odds for a race (see
    app/services/kalshi_service.py) -- fetched fresh from Kalshi on
    every call, never cached, so this always reflects Kalshi's current
    price whenever the polling page is opened or refreshed.
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    result = _KALSHI_ODDS_CACHE.get(("race", race.id), lambda: kalshi_service.fetch_odds_for_race(db, race))
    if result is None:
        return {"available": False}
    return result


@router.get("/api/state/{fips}/race/{race_id}/kalshi-odds-history")
def race_kalshi_odds_history(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Historical Kalshi price series for a race's "Kalshi Odds Over
    Time" chart (see app/services/kalshi_service.py) -- fetched fresh
    from Kalshi's public candlestick API on every call.
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    result = _KALSHI_HISTORY_CACHE.get(("race", race.id), lambda: kalshi_service.fetch_odds_history_for_race(db, race))
    if result is None:
        return {"available": False}
    return result


@router.get("/api/state/{fips}/race/{race_id}/fundraising")
def race_fundraising(fips: str, race_id: int, db: Session = Depends(get_db)):
    """FEC campaign-finance totals for a race's candidates (see
    app/services/fec_service.py) -- fetched fresh from OpenFEC on every
    call. Senate/House races only; every other office type returns
    unavailable (FEC has no jurisdiction over state-level offices).
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    result = _FEC_CACHE.get(race.id, lambda: fec_service.fetch_fundraising_for_race(db, race))
    if result is None:
        return {"available": False}
    return result


@router.get("/api/generic-ballot/polling")
def generic_ballot_polling(db: Session = Depends(get_db)):
    """National "generic congressional ballot" polling average — same
    house-effect-corrected averaging as race_polling above (see
    app/services/polling_service.py's average_generic_ballot), just keyed
    by party directly instead of by Candidate, and not scoped to any one
    race. Response shape is deliberately identical to race_polling's so the
    frontend's polling bar-chart/trend-chart renderers work unmodified for
    both.
    """
    result = polling_service.average_generic_ballot(db)
    if result is None:
        return {"available": False, "reason": "no qualifying polling found"}

    polls = result["polls"]
    adjusted_by_poll = result["adjusted_by_poll"]
    labels = polling_service.GENERIC_BALLOT_PARTY_LABELS

    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0].field_end_date.isoformat(),
        "candidates": result["averaged"],
        # Added so race_polling.js's party-color logic (DEM=blue/REP=red)
        # actually applies here -- this response previously omitted these,
        # so the generic ballot's own detail page silently fell back to
        # arbitrary palette colors instead of the same blue/red used
        # everywhere else in the app.
        "election_type": "GENERAL",
        "election_date": None,
        "is_blanket_primary": False,
        "polls": [
            {
                "pollster": p.pollster,
                "field_end_date": p.field_end_date.isoformat(),
                "sample_size": p.sample_size,
                "population": p.population,
                "source_url": p.source_url,
                "margin_of_error": polling_service.poll_margin_of_error(p.sample_size),
                "responses": {
                    labels.get(party, party): pct
                    for party, pct in adjusted_by_poll.get(p.id, {}).items()
                },
            }
            for p in polls
        ],
    }


def _load_static_json(name: str) -> dict | None:
    from app.services import data_generations

    resolved = data_generations.default_store().resolve(name)               # the active generation, when a builder published this file as part of one (A23)
    path = resolved[0] if resolved else _STATIC_DIR / "data" / name
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# Real, declared 2026 Brazilian presidential candidates -- same real
# roster as BRAZIL_CANDIDATES in map_app.js, kept in sync by hand (no
# Brazilian equivalent of a Candidate row for this Python side to read
# from instead, same real reason brazil_client.py's own module docstring
# gives for why there's no ResultsProvider here either).
BRAZIL_CANDIDATE_FULL_NAMES = {
    "Lula": "Luiz Inácio Lula da Silva",
    "Bolsonaro": "Flávio Bolsonaro",
    "Caiado": "Ronaldo Caiado",
    "Zema": "Romeu Zema",
    "Santos": "Renan Santos",
    "Cury": "Augusto Cury",
}
BRAZIL_CANDIDATE_PARTIES = {
    "Lula": "Workers' Party",
    "Bolsonaro": "Liberal Party",
    "Caiado": "Social Democratic Party",
    "Zema": "NOVO",
    "Santos": "Mission",
    "Cury": "Avante",
}
BRAZIL_ELECTION_DATE = {"round1": "2026-10-04", "round2": "2026-10-25"}
# The same photos the Brazil map uses (BRAZIL_CANDIDATES in map_app.js).
BRAZIL_CANDIDATE_PHOTOS = {
    "Lula": "/static/images/brazil_candidates/lula_cut.png",
    "Bolsonaro": "/static/images/brazil_candidates/flavio_cut.png",
    "Caiado": "/static/images/brazil_candidates/caiado_cut.png",
    "Zema": "/static/images/brazil_candidates/zema_cut.png",
    "Santos": "/static/images/brazil_candidates/renan_cut.png",
}


def _attach_poll_margins(resp):
    """Gives every poll row and every aggregate (candidate / party average) of a country polling response its 95% margin of error, wherever one was not already set.

    * a poll's margin: polling_service.poll_margin_of_error from its published sample size ("margin_of_error", None without a sample size -- never made up);
    * an average's margin: polling_service.equal_weight_average_margin over the polls that average is made of -- the newest `n_polls` polls that include that candidate/party, since each
      country's average is an equal-weight mean of its most recent polls -- with sampling plus between-poll disagreement, and never below the polls' own typical margin.
    Responses that are not available, or that already carry a margin (the U.S. ones, Brazil's), pass through unchanged."""
    if not isinstance(resp, dict) or not resp.get("available"):
        return resp
    polls = resp.get("polls") or []
    for p in polls:
        if p.get("margin_of_error") is None:
            p["margin_of_error"] = polling_service.poll_margin_of_error(p.get("sample_size"))
    newest_first = sorted(polls, key=lambda p: p.get("field_end_date") or "", reverse=True)
    for c in resp.get("candidates") or []:
        if c.get("margin_of_error") is not None:
            continue
        covered = [p for p in newest_first if (p.get("responses") or {}).get(c.get("name")) is not None]
        if c.get("n_polls"):
            covered = covered[: c["n_polls"]]
        m = polling_service.equal_weight_average_margin([p["responses"][c["name"]] for p in covered], [p.get("sample_size") for p in covered])
        if m is None:
            continue
        pts = lambda v: f"{v * 100:.2f}"  # noqa: E731
        between = f" plus poll-to-poll disagreement +/-{pts(m['margin_between'])}" if m["margin_between"] is not None else ""
        c["margin_of_error"] = m["margin_of_error"]
        c["margin_sampling"] = m["margin_sampling"]
        c["margin_detail"] = (
            f"95% margin of error: +/-{pts(m['margin_of_error'])} points, for the average of {len(covered)} poll(s) of which {m['polls']} published a sample size. "
            f"Sampling +/-{pts(m['margin_sampling'])}{between}; never shown below the average of those polls' own margins (+/-{pts(m['margin_poll_average'])}), since polls share errors that sampling cannot measure."
        )
    return resp


def _with_poll_margins(fn):
    """Route decorator: runs _attach_poll_margins on the endpoint's response (see there)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        return _attach_poll_margins(fn(*args, **kwargs))
    return wrapper


def _brazil_poll_margin(poll: dict) -> float | None:
    """One Brazilian poll's 95% margin of error as a 0-1 fraction: the margin the pollster published ("±2 pp") when the data has one, else the margin its sample size implies."""
    m = re.search(r"(\d+(?:[.,]\d+)?)", poll.get("marginOfError") or "")
    if m:
        return float(m.group(1).replace(",", ".")) / 100
    return polling_service.poll_margin_of_error(poll.get("sampleSize"))


def _brazil_aggregate_margins(polls_raw: list[dict], average_window: dict | None) -> dict[str, dict]:
    """{candidate key: margin parts} for the headline average (the polls within the window of the newest one, as ingestion/build_brazil_polls.py averages them), from
    polling_service.random_effects_margin. No Brazilian history of how far poll averages have missed exists in this app, so no such term is added (the U.S. figure is not borrowed)."""
    dated = [p for p in polls_raw if p.get("fieldDate")]
    if not dated:
        return {}
    days = (average_window or {}).get("days", 21)
    cutoff = (date.fromisoformat(max(p["fieldDate"] for p in dated)) - timedelta(days=days)).isoformat()
    window = [p for p in dated if p["fieldDate"] >= cutoff]
    keys = {k for p in window for k in p["candidatePct"]}
    out = {}
    for key in keys:
        covered = [p for p in window if key in p["candidatePct"]]
        margin = polling_service.random_effects_margin([p["candidatePct"][key] / 100 for p in covered], [p.get("sampleSize") for p in covered])
        if margin is None:
            continue
        own = [m for m in (_brazil_poll_margin(p) for p in covered) if m is not None]
        average_of_polls = sum(own) / len(own) if own else None
        # The statistical margin of an average of many polls is small, but the polls share errors this app has no Brazilian record of; so the margin shown is never smaller than the
        # AVERAGE of the polls' own published margins (what one typical poll in the window carries).
        margin["margin_poll_average"] = average_of_polls
        margin["margin_statistical"] = margin["margin_of_error"]
        margin["margin_of_error"] = max(margin["margin_of_error"], average_of_polls or 0.0)
        out[key] = margin
    return out


def _brazil_polling_response(
    polls_raw: list[dict], averaged_raw: list[dict], round_key: str, average_window: dict | None = None,
) -> dict:
    """Reshapes ingestion/build_brazil_polls.py's own real JSON (0-100
    scale, short candidate keys) into the exact same real response shape
    race_polling(...) above returns for a US race (0-1 fraction, full
    candidate names) -- race_polling.js's bar/table/trend renderers then
    work completely unmodified for a real Brazilian race too, see that
    file's own countryApiUrl handling.
    """
    if not polls_raw:
        return {"available": False, "reason": "no qualifying polling found"}
    margins = _brazil_aggregate_margins(polls_raw, average_window)
    candidates = [
        {
            "name": BRAZIL_CANDIDATE_FULL_NAMES.get(a["candidate"], a["candidate"]),
            "party": BRAZIL_CANDIDATE_PARTIES.get(a["candidate"]),
            "photo_url": BRAZIL_CANDIDATE_PHOTOS.get(a["candidate"]),
            "avg_pct": a["avgPct"] / 100,
            "n_polls": a["pollCount"],
            # the average's own 95% margin (sampling error of the polls averaged plus how much they disagree with each other) -- None when too few polls to estimate it
            "margin_of_error": (margins.get(a["candidate"]) or {}).get("margin_of_error"),
            "margin_detail": (
                f"95% margin of error: +/-{margins[a['candidate']]['margin_of_error'] * 100:.2f} points, the average of the {margins[a['candidate']]['polls']} polls' own margins. "
                f"Statistically the average alone is +/-{margins[a['candidate']]['margin_statistical'] * 100:.2f} (sampling +/-{margins[a['candidate']]['margin_sampling'] * 100:.2f} "
                f"and poll disagreement +/-{margins[a['candidate']]['margin_between'] * 100:.2f}); the larger figure is shown because polls share errors that have not been measured for Brazil."
            ) if a["candidate"] in margins else None,
        }
        for a in averaged_raw
    ]
    polls = sorted((p for p in polls_raw if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        # The headline average covers the polls of the last few weeks (see
        # build_brazil_polls.AVERAGE_WINDOW_DAYS); the table and trend chart
        # below it carry every poll since January.
        "n_polls": (average_window or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": BRAZIL_ELECTION_DATE.get(round_key),
        # True -- every real candidate here runs under their own real
        # party (see BRAZIL_CANDIDATE_PARTIES), never a DEM-vs-REP
        # contest, so race_polling.js's own per-candidate-color path
        # (not its US-specific DEM=blue/REP=red one) is what should apply.
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "margin_of_error": _brazil_poll_margin(p),
                "population": "LV",
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {
                    BRAZIL_CANDIDATE_FULL_NAMES.get(k, k): pct / 100
                    for k, pct in p["candidatePct"].items()
                },
            }
            for p in polls
        ],
    }


@router.get("/api/brazil/polling/round1")
@_with_poll_margins
def brazil_polling_round1():
    """Real, sourced Round 1 (first-round) polling for Brazil's 2026
    presidential election -- see ingestion/build_brazil_polls.py's own
    module docstring. Same response shape as race_polling above.
    """
    data = _load_static_json("brazil_polls.json")
    if data is None:
        return {"available": False, "reason": "no qualifying polling found"}
    fr = data.get("firstRound", {})
    return _brazil_polling_response(fr.get("polls", []), fr.get("averaged", []), "round1", fr.get("averageWindow"))


@router.get("/api/brazil/polling/round2/{opponent}")
@_with_poll_margins
def brazil_polling_round2(opponent: str):
    """Real, sourced Round 2 (runoff) polling for one real hypothetical
    Lula-vs-X matchup -- see ingestion/build_brazil_polls.py's own
    per-matchup grouping. 404s for a real opponent key this app's own
    current data doesn't have a matchup for (never a silently-empty
    "available: false" for a genuinely unknown URL, which 404 signals
    more honestly).
    """
    data = _load_static_json("brazil_polls.json")
    if data is None or opponent not in data.get("secondRound", {}):
        raise HTTPException(status_code=404, detail="Unknown Brazil Round 2 matchup")
    matchup = data["secondRound"][opponent]
    return _brazil_polling_response(matchup.get("polls", []), matchup.get("averaged", []), "round2", matchup.get("averageWindow"))


def _france_polling_response(polls_raw: list[dict], averaged_raw: list[dict], round_key: str,
                             average_window: dict | None = None) -> dict:
    """france_polls.json (0-100, full candidate names) in the same response shape race_polling(...) returns for
    a US race (0-1 fractions), so race_polling.js's bar/table/trend renderers work unmodified -- same contract as
    _brazil_polling_response."""
    if not polls_raw:
        return {"available": False, "reason": "no qualifying polling found"}
    people = _france_candidates()
    meta_dates = (_load_static_json("france_polls.json") or {}).get("meta", {}).get("electionDates", {})
    polls = sorted((p for p in polls_raw if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (average_window or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": [
            {"name": a["candidate"], "party": (people.get(a["candidate"]) or {}).get("party"),
             "photo_url": (people.get(a["candidate"]) or {}).get("photo"),
             "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
            for a in averaged_raw
        ],
        "election_type": "PRIMARY",
        "election_date": meta_dates.get(round_key),
        # every candidate runs under their own party: race_polling.js's per-candidate colors, not DEM-vs-REP
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {name: pct / 100 for name, pct in p["candidatePct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/france/polling/round1")
@_with_poll_margins
def france_polling_round1():
    """Real, sourced first-round polling for France's 2027 presidential election -- see
    ingestion/build_france_polls.py. Same response shape as race_polling above."""
    data = _load_static_json("france_polls.json")
    if data is None:
        return {"available": False, "reason": "no qualifying polling found"}
    fr = data.get("firstRound", {})
    return _france_polling_response(fr.get("polls", []), fr.get("averaged", []), "round1", fr.get("averageWindow"))


@router.get("/api/france/kalshi-odds")
def france_kalshi_odds():
    return _KALSHI_ODDS_CACHE.get("france", kalshi_service.fetch_france_odds) or {"available": False}


@router.get("/api/france/kalshi-odds-history")
def france_kalshi_odds_history():
    return _KALSHI_HISTORY_CACHE.get("france", kalshi_service.fetch_france_odds_history) or {"available": False}


@router.get("/api/gambia/kalshi-odds")
def gambia_kalshi_odds():
    """Live Kalshi odds for The Gambia's presidential election (kalshi_service.fetch_gambia_odds)."""
    return _KALSHI_ODDS_CACHE.get("gambia", kalshi_service.fetch_gambia_odds) or {"available": False}


@router.get("/api/gambia/kalshi-odds-history")
def gambia_kalshi_odds_history():
    return _KALSHI_HISTORY_CACHE.get("gambia", kalshi_service.fetch_gambia_odds_history) or {"available": False}


@router.get("/api/brazil/kalshi-odds")
def brazil_kalshi_odds():
    """Live Kalshi odds for the two finalists (see
    kalshi_service.fetch_brazil_odds)."""
    return _KALSHI_ODDS_CACHE.get("brazil", kalshi_service.fetch_brazil_odds) or {"available": False}


@router.get("/api/brazil/kalshi-odds-history")
def brazil_kalshi_odds_history():
    return _KALSHI_HISTORY_CACHE.get("brazil", kalshi_service.fetch_brazil_odds_history) or {"available": False}


def _israel_seat_polling(data: dict) -> dict:
    """Israel's polls are published as SEATS of 120 (see israel_polling_client.parse_seat_polls), and nearly every recent poll is one. The same response shape as the percentage polls, with each
    party's share of the 120 seats standing where a vote share would (the average and each poll's responses), and `unit: "seats"` saying so."""
    total = 120
    # A poll of a parliamentary election is titled by the PARTY alone; the leader appears as the party's picture.
    candidates = [
        {"name": a["party"], "party_name": a["party"], "party": None, "photo_url": a.get("photo"), "avg_pct": a["avgSeats"] / total, "avg_seats": a["avgSeats"], "n_polls": a["pollCount"]}
        for a in data["seatAveraged"] if a["avgSeats"] > 0
    ]
    polls = sorted(data["seatPolls"], key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "unit": "seats",
        "n_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": "2026-10-27",
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": f"{p['pollster']} / {p['publisher']}" if p.get("publisher") else p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": "LV",
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: seats / total for k, seats in p["partySeats"].items()},
            }
            for p in polls
        ],
    }


@router.get("/api/israel/polling")
@_with_poll_margins
def israel_polling():
    """Real, sourced pre-election polling for Israel's 2026 Knesset
    election -- see ingestion/build_israel_polls.py's own module
    docstring. Same response shape as race_polling above, each real
    party standing in for a "candidate" (a closed-list PR election has
    no real individual candidate vote share to show instead, see
    israel_client.py's own module docstring on why this app's real
    results side already treats party as the seat-determining unit).
    """
    data = _load_static_json("israel_polls.json")
    if data is not None and data.get("seatPolls"):
        return _israel_seat_polling(data)
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {
            "name": a["party"],
            "party": None,
            "photo_url": a.get("photo"),
            "avg_pct": a["avgPct"] / 100,
            "n_polls": a["pollCount"],
        }
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": "2026-10-27",
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": f"{p['pollster']} / {p['publisher']}" if p.get("publisher") and p["publisher"] not in ("{{N/A}}", "") else p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": "LV",
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
            }
            for p in polls
        ],
    }


@router.get("/api/spain/polling")
@_with_poll_margins
def spain_polling():
    """Real, sourced polling for Spain's 29 November 2026 general election
    -- see ingestion/build_spain_polls.py. Same response shape as
    israel_polling above: each party stands in for a "candidate" (Spain's
    Congress is elected by list proportional representation).
    """
    data = _load_static_json("spain_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {
            "name": a["party"],
            "party": None,
            "photo_url": a.get("photo"),
            "color": a.get("color"),
            "avg_pct": a["avgPct"] / 100,
            "n_polls": a["pollCount"],
        }
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": "2026-11-29",
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": None,
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
            }
            for p in polls
        ],
    }


@router.get("/api/bulgaria/polling/president")
@_with_poll_margins
def bulgaria_polling():
    """Real, sourced polling for Bulgaria's 25 October 2026 presidential election -- see ingestion/build_bulgaria_president.py.
    Same response shape as elsalvador_polling: head-to-head candidate polls (undecided and non-voters already excluded by
    Wikipedia's recalculation); the average covers the 30 days before the newest poll."""
    block = (_load_static_json("bulgaria_polls.json") or {}).get("president") or {}
    if not block.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    polls = sorted((p for p in block["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (block.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": [
            {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
             "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
            for a in block["averaged"]
        ],
        "election_type": "GENERAL",
        "election_date": BULGARIA_PRESIDENTIAL_DATE.isoformat(),
        "is_blanket_primary": False,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/elsalvador/polling/{office}")
@_with_poll_margins
def elsalvador_polling(office: str):
    """Real, sourced polling for El Salvador's 28 February 2027 elections -- see ingestion/build_elsalvador_polls.py.
    Same response shape as italy_polling below: each party stands in for a "candidate" (the presidential series is
    party preference for the presidency, since no head-to-head candidate polls exist yet). The average covers the
    last 30 days before the newest poll; undecided answers are not redistributed."""
    if office not in ("president", "legislative"):
        raise HTTPException(status_code=404)
    block = (_load_static_json("elsalvador_polls.json") or {}).get(office) or {}
    if not block.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    polls = sorted((p for p in block["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (block.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": [
            {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
             "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
            for a in block["averaged"]
        ],
        "election_type": "PRIMARY",
        "election_date": ELSALVADOR_ELECTION_DATE.isoformat(),
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/italy/polling")
@_with_poll_margins
def italy_polling():
    """Real, sourced vote-intention polling for Italy's next general election (no later than 22 December 2027) --
    see ingestion/build_italy_polls.py. Same response shape as spain_polling above: each party stands in for a
    "candidate" (both houses are elected on party lists). The average covers the last 30 days before the newest poll."""
    data = _load_static_json("italy_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
         "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": None,
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/legislature/{key}/polling")
@_with_poll_margins
def legislature_polling(key: str):
    """Real, sourced vote-intention polling for an upcoming legislative election -- see ingestion/build_legislature_polls.py.
    Same response shape as poland_polling below: each party stands in for a "candidate". The average covers the last 30 days before the newest poll."""
    leg = _polled_legislature(key)
    return _upcoming_polling_response(_load_static_json(f"leg_{leg['key']}_polls.json") if leg else None)


@router.get("/api/president/{key}/polling")
@_with_poll_margins
def upcoming_president_polling(key: str):
    """Sourced voting-intention polls of the people named for an upcoming presidential race -- see ingestion/build_upcoming_president_polls.py.
    The average covers the last 60 days before the newest poll. A name here is not a confirmed candidate."""
    ev = _polled_president(key)
    return _upcoming_polling_response(_load_static_json(f"com_{ev['key']}_polls.json") if ev else None)


def _upcoming_polling_response(data: dict | None) -> dict:
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"), "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": None,
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/poland/polling")
@_with_poll_margins
def poland_polling():
    """Real, sourced vote-intention polling for Poland's next parliamentary election (due by 11 November 2027) --
    see ingestion/build_poland_polls.py. Same response shape as spain_polling above: each party stands in for a
    "candidate" (both houses are elected on party lists). The average covers the last 30 days before the newest poll."""
    data = _load_static_json("poland_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
         "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": None,
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/estonia/polling")
@_with_poll_margins
def estonia_polling():
    """Real, sourced vote-intention polling for Estonia's next parliamentary election (due by 7 March 2027) --
    see ingestion/build_estonia_polls.py. Same response shape as spain_polling above: each party stands in for a
    "candidate" (both houses are elected on party lists). The average covers the last 30 days before the newest poll."""
    data = _load_static_json("estonia_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
         "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": None,
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/slovakia/polling")
@_with_poll_margins
def slovakia_polling():
    """Real, sourced vote-intention polling for Slovakia's next parliamentary election (due by 28 September 2027) --
    see ingestion/build_slovakia_polls.py. Same response shape as spain_polling above: each party stands in for a
    "candidate" (both houses are elected on party lists). The average covers the last 30 days before the newest poll."""
    data = _load_static_json("slovakia_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    candidates = [
        {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
         "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": None,
        "is_blanket_primary": True,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/serbia/polling")
@_with_poll_margins
def serbia_polling():
    """Real, sourced polling for Serbia's 25 October 2026 parliamentary
    election -- see ingestion/build_serbia_polls.py. Same response shape as
    spain_polling above: each electoral list stands in for a "candidate"
    (the National Assembly is elected by closed-list proportional
    representation). The headline average covers the polls of the last
    build_serbia_polls.AVERAGE_WINDOW_DAYS days; the table and trend chart
    carry every 2026 poll.
    """
    data = _load_static_json("serbia_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    window = data.get("averageWindow") or {}
    candidates = [
        {
            "name": a["party"],
            "party": None,
            "photo_url": a.get("photo"),
            "color": a.get("color"),
            "avg_pct": a["avgPct"] / 100,
            "n_polls": a["pollCount"],
        }
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": window.get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": "2026-10-25",
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": None,
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
            }
            for p in polls
        ],
    }


@router.get("/api/serbia/polling/president")
@_with_poll_margins
def serbia_president_polling():
    """Real, sourced polling for Serbia's presidential election of 27 December 2026 -- see
    ingestion/build_serbia_presidential_polls.py. Same response shape as serbia_polling above. A survey that
    published only some candidates' figures is shown with only those."""
    data = _load_static_json("serbia_presidential_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "summary_note": data.get("note"),
        "candidates": [
            {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
             "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
            for a in data["averaged"]
        ],
        "election_type": "GENERAL",
        "election_date": "2026-12-27",
        "is_blanket_primary": False,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
             "partial_release": p.get("partialRelease", False), "not_averaged": p.get("notAveraged", False)}
            for p in polls
        ],
    }


@router.get("/api/gambia/polling")
@_with_poll_margins
def gambia_polling():
    """Real, sourced polling for The Gambia's presidential election of 5 December 2026 -- see ingestion/build_gambia_polls.py. Same response shape as
    serbia_president_polling above."""
    data = _load_static_json("gambia_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    polls = sorted(data["polls"], key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": (data.get("averageWindow") or {}).get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"],
        "summary_note": data.get("note"),
        "candidates": [
            {"name": a["party"], "party": None, "photo_url": a.get("photo"), "color": a.get("color"),
             "avg_pct": a["avgPct"] / 100, "n_polls": a["pollCount"]}
            for a in data["averaged"]
        ],
        "election_type": "GENERAL",
        "election_date": "2026-12-05",
        "is_blanket_primary": False,
        "polls": [
            {"pollster": p["pollster"], "field_end_date": p["fieldDate"], "sample_size": p["sampleSize"],
             "population": None, "source_url": p["sourceUrl"], "house_effect_party": None, "house_effect_pts": None,
             "responses": {k: pct / 100 for k, pct in p["partyPct"].items()}}
            for p in polls
        ],
    }


@router.get("/api/australia/polling")
@_with_poll_margins
def australia_polling():
    """Real, sourced polling for the Victorian state election of 28 November
    2026 -- see ingestion/build_australia_polls.py. Same response shape as
    serbia_polling above: each party stands in for a "candidate". The headline
    average covers the polls of the last build_australia_polls.AVERAGE_WINDOW_DAYS
    days; the table and trend chart carry every poll kept from the 2026, 2025
    and 2024 tables of Wikipedia's polling page.
    """
    data = _load_static_json("australia_polls.json")
    if data is None or not data.get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    window = data.get("averageWindow") or {}
    candidates = [
        {
            "name": a["party"],
            "party": None,
            "photo_url": a.get("photo"),
            "color": a.get("color"),
            "avg_pct": a["avgPct"] / 100,
            "n_polls": a["pollCount"],
        }
        for a in data["averaged"]
    ]
    polls = sorted((p for p in data["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": window.get("nPolls", len(polls)),
        "total_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": data.get("electionDate", "2026-11-28"),
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": None,
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
            }
            for p in polls
        ],
    }


@router.get("/api/nz/polling")
@_with_poll_margins
def nz_polling():
    """Real, sourced pre-election party-vote polling for New Zealand's
    2026 general election -- see ingestion/build_nz_election_results.py's
    own module docstring. Same response shape as race_polling above, each
    real party standing in for a "candidate" (New Zealand's own MMP
    system makes the real party vote the seat-determining number, same
    real reason israel_polling above treats party as the unit)."""
    data = _load_static_json("nz_election_results.json")
    if data is None or not data.get("partyVote", {}).get("polls"):
        return {"available": False, "reason": "no qualifying polling found"}
    party_vote = data["partyVote"]
    candidates = [
        {
            "name": p["name"],
            "party": None,
            "photo_url": p.get("photo"),
            "avg_pct": p["pollingAvgPct"] / 100 if p["pollingAvgPct"] is not None else None,
            "n_polls": p["pollCount"],
        }
        for p in party_vote["parties"]
        if p["pollingAvgPct"] is not None
    ]
    polls = sorted((p for p in party_vote["polls"] if p.get("fieldDate")), key=lambda p: p["fieldDate"], reverse=True)
    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0]["fieldDate"] if polls else None,
        "candidates": candidates,
        "election_type": "PRIMARY",
        "election_date": data["electionDate"],
        "is_blanket_primary": True,
        "polls": [
            {
                "pollster": p["pollster"],
                "field_end_date": p["fieldDate"],
                "sample_size": p["sampleSize"],
                "population": None,
                "source_url": p["sourceUrl"],
                "house_effect_party": None,
                "house_effect_pts": None,
                "responses": {k: pct / 100 for k, pct in p["partyPct"].items()},
            }
            for p in polls
        ],
    }


# Human-readable label for each TopicPoll.topic key -- the single place
# both the page title and the /polls Misc. card text are derived from, so
# they can never drift apart.
TOPIC_LABELS = {
    "PRESIDENTIAL_APPROVAL": "Presidential Job Approval Rating",
    "DSA_FAVORABILITY_DEM": "DSA Popularity Among Democrats",
    "DSA_FAVORABILITY_IND": "DSA Popularity Among Independents",
    "RIGHT_DIRECTION": "Is the Country Moving in the Right Direction?",
    "MOST_IMPORTANT_ISSUE": "Most Important Election Issues",
}


@router.get("/api/topic-poll/{topic}/polling")
def topic_poll_polling(topic: str, db: Session = Depends(get_db)):
    """Polling average for a non-race topic (presidential approval, an
    organization's favorability among a named subgroup, etc) -- same
    house-effect-corrected-when-applicable averaging pattern as
    race_polling/generic_ballot_polling above (see
    app/services/polling_service.py's average_topic_poll), keyed by each
    poll's own free-text response label instead of party/Candidate.
    Response shape is deliberately identical to those two so the frontend's
    bar-chart/table/trend-chart renderers (race_polling.js) work unmodified.
    """
    if topic not in TOPIC_LABELS:
        raise HTTPException(status_code=404, detail="Unknown poll topic")

    result = polling_service.average_topic_poll(db, topic)
    if result is None:
        return {"available": False, "reason": "no qualifying polling found"}

    polls = result["polls"]
    adjusted_by_poll = result["adjusted_by_poll"]

    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0].field_end_date.isoformat(),
        "candidates": result["averaged"],
        # Neither a specific race nor the two-party generic ballot -- routes
        # buildTrendSeries in race_polling.js to its generic per-label-color
        # branch rather than the DEM/REP-specific one.
        "election_type": "TOPIC",
        "election_date": None,
        "is_blanket_primary": False,
        "polls": [
            {
                "pollster": p.pollster,
                "field_end_date": p.field_end_date.isoformat(),
                "sample_size": p.sample_size,
                "population": p.population,
                "source_url": p.source_url,
                "margin_of_error": polling_service.poll_margin_of_error(p.sample_size),
                "responses": adjusted_by_poll.get(p.id, {}),
            }
            for p in polls
        ],
    }
