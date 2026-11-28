"""GET /api/nz/electorate/{name}/voting-places -- one New Zealand electorate's results by voting place (see app/services/nz_voting_places.py)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from app.services import nz_voting_places

router = APIRouter()
LIVE = Path(__file__).resolve().parents[1] / "static" / "data" / "nz_live_results.json"


def _metadata() -> dict:
    try:
        return json.loads(LIVE.read_text(encoding="utf-8"))["metadata"]
    except (OSError, ValueError, KeyError):
        raise HTTPException(status_code=503, detail="New Zealand results metadata is not available yet")


@router.get("/api/nz/electorate/{name}/voting-places")
async def nz_electorate_voting_places(name: str):
    meta = _metadata()
    match = next((e for e in meta["electorates"].values() if e["name"].lower() == name.lower()), None)
    if match is None:
        raise HTTPException(status_code=404, detail="Unknown New Zealand electorate")
    try:
        result = await nz_voting_places.electorate_places(int(match["id"]), meta)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Voting-place results unavailable: {type(exc).__name__}") from exc
    return JSONResponse({**result, "name": match["name"]}, headers={"Cache-Control": "no-cache"})
