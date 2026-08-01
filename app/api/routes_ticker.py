"""Site-wide ticker endpoint — see app/services/ticker_service.py for the
priority ordering (results > polls-closed/election-day > polling > headlines).
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import ticker_service

router = APIRouter()


@router.get("/api/ticker")
def ticker(db: Session = Depends(get_db)):
    return {"items": ticker_service.build_ticker_items(db, datetime.now(timezone.utc))}
