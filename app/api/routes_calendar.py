"""Read-only election calendar API: GET /api/election-calendar?year=2026&month=10 -> the month's events (see app/services/election_calendar_service.py)."""
from __future__ import annotations

import logging
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db import get_db
from app.services import election_calendar_service as service

router = APIRouter()
logger = logging.getLogger(__name__)

# Building the list reads every result file and the whole race table (most of a second on the server), so it is built once and reused. When a source file
# changes or CACHE_SECONDS pass, the list held is still answered at once and a new one is built behind it: only the first request after a start waits.
CACHE_SECONDS = 300
_held: dict[str, tuple[float, tuple, dict]] = {}            # database -> (built at, the source files' times, the catalogue)
_building = threading.Lock()


def _rebuild(bind, key: str, stamp: tuple) -> None:
    """Runs on its own thread, holding _building (taken by the request that started it)."""
    try:
        with Session(bind) as db:
            _held[key] = (time.monotonic(), stamp, service.catalogue(db))
    except Exception:
        logger.exception("Could not rebuild the election calendar; the one held is still served")
    finally:
        _building.release()


def _catalogue(db: Session) -> dict:
    key, stamp = str(db.get_bind().url), service.source_stamp()
    held = _held.get(key)
    if held is None:
        with _building:
            held = _held.get(key)
            if held is None:
                held = _held[key] = (time.monotonic(), stamp, service.catalogue(db))
    elif (held[1] != stamp or time.monotonic() - held[0] > CACHE_SECONDS) and _building.acquire(blocking=False):
        threading.Thread(target=_rebuild, args=(db.get_bind(), key, stamp), daemon=True).start()
    return held[2]



@router.get("/api/election-calendar")
def election_calendar(year: int = Query(..., ge=service.MIN_YEAR, le=service.MAX_YEAR), month: int = Query(..., ge=1, le=12), db: Session = Depends(get_db)):
    try:
        return service.month_view(db, year, month, _catalogue(db))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/api/world/poll-closes")
def world_poll_closes(db: Session = Depends(get_db)):
    """When each country's polls first and last close, by world-map year: what the world map is coloured by."""
    return service.world_poll_closes(_catalogue(db))
