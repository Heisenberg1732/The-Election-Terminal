"""Which elections are certified, for static/js/certified_results.js. Read from the two files certification.py keeps; nothing outside is asked here."""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import DEFAULT_ELECTION_YEAR, get_db
from app.services import certification
from app.services.local_places import PLACE_CODE

router = APIRouter()

CACHE_SECONDS = 300.0
_cache: dict[str, tuple[float, dict]] = {}


def _cached(key: str, build) -> dict:
    held = _cache.get(key)
    if held and time.monotonic() - held[0] < CACHE_SECONDS:
        return held[1]
    answer = build()
    _cache[key] = (time.monotonic(), answer)
    return answer


@router.get("/api/certification")
def certification_overview(db: Session = Depends(get_db)) -> dict:
    def build() -> dict:
        registry, status = certification.load_registry(), certification.load_status()
        return {"countries": sorted(certification.country_keys(registry, status)), "usNational": certification.national_offices(db, registry, status)}

    return _cached(f"{db.info.get('election_year', DEFAULT_ELECTION_YEAR)}:overview", build)


@router.get("/api/certification/states/{fips}")
def certification_state(fips: str, db: Session = Depends(get_db)) -> dict:
    if not re.fullmatch(PLACE_CODE, fips):
        raise HTTPException(status_code=404, detail="Unknown state")
    return _cached(f"{db.info.get('election_year', DEFAULT_ELECTION_YEAR)}:{fips}", lambda: certification.state_view(db, fips, certification.load_registry(), certification.load_status()))
