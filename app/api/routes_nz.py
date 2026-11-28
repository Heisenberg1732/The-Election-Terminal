"""Current NZ returns with existing map metadata; polling has its own writer."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from app.services.nz_results import current_results

router=APIRouter()


@router.get('/api/nz/results')
def results():
    try:
        return JSONResponse(current_results(),headers={'Cache-Control':'no-store'})
    except (ValueError,KeyError,OSError) as exc:
        raise HTTPException(status_code=503,detail='NZ results temporarily unavailable') from exc
