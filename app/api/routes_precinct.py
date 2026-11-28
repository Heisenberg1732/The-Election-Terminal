"""The "Subdivision by: County | Precinct" map: a state's (or House district's) precincts with their results.

The features carry the same properties as /api/state/{fips}/counties.geojson, so the map's shading, tooltip, key and detail panel work on precincts unchanged. Offered for the states without the
municipal map, plus Arkansas (see app/geo/precinct_boundaries.py). Precincts with no loaded result simply have none: the response says how many do.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api import routes_map
from app.db import get_db
from app.geo.display_geometry import GeometryJSONResponse as JSONResponse
from app.models.election import Race
from app.services import precinct_service

router = APIRouter(tags=["Precinct results"])


@router.get("/api/state/{fips}/precincts.geojson")
def precincts_geojson(fips: str, race_id: int | None = None, district: str | None = Query(default=None, pattern=r"^[0-9]{4}$", description="a congressional district GEOID: only the precincts inside it"),
                      db: Session = Depends(get_db), include_geometry: bool = True):
    if not precinct_service.is_precinct_state(fips):
        raise HTTPException(status_code=404, detail="This state has no precinct map")
    race = db.get(Race, race_id) if race_id is not None else None
    if race_id is not None and race is None:
        raise HTTPException(status_code=404, detail="Unknown race")
    if race is not None and race.office.state_fips != fips:
        raise HTTPException(status_code=400, detail="Race belongs to another state")
    year = race.election_date.year if race is not None else db.info.get("election_year", 2026)
    try:
        collection = precinct_service.district_geometry(fips, district, year) if district else precinct_service.geometry(fips, year)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if collection is None:
        raise HTTPException(status_code=404, detail="Precinct boundaries are not built for this state")

    return JSONResponse(precinct_collection(db, collection, race, include_geometry=include_geometry))


def precinct_collection(db: Session, collection: dict, race: Race | None, *, include_geometry: bool = True) -> dict:

    snapshots = precinct_service.best_by_precinct(db, race.id) if race is not None else {}
    advanced_names = routes_map._runoff_advanced_names(db, race) if race is not None else None
    is_blanket = routes_map._is_blanket_primary(race)
    race_is_final = race is not None and routes_map.race_calling_service.is_statewide_final(db, race.id)

    features = []
    photo_urls = {}
    with_results = 0
    for feature in collection["features"]:
        props = {**feature["properties"], "has_results": False, "unit_type": "precinct",
                 "treemap_weight": None, "treemap_weight_basis": "votes_reported", "treemap_weight_source": None}
        rows = snapshots.get(props["fips"])
        if rows:
            latest = sorted(rows, key=lambda s: s.vote_pct if s.vote_pct is not None else -1.0, reverse=True)
            leader = latest[0]
            has_votes = any(s.votes for s in latest)
            has_started = has_votes or bool(leader.pct_reporting)
            ranked = [s.vote_pct for s in latest if s.vote_pct is not None]
            props.update({
                "has_results": has_started,
                "leading_candidate": leader.candidate.name if has_votes else None,
                "leading_party": leader.candidate.party if has_votes else None,
                "leading_vote_pct": leader.vote_pct,
                "margin": ranked[0] - ranked[1] if len(ranked) >= 2 else None,
                "pct_reporting": leader.pct_reporting,
                "is_final": leader.is_final,
                "candidates": routes_map._sorted_candidates(latest, advanced_names, is_blanket, photo_urls=photo_urls),
                "votes_left": 0 if race_is_final else routes_map._precinct_ratio_votes_left(latest, leader.is_final, leader.pct_reporting),
                "treemap_weight": sum(s.votes or 0 for s in latest),
            })
            with_results += bool(has_started)
        features.append({"type": "Feature", "geometry": feature["geometry"] if include_geometry else None, "properties": props})

    return {
        "type": "FeatureCollection",
        "features": features,
        # How much of the map is real data, said out loud rather than implied by the shading.
        "precinct_coverage": {"units": len(features), "with_results": with_results,
                              "vintage": collection.get("meta", {}).get("vintage", "2020 voting districts (Census)"),
                              "boundary_source": collection.get("meta", {}).get("source_url"),
                              "boundary_revision": collection.get("meta", {}).get("boundary_source_sha256"),
                              "sources": sorted({row.source_name for batch in snapshots.values() for row in batch if row.source_name})},
    }
