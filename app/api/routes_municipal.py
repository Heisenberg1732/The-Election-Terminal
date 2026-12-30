"""The "Subdivision by: County | Municipality" map: which states have it, and a state's (or House district's) municipalities with their results.

The features carry the same properties as /api/state/{fips}/counties.geojson, so the map's shading, tooltip, key and detail panel work on municipalities unchanged. Enabled states come from MUNICIPAL_STATES.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from app.geo.display_geometry import GeometryJSONResponse as JSONResponse
from sqlalchemy.orm import Session

from app.api import routes_map
from app.db import get_db
from app.geo.municipal_boundaries import MUNICIPAL_STATES
from app.models.election import Race
from app.services import municipal_service

router = APIRouter(tags=["Municipal results"])


@router.get("/api/subdivisions")
def subdivision_states():
    """The states whose map can be split by municipality, and what each calls them."""
    return {"states": {fips: {"name": name, "label": label, "kinds": ["MUNICIPALITY"]}
                       for fips, (name, label) in MUNICIPAL_STATES.items()}}


@router.get("/api/state/{fips}/municipalities.geojson")
def municipalities_geojson(fips: str, race_id: int | None = None, district: str | None = Query(default=None, pattern=r"^[0-9]{4}$", description="a congressional district GEOID: only the municipalities in it, clipped to it"),
                           db: Session = Depends(get_db), include_geometry: bool = True):
    if not municipal_service.is_municipal_state(fips):
        raise HTTPException(status_code=404, detail="This state has no municipal map")
    collection = municipal_service.geometry(fips, district)
    if collection is None:
        raise HTTPException(status_code=404, detail="Municipal boundaries are not built for this state/district")
    race = db.get(Race, race_id) if race_id is not None else None
    if race_id is not None and race is None:
        raise HTTPException(status_code=404, detail="Unknown race")
    if race is not None and race.office.state_fips != fips:
        raise HTTPException(status_code=400, detail="Race belongs to another state")

    return municipal_collection(db, fips, collection, race, district_scope=bool(district), include_geometry=include_geometry)


def municipal_collection(db, fips, collection, race, *, district_scope=False, include_geometry=True):
    """One result contract for statewide, congressional and legislative maps.

    District callers supply clipped geometry and district-specific vote rows;
    a municipality's statewide totals are never divided by polygon area.
    """

    population = municipal_service.population(fips)

    snapshots = municipal_service.with_whole_county_units(db, fips, race.id, municipal_service.best_by_municipality(db, race.id)) if race is not None else {}
    advanced_names = routes_map._runoff_advanced_names(db, race) if race is not None else None
    is_blanket = routes_map._is_blanket_primary(race)
    race_is_final = race is not None and routes_map.race_calling_service.is_statewide_final(db, race.id)

    features = []
    photo_urls = {}
    with_results = 0
    # A whole municipality's population describes its shape. A district's clipped portion does not -- unless the state's Census blocks are held and the
    # piece is counted from them -- nor do Ohio's BOE reporting areas, which divide Census county subdivisions differently from the population table.
    pieces = municipal_service.piece_populations(fips, collection["features"]) if district_scope else None
    whole_towns = not (district_scope or fips=='39')
    shown_names = municipal_service.display_names(collection["features"])
    for feature in collection["features"]:
        geoid = feature['properties']['fips']
        pop_row = (pieces.get(geoid) if pieces else None) or population.get('units', {}).get(geoid, {})
        pop = pop_row.get('population')
        props = {**feature["properties"], "name": shown_names[geoid], "has_results": False,
                 'unit_type': 'municipality', 'population_estimate': pop,
                 'population_year': pop_row.get('year',population.get('year')),
                 'population_kind': pop_row.get('kind','estimate'),
                 'population_describes_shape': whole_towns or bool(pieces and geoid in pieces)}
        rows = snapshots.get(props["fips"])
        if rows:
            latest = sorted(rows, key=lambda s: s.votes or 0, reverse=True)
            leader = latest[0]
            has_started = any(s.votes for s in latest) or bool(leader.pct_reporting)
            has_leader = bool(leader.votes) and (len(latest) == 1 or leader.votes > (latest[1].votes or 0))
            ranked = [s.vote_pct for s in latest if s.vote_pct is not None]
            props.update({
                "has_results": has_started,
                "leading_candidate": leader.candidate.name if has_leader else None,
                "leading_party": leader.candidate.party if has_leader else None,
                "leading_vote_pct": leader.vote_pct,
                "margin": ranked[0] - ranked[1] if len(ranked) >= 2 else None,
                "pct_reporting": leader.pct_reporting,
                "is_final": leader.is_final,
                "candidates": routes_map._sorted_candidates(latest, advanced_names, is_blanket, photo_urls=photo_urls),
                "votes_left": 0 if race_is_final else routes_map._precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting),
            })
            routes_map.vote_shares.restate_leader(props)
            with_results += bool(has_started)
        features.append({"type": "Feature", "geometry": feature["geometry"] if include_geometry else None, "properties": props})

    return JSONResponse({
        "type": "FeatureCollection",
        "features": features,
        # GeoJSON "foreign members": how much of the map is real data, said out loud rather than implied by the shading.
        "municipal_coverage": {"units": len(features), "with_results": with_results,
                               # County rows standing in for a whole-county municipality carry no municipal source name.
                               "sources": sorted({row.source_name for batch in snapshots.values() for row in batch if getattr(row, "source_name", None)})},
    })
