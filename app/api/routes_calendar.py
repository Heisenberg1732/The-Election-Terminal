"""Read-only election calendar API: GET /api/election-calendar?year=2026&month=10 -> the month's events (see app/services/election_calendar_service.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import election_calendar_service as service

router = APIRouter()


@router.get("/api/election-calendar")
def election_calendar(year: int = Query(..., ge=service.MIN_YEAR, le=service.MAX_YEAR), month: int = Query(..., ge=1, le=12), db: Session = Depends(get_db)):
    try:
        return service.month_view(db, year, month)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
