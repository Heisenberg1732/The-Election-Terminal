"""National map, state drill-down, and their supporting JSON/GeoJSON endpoints."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload
from starlette.requests import Request

from app.db import get_db
from app.geo.load_boundaries import (
    TOWN_LEVEL_STATE_FIPS,
    counties_clipped_to_district,
    load_states,
    seed_counties_for_state,
    seed_districts_for_state,
    seed_town_subdivisions_for_state,
)
from app.models.election import (
    Candidate,
    County,
    CountyVoterRegistration,
    District,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)
from app.services import calendar_service, polling_service, turnout_service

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
    races_by_state: dict[str, list[Race]] = {}
    for r in q.all():
        races_by_state.setdefault(r.office.state_fips, []).append(r)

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
            }
            continue

        # Editorial "marquee race" flag (see ingestion/key_races.csv) — true
        # if any office contributing to this summary is flagged, so with an
        # office_type filter applied this reflects specifically that office.
        is_key_race = any(r.office.is_key_race for r in races)
        poll_closes = poll_closes_by_state.get(state.fips, [])
        overall, next_close = calendar_service.overall_status(races, poll_closes, now)
        summaries[state.fips] = {
            "fips": state.fips,
            "abbr": state.abbr,
            "name": state.name,
            "status": overall,
            "next_poll_close_et": next_close.isoformat() if next_close else None,
            "is_key_race": is_key_race,
        }
    return summaries


@router.get("/")
def index(request: Request):
    return templates.TemplateResponse(
        request, "map.html", {"initial_state_fips_json": "null", "state_name": None}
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
        _STATE_GEOMETRY_CACHE = {row["STATEFP"]: row["geometry"].__geo_interface__ for _, row in gdf.iterrows()}
    return _STATE_GEOMETRY_CACHE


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
        {"initial_state_fips_json": json.dumps(fips), "state_name": state.name},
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
        {"initial_state_fips_json": json.dumps(fips), "state_name": state.name},
    )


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
        .filter(Office.state_fips == fips, Office.type != OfficeType.HYPOTHETICAL_MARGIN)
    )
    if election_type is not None:
        q = q.filter(Race.election_type == election_type)
    races = q.all()

    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)

    out = []
    for r in races:
        out.append({
            "id": r.id,
            "office_type": r.office.type.value,
            "district": r.office.district,
            "title": r.office.title,
            "election_type": r.election_type.value,
            "party": r.party,
            "is_runoff": r.is_runoff,
            "is_key_race": r.office.is_key_race,
            "election_date": r.election_date.isoformat(),
            "status": calendar_service.effective_status(r, poll_closes, now).value,
            "next_poll_close_et": (
                calendar_service.latest_poll_close_et(r.election_date, poll_closes).isoformat()
                if calendar_service.latest_poll_close_et(r.election_date, poll_closes)
                else None
            ),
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
def state_counties_geojson(fips: str, race_id: int | None = None, db: Session = Depends(get_db)):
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

    race = db.get(Race, race_id) if race_id is not None else None

    # Batched instead of one ResultSnapshot query per county — the original
    # per-county version issued len(counties) round trips (254 for Texas),
    # measured at ~3s for a race with full statewide county coverage (e.g. a
    # Margin Map scenario, which — unlike a typical partially-reporting live
    # race — always has every county populated at once). Same fix, same
    # reasoning as _state_summaries above: one query for the whole race,
    # grouped by county in Python.
    snapshots_by_county: dict[str, list[ResultSnapshot]] = {}
    if race is not None:
        for s in (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None))
            .all()
        ):
            snapshots_by_county.setdefault(s.county_fips, []).append(s)
    # _runoff_advanced_names issues its own DB query and depends only on
    # `race`, not on any individual county — hoisted out of the loop below
    # for the same reason as snapshots_by_county above (was previously
    # re-run once per county).
    advanced_names = _runoff_advanced_names(db, race) if race is not None else None
    is_blanket = _is_blanket_primary(race)

    features = []
    for county in counties:
        if not county.geometry_geojson:
            continue
        geom = json.loads(county.geometry_geojson)["features"][0]["geometry"]

        props = {"fips": county.fips, "name": county.name, "has_results": False}
        if race is not None:
            snapshots = snapshots_by_county.get(county.fips, [])
            if snapshots:
                # Latest snapshot per candidate, in case of multiple over time (e.g. a runoff).
                latest_by_candidate: dict[int, ResultSnapshot] = {}
                for s in snapshots:
                    current = latest_by_candidate.get(s.candidate_id)
                    if current is None or s.timestamp > current.timestamp:
                        latest_by_candidate[s.candidate_id] = s
                latest = sorted(
                    latest_by_candidate.values(),
                    key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0,
                    reverse=True,
                )
                leader = latest[0]
                # Margin of victory = leader's share minus runner-up's share, only
                # computable when both have a sourced vote_pct (never estimated).
                ranked_pct = [s.vote_pct for s in latest if s.vote_pct is not None]
                margin = ranked_pct[0] - ranked_pct[1] if len(ranked_pct) >= 2 else None

                props.update({
                    "has_results": True,
                    "leading_candidate": leader.candidate.name,
                    "leading_party": leader.candidate.party,
                    "leading_vote_pct": leader.vote_pct,
                    "margin": margin,
                    "pct_reporting": leader.pct_reporting,
                    "is_final": leader.is_final,
                    "candidates": _sorted_candidates(latest, advanced_names, is_blanket),
                })

        features.append({"type": "Feature", "geometry": geom, "properties": props})

    return JSONResponse({"type": "FeatureCollection", "features": features})


_VOTER_REGISTRATION_MODES = ("general", "republican", "democratic", "other")


def _voter_registration_value(reg: CountyVoterRegistration, mode: str) -> int | None:
    """The real, sourced figure backing one mode's choropleth.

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
    """
    if mode not in _VOTER_REGISTRATION_MODES:
        raise HTTPException(status_code=400, detail=f"Unknown mode {mode!r}; expected one of {sorted(_VOTER_REGISTRATION_MODES)}")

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

    reg_by_county = {
        r.county_fips: r
        for r in db.query(CountyVoterRegistration)
        .filter(CountyVoterRegistration.county_fips.in_([c.fips for c in counties]))
        .all()
    }
    values_by_county = {
        fips_: value
        for fips_, r in reg_by_county.items()
        if (value := _voter_registration_value(r, mode)) is not None
    }
    state_total = sum(values_by_county.values())

    # General mode also breaks each county — and the statewide total — down
    # by party, wherever that's actually sourced (same gate as the "other"
    # mode above: both major-party columns present). A county's absence
    # here is a real, disclosed gap, not a fabricated 0/0/0 split.
    party_totals = {"dem": 0, "rep": 0, "other": 0}
    counties_with_party = 0

    features = []
    for county in counties:
        if not county.geometry_geojson:
            continue
        geom = json.loads(county.geometry_geojson)["features"][0]["geometry"]

        reg = reg_by_county.get(county.fips)
        value = values_by_county.get(county.fips)
        props = {"fips": county.fips, "name": county.name, "has_data": False}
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
        "counties_with_data": len(values_by_county),
        "counties_total": len(counties),
    }
    if mode == "general" and counties_with_party:
        summary["party_breakdown"] = {
            **party_totals,
            "counties_with_data": counties_with_party,
        }

    return JSONResponse({
        "type": "FeatureCollection",
        "features": features,
        "summary": summary,
    })


@router.get("/api/state/{fips}/districts.geojson")
def state_districts_geojson(fips: str, db: Session = Depends(get_db)):
    """US House district boundaries for a state, each tagged with its own
    race status/key-race flag (mirrors the national map's per-state rollup,
    just computed per district instead — every district has its own
    Office/Race rows, unlike Senate/Governor's single statewide race).
    A state with only one district (is_at_large) is still returned normally
    here; the frontend is what decides to skip straight to that district's
    county view instead of showing a one-item district list.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    # Always re-seed rather than only-if-empty: district boundary sources
    # (mid-decade redistricting overrides, the water-body clip) can change
    # independently of whether this state has been seeded before, and a
    # once-seeded DB row would otherwise serve stale geometry forever. The
    # underlying shapefiles/ArcGIS responses are disk-cached, so this is
    # cheap after the first request of the process.
    seed_districts_for_state(db, fips)
    districts = db.query(District).filter(District.state_fips == fips).all()

    poll_closes = db.query(PollClose).filter(PollClose.state_fips == fips).all()
    now = datetime.now(timezone.utc)

    # Batched instead of one Office lookup + one Race query per district —
    # same fix as _state_summaries and for the same reason: this used to
    # issue 2 * len(districts) queries (e.g. 104 for California's 52
    # districts) on every House district-list load.
    offices = db.query(Office).filter(Office.state_fips == fips, Office.type == OfficeType.HOUSE).all()
    office_by_district = {o.district: o for o in offices}
    races_by_office_id: dict[int, list[Race]] = {}
    office_ids = [o.id for o in offices]
    if office_ids:
        for r in db.query(Race).filter(Race.office_id.in_(office_ids)).all():
            races_by_office_id.setdefault(r.office_id, []).append(r)

    features = []
    for district in districts:
        if not district.geometry_geojson:
            continue
        geom = json.loads(district.geometry_geojson)["features"][0]["geometry"]

        office = office_by_district.get(district.district_number)
        races = races_by_office_id.get(office.id, []) if office else []
        status, next_close = calendar_service.overall_status(races, poll_closes, now) if races else ("NO_DATA", None)

        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {
                "fips": district.fips,
                "district_number": district.district_number,
                "name": district.name,
                "is_at_large": district.is_at_large,
                "cook_pvi": district.cook_pvi,
                "status": status,
                "next_poll_close_et": next_close.isoformat() if next_close else None,
                "is_key_race": bool(office and office.is_key_race),
            },
        })

    return JSONResponse({"type": "FeatureCollection", "features": features})


@router.get("/api/state/{fips}/district/{district_fips}/races")
def district_races(
    fips: str,
    district_fips: str,
    election_type: ElectionType | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Races for a single House district — same shape as /api/state/{fips}/races,
    scoped to one district's Office instead of a whole state's statewide office."""
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")
    district = db.get(District, district_fips)
    if district is None or district.state_fips != fips:
        raise HTTPException(status_code=404, detail="Unknown district")

    office = (
        db.query(Office)
        .filter(Office.state_fips == fips, Office.type == OfficeType.HOUSE, Office.district == district.district_number)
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

    out = []
    for r in races:
        out.append({
            "id": r.id,
            "office_type": r.office.type.value,
            "district": r.office.district,
            "title": r.office.title,
            "election_type": r.election_type.value,
            "party": r.party,
            "is_runoff": r.is_runoff,
            "is_key_race": r.office.is_key_race,
            "election_date": r.election_date.isoformat(),
            "status": calendar_service.effective_status(r, poll_closes, now).value,
            "next_poll_close_et": (
                calendar_service.latest_poll_close_et(r.election_date, poll_closes).isoformat()
                if calendar_service.latest_poll_close_et(r.election_date, poll_closes)
                else None
            ),
        })
    return out


@router.get("/api/state/{fips}/district/{district_fips}/counties.geojson")
def district_counties_geojson(fips: str, district_fips: str, race_id: int | None = None, db: Session = Depends(get_db)):
    """County (or, for Maine, township) geometry clipped to a single House
    district's boundary, optionally joined to a race's county-level results —
    same result-shaping as state_counties_geojson, just scoped to a district's
    clipped county set instead of a whole state's. See counties_clipped_to_district
    for why the geometry itself is computed on demand rather than read from
    the (whole-county) County table.
    """
    state = db.get(State, fips)
    if state is None:
        raise HTTPException(status_code=404, detail="Unknown state FIPS code")

    # Same always-refresh reasoning as state_districts_geojson above — keep
    # the District table in sync with the current boundary sources before
    # validating the requested district against it.
    seed_districts_for_state(db, fips)
    district = db.get(District, district_fips)
    if district is None or district.state_fips != fips:
        raise HTTPException(status_code=404, detail="Unknown district")

    clipped = counties_clipped_to_district(fips, district_fips)
    race = db.get(Race, race_id) if race_id is not None else None

    # Same N+1 fix as state_counties_geojson above — one query for the whole
    # race instead of one per county in the district.
    snapshots_by_county: dict[str, list[ResultSnapshot]] = {}
    if race is not None:
        for s in (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None))
            .all()
        ):
            snapshots_by_county.setdefault(s.county_fips, []).append(s)
    advanced_names = _runoff_advanced_names(db, race) if race is not None else None
    is_blanket = _is_blanket_primary(race)

    features = []
    for _, row in clipped.iterrows():
        geom = row["geometry"].__geo_interface__
        county_fips = row["GEOID"]

        props = {"fips": county_fips, "name": row["DISPLAY_NAME"], "has_results": False}
        if race is not None:
            snapshots = snapshots_by_county.get(county_fips, [])
            if snapshots:
                latest_by_candidate: dict[int, ResultSnapshot] = {}
                for s in snapshots:
                    current = latest_by_candidate.get(s.candidate_id)
                    if current is None or s.timestamp > current.timestamp:
                        latest_by_candidate[s.candidate_id] = s
                latest = sorted(
                    latest_by_candidate.values(),
                    key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0,
                    reverse=True,
                )
                leader = latest[0]
                ranked_pct = [s.vote_pct for s in latest if s.vote_pct is not None]
                margin = ranked_pct[0] - ranked_pct[1] if len(ranked_pct) >= 2 else None

                props.update({
                    "has_results": True,
                    "leading_candidate": leader.candidate.name,
                    "leading_party": leader.candidate.party,
                    "leading_vote_pct": leader.vote_pct,
                    "margin": margin,
                    "pct_reporting": leader.pct_reporting,
                    "is_final": leader.is_final,
                    "candidates": _sorted_candidates(latest, advanced_names, is_blanket),
                })

        features.append({"type": "Feature", "geometry": geom, "properties": props})

    return JSONResponse({"type": "FeatureCollection", "features": features})


def _candidate_dict(
    s: ResultSnapshot, advanced_names: set[str] | None = None, suppress_winner: bool = False
) -> dict:
    # A candidate can be flagged winner=True by the source data purely
    # because they led that particular contest, even when the office was
    # actually unresolved (it went to a runoff). If we know — from a real
    # runoff Race that actually exists for this office/party — who advanced,
    # that's a more accurate signal than the source's raw "winner" flag, so
    # it takes precedence rather than showing someone as having "won" a race
    # that in fact isn't decided yet.
    winner = s.winner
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
    return {
        "name": s.candidate.name,
        "party": s.candidate.party,
        "incumbent": s.candidate.incumbent,
        "photo_url": s.candidate.photo_url,
        "votes": s.votes,
        "vote_pct": s.vote_pct,
        "is_final": s.is_final,
        "winner": winner,
        "advanced": advanced,
        "withdrawn": s.candidate.withdrawn,
    }


def _sorted_candidates(
    snapshots: list[ResultSnapshot], advanced_names: set[str] | None = None, suppress_winner: bool = False
) -> list[dict]:
    # A candidate who's since dropped out shouldn't appear in a "who's
    # running" roster — see Candidate.withdrawn.
    active = [s for s in snapshots if not s.candidate.withdrawn]
    return [
        _candidate_dict(s, advanced_names, suppress_winner)
        for s in sorted(active, key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0, reverse=True)
    ]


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
    return len(race.candidates) > 1


def _runoff_advanced_names(db: Session, race: Race | None) -> set[str] | None:
    """Candidate names in the runoff race that followed this one, if any.

    Only meaningful for a non-runoff race that actually produced a runoff —
    used to correct the "winner" display on the first-round race (see
    _candidate_dict) without touching the stored data.
    """
    if race is None or race.is_runoff:
        return None
    runoff = (
        db.query(Race)
        .filter(
            Race.office_id == race.office_id,
            Race.election_type == race.election_type,
            Race.party == race.party,
            Race.is_runoff.is_(True),
        )
        .first()
    )
    if runoff is None:
        return None
    return {c.name for c in runoff.candidates}


def _expected_votes_left(snapshots: list[ResultSnapshot], is_final: bool, pct_reporting: float | None) -> int | None:
    """Rough estimate of votes still outstanding, derived from real reported
    data (votes counted so far and the fraction of precincts reporting) —
    assumes turnout is roughly even across precincts, so this is a real,
    disclosed *estimate*, not a certified number. None (not a fabricated 0)
    whenever there isn't enough reported data yet to estimate from at all.
    """
    if is_final:
        return 0
    if not pct_reporting or pct_reporting <= 0:
        return None
    if pct_reporting >= 1.0:
        return 0
    total_votes = sum(s.votes for s in snapshots if s.votes is not None)
    if total_votes <= 0:
        return None
    return round(total_votes * (1 - pct_reporting) / pct_reporting)


# Most recent comparable midterm — kept as one constant so _ballot_preview,
# _round_summary, and _rcv_summary all cite the same source year.
_TURNOUT_PROJECTION_YEAR = 2022


def _projected_votes_left(db: Session, race: Race) -> tuple[int | None, int | None]:
    """(projected_votes_left, projected_votes_left_year) — the historical-
    turnout fallback used whenever there's no live signal to extrapolate
    from yet (0%/no reporting), same real-data-or-nothing rule as
    turnout_service itself. Callers pass this alongside expected_votes_left
    (the live extrapolation); the frontend prefers whichever is present.
    """
    projected = turnout_service.project_expected_turnout_for_race(db, race, year=_TURNOUT_PROJECTION_YEAR)
    return projected, (_TURNOUT_PROJECTION_YEAR if projected is not None else None)


def _round_summary(
    db: Session,
    race: Race,
    snapshots: list[ResultSnapshot],
    advanced_names: set[str] | None = None,
    suppress_winner: bool = False,
) -> dict:
    """Latest-per-candidate statewide result summary.

    Only ever the single current tally — no first-round/final split. Some
    races genuinely have multiple ResultSnapshot timestamps (a fresher data
    pull superseding an older one), but that's an ingestion-history detail,
    not a second real result worth showing side by side; only the latest
    snapshot per candidate is used. Actual multi-stage tabulation (ranked-
    choice voting) is a different, explicit thing — see _rcv_summary, used
    instead of this whenever Race.is_rcv is true.
    """
    latest_by_candidate: dict[int, ResultSnapshot] = {}
    for s in snapshots:
        cur_latest = latest_by_candidate.get(s.candidate_id)
        if cur_latest is None or s.timestamp > cur_latest.timestamp:
            latest_by_candidate[s.candidate_id] = s

    latest = list(latest_by_candidate.values())
    most_recent = max(latest, key=lambda s: s.timestamp)
    is_final = all(s.is_final for s in latest)
    expected_votes_left = _expected_votes_left(latest, is_final, most_recent.pct_reporting)

    # No live signal to extrapolate from yet (0%/no reporting) — fall back
    # to the same real historical-turnout projection an upcoming race with
    # zero snapshots gets, rather than showing nothing just because this
    # race happens to already have (reporting-free) snapshot rows.
    projected_votes_left = projected_votes_left_year = None
    if expected_votes_left is None and not is_final:
        projected_votes_left, projected_votes_left_year = _projected_votes_left(db, race)

    return {
        "available": True,
        "pct_reporting": most_recent.pct_reporting,
        "is_final": is_final,
        "expected_votes_left": expected_votes_left,
        "projected_votes_left": projected_votes_left,
        "projected_votes_left_year": projected_votes_left_year,
        "timestamp": most_recent.timestamp.isoformat(),
        "candidates": _sorted_candidates(latest, advanced_names, suppress_winner),
        "is_blanket_primary": suppress_winner,
    }


def _rcv_summary(db: Session, race: Race, snapshots: list[ResultSnapshot]) -> dict:
    """Full round-by-round ranked-choice tabulation summary, built from
    ResultSnapshot.round_number-tagged rows (see ingestion/load_rcv_rounds.py)
    — every round's standings, who was eliminated after each round (derived
    by diffing consecutive rounds' candidate sets, not separately stored),
    and the final result.
    """
    by_round: dict[int, list[ResultSnapshot]] = {}
    for s in snapshots:
        by_round.setdefault(s.round_number, []).append(s)
    round_numbers = sorted(by_round)
    max_round = round_numbers[-1]

    rounds = []
    for i, rn in enumerate(round_numbers):
        round_snaps = sorted(by_round[rn], key=lambda s: s.votes if s.votes is not None else -1, reverse=True)
        eliminated = None
        if i + 1 < len(round_numbers):
            names_this_round = {s.candidate.name for s in round_snaps}
            names_next_round = {s.candidate.name for s in by_round[round_numbers[i + 1]]}
            gone = names_this_round - names_next_round
            if gone:
                eliminated = sorted(gone)
        rounds.append({
            "round": rn,
            "candidates": [_candidate_dict(s) for s in round_snaps],
            "eliminated": eliminated,
        })

    final_snaps = by_round[max_round]
    most_recent = max(final_snaps, key=lambda s: s.timestamp)
    is_final = all(s.is_final for s in final_snaps)
    expected_votes_left = _expected_votes_left(final_snaps, is_final, most_recent.pct_reporting)

    projected_votes_left = projected_votes_left_year = None
    if expected_votes_left is None and not is_final:
        projected_votes_left, projected_votes_left_year = _projected_votes_left(db, race)

    return {
        "available": True,
        "is_rcv": True,
        "pct_reporting": most_recent.pct_reporting,
        "is_final": is_final,
        "expected_votes_left": expected_votes_left,
        "projected_votes_left": projected_votes_left,
        "projected_votes_left_year": projected_votes_left_year,
        "timestamp": most_recent.timestamp.isoformat(),
        "candidates": _sorted_candidates(final_snaps),
        "rounds": rounds,
    }


@router.get("/api/state/{fips}/race/{race_id}/results")
def race_results(fips: str, race_id: int, db: Session = Depends(get_db)):
    """Statewide/racewide result summary (county_fips IS NULL rows).

    Covers races that were never polled by a live results feed — e.g. a
    primary that already happened before this deployment existed — where
    ingestion/load_results.py loaded certified statewide totals directly.
    A candidate may have multiple snapshots over time (e.g. a fresher data
    pull); only the latest snapshot per candidate is shown — except a race
    actually decided by ranked-choice tabulation (Race.is_rcv), which
    returns the full round-by-round breakdown instead.
    """
    race = db.get(Race, race_id)
    if race is None:
        raise HTTPException(status_code=404, detail="Unknown race")

    snapshots = (
        db.query(ResultSnapshot)
        .filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None))
        .all()
    )
    if snapshots:
        if race.is_rcv:
            result = _rcv_summary(db, race, snapshots)
        else:
            result = _round_summary(db, race, snapshots, _runoff_advanced_names(db, race), _is_blanket_primary(race))
        result["title"] = race.office.title
        result["description"] = race.office.description
        result["official_text"] = race.office.official_text
        result["is_modeled_scenario"] = race.office.type == OfficeType.HYPOTHETICAL_MARGIN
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
            result["is_modeled_scenario"] = race.office.type == OfficeType.HYPOTHETICAL_MARGIN
        return result

    return {"available": False, "reason": "data unavailable"}


def _ballot_preview(db: Session, race: Race) -> dict:
    """A "who's on the ballot" preview for a race with no votes yet — e.g. a
    future GENERAL election whose nominees are already known from primary
    winners (see ingestion/derive_general_candidates.py) plus any sourced
    third-party/independent candidates, but where no one has voted yet so
    there's nothing to report a vote share for.
    """
    active = [c for c in race.candidates if not c.withdrawn]
    if not active:
        return {"available": False, "reason": "data unavailable"}

    ordered = sorted(active, key=lambda c: (not c.incumbent, c.name))
    # A real, sourced historical-turnout baseline — NOT a live estimate
    # (there's no vote data at all yet) — see turnout_service.py's module
    # docstring. None whenever no sourced data exists for this state/race
    # yet; never a guessed fallback.
    projected_votes_left, projected_votes_left_year = _projected_votes_left(db, race)
    return {
        "available": True,
        "pct_reporting": 0.0,
        "is_final": False,
        "timestamp": None,
        "is_blanket_primary": False,
        "no_votes_yet": True,
        "projected_votes_left": projected_votes_left,
        "projected_votes_left_year": projected_votes_left_year,
        "candidates": [
            {
                "name": c.name,
                "party": c.party,
                "incumbent": c.incumbent,
                "photo_url": c.photo_url,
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

    return {
        "available": True,
        "n_polls": len(polls),
        "latest_field_end_date": polls[0].field_end_date.isoformat(),
        "candidates": result["averaged"],
        "polls": [
            {
                "pollster": p.pollster,
                "field_end_date": p.field_end_date.isoformat(),
                "sample_size": p.sample_size,
                "population": p.population,
                "source_url": p.source_url,
                "house_effect_party": p.house_effect_party,
                "house_effect_pts": p.house_effect_pts,
                "responses": {
                    candidates_by_id[cid].name: pct
                    for cid, pct in adjusted_by_poll.get(p.id, {}).items()
                    if cid in candidates_by_id
                },
            }
            for p in polls
        ],
    }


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
        "polls": [
            {
                "pollster": p.pollster,
                "field_end_date": p.field_end_date.isoformat(),
                "sample_size": p.sample_size,
                "population": p.population,
                "source_url": p.source_url,
                "house_effect_party": p.house_effect_party,
                "house_effect_pts": p.house_effect_pts,
                "responses": {
                    labels.get(party, party): pct
                    for party, pct in adjusted_by_poll.get(p.id, {}).items()
                },
            }
            for p in polls
        ],
    }
