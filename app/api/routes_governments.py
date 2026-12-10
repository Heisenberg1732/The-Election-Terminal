"""Which parties are in government, for static/js/result_presentation.js. Read from the two files government_formation.py keeps; nothing outside is asked here."""
from __future__ import annotations

import time

from fastapi import APIRouter

from app.services import government_formation

router = APIRouter()

CACHE_SECONDS = 300.0
_cache: tuple[float, dict] | None = None


@router.get("/api/governments")
def governments() -> dict:
    global _cache
    if _cache is None or time.monotonic() - _cache[0] >= CACHE_SECONDS:
        found = government_formation.overview(government_formation.load_registry(), government_formation.load_status())
        _cache = (time.monotonic(), {"elections": found})
    return _cache[1]
