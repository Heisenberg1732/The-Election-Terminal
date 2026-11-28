"""Site-wide ticker endpoint — see app/services/ticker_service.py for the
priority ordering (results > polls-closed/election-day > polling > headlines).
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import ticker_service

router = APIRouter()


@router.get("/api/ticker")
def ticker(scope: str = Query(default="us"), country: str = Query(default=""), db: Session = Depends(get_db)):
    """scope=country&country=<map key> returns only that one country's own
    headlines (see ticker_service.build_country_ticker_items).

    scope=world (see map_app.js's window.tickerScope, set whenever the
    World Map is on screen) returns real international election headlines
    instead of this app's own US results/polls-closed/key-race-poll ticker
    — see ticker_service.build_world_ticker_items. Anything other than the
    literal "world" is treated as the default US scope, never an error, so
    an old cached page/client that never learned about scope still works.
    """
    now = datetime.now(timezone.utc)
    if scope == "country":
        return {"items": ticker_service.build_country_ticker_items(db, now, country)}
    if scope == "world":
        return {"items": ticker_service.build_world_ticker_items(db, now)}
    if db.info.get("election_year", 2026) >= 2027:
        # The 2027 U.S. map: the curated headlines and polls of this ticker are all 2026-cycle, so none is shown against 2027 (the page then falls back to its clocks).
        return {"items": []}
    return {"items": ticker_service.build_ticker_items(db, now)}
