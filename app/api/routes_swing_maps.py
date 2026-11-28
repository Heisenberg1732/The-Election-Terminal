"""Read-only Swing Maps, using recorded votes and existing boundaries."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.models.election import State
from app.services import swing_maps

router = APIRouter(prefix="/api/swing", tags=["Swing Maps"])


def _state(db, fips):
    if len(fips) != 2 or not fips.isdigit() or db.get(State, fips) is None:
        raise HTTPException(404, "Unknown state")


@router.get("/{fips}/races")
def races(fips: str, db: Session = Depends(get_db)):
    _state(db, fips)
    return swing_maps.choices(db, fips)


@router.get("/{fips}/geography")
def geography(fips: str, db: Session = Depends(get_db)):
    _state(db, fips)
    return swing_maps.geography(db, fips)


@router.get("/{fips}/trend")
def trend(fips: str, db: Session = Depends(get_db)):
    _state(db, fips)
    return swing_maps.trend(db, fips)


@router.get("/{fips}/race/{race_id}")
def comparison(fips: str, race_id: int, db: Session = Depends(get_db)):
    _state(db, fips)
    result = swing_maps.comparison(db, fips, race_id)
    if result is None:
        raise HTTPException(404, "This is not a supported 2026 general-election race in this state")
    return result
